import hashlib
import json
import math
import time

from core.wallet import Wallet

SYSTEM_SENDER = "SYSTEM"


class Transaction:
    def __init__(
        self,
        sender: str,
        recipient: str,
        amount: float,
        timestamp: float = None,
        nonce: int = 0,
        signature: str = None,
    ):
        self.sender = sender          # Public key hex của người gửi ("SYSTEM" nếu là thưởng đào khối)
        self.recipient = recipient    # Public key hex của người nhận
        self.amount = float(amount)
        # Dùng "is None" thay vì "or" để timestamp = 0.0 vẫn được giữ nguyên
        self.timestamp = timestamp if timestamp is not None else time.time()
        self.nonce = int(nonce)       # Chống tấn công phát lại (Replay Attack)
        self.signature = signature

    def calculate_hash(self) -> str:
        """Băm nội dung giao dịch (không gồm chữ ký) với sort_keys để kết quả luôn nhất quán."""
        payload = json.dumps(
            {
                "sender": self.sender,
                "recipient": self.recipient,
                "amount": self.amount,
                "timestamp": self.timestamp,
                "nonce": self.nonce,
            },
            sort_keys=True,
        ).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    def sign_transaction(self, wallet: Wallet):
        if wallet.public_key_hex != self.sender:
            raise ValueError("Không thể ký giao dịch cho ví của người khác!")
        self.signature = wallet.sign(self.calculate_hash())

    def is_valid(self) -> bool:  # Phương thức tự kiểm tra tính hợp lệ cơ bản của giao dịch
        """
        Kiểm tra tính toàn vẹn và xác minh chữ ký số ECDSA.

        Ý nghĩa trong toàn hệ thống:
        - Là lớp xác thực ở cấp độ từng giao dịch đơn lẻ (không phụ thuộc lịch sử sổ cái).
        - Được gọi trong Blockchain.try_add_transaction() trước khi nhận vào Mempool và trong
          Blockchain.validate_chain() khi kiểm tra lại từng giao dịch thuộc các khối.
        """
        if not math.isfinite(self.amount) or self.amount <= 0:  # Chặn cả NaN / vô cực và số tiền <= 0
            return False  # Giao dịch không hợp lệ về giá trị tiền
        if not isinstance(self.recipient, str) or not self.recipient:  # Địa chỉ người nhận phải là chuỗi khác rỗng
            return False  # Thiếu người nhận thì giao dịch không hợp lệ
        if self.sender == SYSTEM_SENDER:  # Giao dịch thưởng đào khối (Coinbase)
            return True  # Không có chữ ký ECDSA nên hợp lệ ngay ở cấp Transaction
        if not self.signature:  # Giao dịch thường bắt buộc phải có chữ ký (khác None/rỗng)
            return False  # Thiếu chữ ký thì từ chối
        return Wallet.verify(self.sender, self.calculate_hash(), self.signature)  # Xác minh ECDSA bằng Public Key (sender) và hash giao dịch hiện tại

    def to_dict(self) -> dict:
        return {
            "sender": self.sender,
            "recipient": self.recipient,
            "amount": self.amount,
            "timestamp": self.timestamp,
            "nonce": self.nonce,
            "signature": self.signature,
        }

    @classmethod
    def from_dict(cls, data: dict):
        return cls(
            sender=data["sender"],
            recipient=data["recipient"],
            amount=data["amount"],
            timestamp=data.get("timestamp"),
            nonce=data.get("nonce", 0),
            signature=data.get("signature"),
        )
