import hashlib  # Cung cấp hàm băm SHA-256 để tạo mã băm nội dung giao dịch
import json     # Tuần tự hóa dữ liệu giao dịch thành chuỗi JSON nhất quán
import math     # Kiểm tra số thực hữu hạn (chặn NaN và vô cực cho số tiền)
import time     # Lấy dấu thời gian hiện tại (Unix timestamp) khi tạo giao dịch

from core.wallet import Wallet  # Dùng Wallet để ký giao dịch và xác minh chữ ký ECDSA

SYSTEM_SENDER = "SYSTEM"  # Hằng số đại diện người gửi cho giao dịch thưởng đào khối (Coinbase)


class Transaction:  # Lớp biểu diễn một giao dịch chuyển tiền trên mạng Blockchain
    def __init__(  # Hàm khởi tạo giao dịch với đầy đủ các trường cốt lõi
        self,
        sender: str,             # Địa chỉ ví (Public Key hex) của người gửi hoặc "SYSTEM"
        recipient: str,          # Địa chỉ ví (Public Key hex) của người nhận
        amount: float,           # Số tiền chuyển
        timestamp: float = None, # Thời điểm tạo giao dịch (mặc định None để gán lúc khởi tạo)
        nonce: int = 0,          # Số thứ tự giao dịch của ví gửi (chống phát lại)
        signature: str = None,   # Chữ ký số ECDSA dạng hex (None nếu chưa ký hoặc là giao dịch SYSTEM)
    ):
        self.sender = sender          # Public key hex của người gửi ("SYSTEM" nếu là thưởng đào khối)
        self.recipient = recipient    # Public key hex của người nhận
        self.amount = float(amount)   # Ép kiểu số thực để nhất quán khi băm và kiểm tra số dư
        # Dùng "is None" thay vì "or" để timestamp = 0.0 vẫn được giữ nguyên
        self.timestamp = timestamp if timestamp is not None else time.time()  # Gán thời gian hiện tại nếu chưa có timestamp
        self.nonce = int(nonce)       # Ép kiểu số nguyên cho nonce để chống tấn công phát lại (Replay Attack)
        self.signature = signature    # Lưu chữ ký số gắn với giao dịch (hoặc None)

    def calculate_hash(self) -> str:  # Tính mã băm SHA-256 của dữ liệu giao dịch
        """Băm nội dung giao dịch (không gồm chữ ký) với sort_keys để kết quả luôn nhất quán."""
        payload = json.dumps(  # Chuyển dictionary các trường giao dịch thành chuỗi JSON chuẩn hóa
            {
                "sender": self.sender,        # Đưa địa chỉ người gửi vào dữ liệu cần băm
                "recipient": self.recipient,  # Đưa địa chỉ người nhận vào dữ liệu cần băm
                "amount": self.amount,        # Đưa số tiền vào dữ liệu cần băm
                "timestamp": self.timestamp,  # Đưa dấu thời gian vào dữ liệu cần băm
                "nonce": self.nonce,          # Đưa nonce vào dữ liệu cần băm (không đưa signature)
            },
            sort_keys=True,  # Sắp xếp khóa theo bảng chữ cái để mọi node băm ra cùng một chuỗi byte
        ).encode("utf-8")    # Mã hóa chuỗi JSON thành byte UTF-8 làm đầu vào cho SHA-256
        return hashlib.sha256(payload).hexdigest()  # Băm SHA-256 và trả về 64 ký tự hex

    def sign_transaction(self, wallet: Wallet):  # Ký giao dịch bằng ví của người gửi
        if wallet.public_key_hex != self.sender:  # Kiểm tra ví đang ký có khớp với trường sender hay không
            raise ValueError("Không thể ký giao dịch cho ví của người khác!")  # Chặn ký thay ví khác
        self.signature = wallet.sign(self.calculate_hash())  # Ký lên mã băm SHA-256 của giao dịch và lưu chữ ký

    def is_valid(self) -> bool:  # Tự kiểm tra dữ liệu hợp lệ và xác minh chữ ký số ECDSA
        """Kiểm tra tính toàn vẹn và xác minh chữ ký số ECDSA."""
        if not math.isfinite(self.amount) or self.amount <= 0:  # Chặn số tiền âm, bằng 0, NaN hoặc vô cực
            return False  # Giao dịch có số tiền không hợp lệ bị từ chối
        if not isinstance(self.recipient, str) or not self.recipient:  # Kiểm tra địa chỉ người nhận là chuỗi không rỗng
            return False  # Thiếu hoặc sai kiểu địa chỉ người nhận thì từ chối
        if self.sender == SYSTEM_SENDER:  # Giao dịch thưởng đào khối (Coinbase) không cần chữ ký người dùng
            return True   # Hợp lệ về mặt cấu trúc (sẽ được validate_chain kiểm tra thêm vị trí & mức thưởng)
        if not self.signature:  # Giao dịch thông thường bắt buộc phải có chữ ký số
            return False  # Không có chữ ký thì từ chối
        return Wallet.verify(self.sender, self.calculate_hash(), self.signature)  # Tính lại hash và xác minh chữ ký bằng Public Key người gửi

    def to_dict(self) -> dict:  # Chuyển đối tượng Transaction sang dict để gửi qua HTTP hoặc lưu JSON
        return {
            "sender": self.sender,        # Địa chỉ người gửi
            "recipient": self.recipient,  # Địa chỉ người nhận
            "amount": self.amount,        # Số tiền
            "timestamp": self.timestamp,  # Dấu thời gian
            "nonce": self.nonce,          # Số thứ tự giao dịch
            "signature": self.signature,  # Chữ ký số ECDSA
        }

    @classmethod  # Phương thức lớp để dựng lại đối tượng Transaction từ dữ liệu JSON nhận được
    def from_dict(cls, data: dict):  # Tạo Transaction từ dictionary
        return cls(
            sender=data["sender"],              # Lấy bắt buộc trường người gửi
            recipient=data["recipient"],        # Lấy bắt buộc trường người nhận
            amount=data["amount"],              # Lấy bắt buộc trường số tiền
            timestamp=data.get("timestamp"),    # Lấy timestamp nếu có (mặc định None)
            nonce=data.get("nonce", 0),         # Lấy nonce (mặc định 0 nếu thiếu)
            signature=data.get("signature"),    # Lấy chữ ký số (mặc định None nếu thiếu)
        )
