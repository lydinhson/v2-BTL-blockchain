import hashlib
import json
import os

from ecdsa import SECP256k1, BadSignatureError, SigningKey, VerifyingKey


class Wallet:
    def __init__(self, private_key_hex: str = None):
        if private_key_hex:
            self.private_key = SigningKey.from_string(
                bytes.fromhex(private_key_hex), curve=SECP256k1
            )
        else:
            # Sinh khóa bí mật mới trên đường cong secp256k1 (chuẩn Bitcoin/Ethereum)
            self.private_key = SigningKey.generate(curve=SECP256k1)
        self.public_key = self.private_key.get_verifying_key()

    @property
    def private_key_hex(self) -> str:
        return self.private_key.to_string().hex()

    @property  # Thuộc tính chỉ đọc, truy cập trực tiếp như wallet.public_key_hex
    def public_key_hex(self) -> str:
        """
        Ý nghĩa trong toàn hệ thống:
        - Đóng vai trò là địa chỉ ví duy nhất của mỗi node trên mạng P2P.
        - Vì địa chỉ ví chính là Public Key dạng hex, các node khác khi nhận giao dịch
          hay khối mới sẽ có sẵn khóa công khai để xác minh chữ ký ECDSA mà không cần
          bảng tra cứu public key trung gian.
        """
        # Dùng trực tiếp chuỗi hex của Public Key làm địa chỉ ví để dễ xác minh
        return self.public_key.to_string().hex()  # Chuyển VerifyingKey sang bytes rồi mã hóa thành chuỗi hex

    def sign(self, data_hash: str) -> str:
        """Ký lên mã băm SHA-256 của giao dịch bằng Private Key."""
        signature_bytes = self.private_key.sign(
            data_hash.encode("utf-8"), hashfunc=hashlib.sha256
        )
        return signature_bytes.hex()

    @staticmethod  # Phương thức tĩnh: xác minh chữ ký mà không cần khởi tạo đối tượng Wallet
    def verify(public_key_hex: str, data_hash: str, signature_hex: str) -> bool:
        """
        Xác minh chữ ký số bằng Public Key (không cần biết Private Key).

        Ý nghĩa trong toàn hệ thống:
        - Là nền tảng mật mã học ở tầng thấp nhất: đảm bảo chỉ chủ sở hữu Private Key
          tương ứng mới tạo được chữ ký và nội dung giao dịch không bị sửa sau khi ký.
        - Được Transaction.is_valid() gọi trực tiếp khi kiểm tra giao dịch vào Mempool
          và khi xác thực lại toàn bộ chuỗi khối.
        """
        try:  # Bắt lỗi chữ ký sai hoặc chuỗi hex không hợp lệ
            verifying_key = VerifyingKey.from_string(  # Tái tạo khóa xác minh ECDSA từ byte thô
                bytes.fromhex(public_key_hex), curve=SECP256k1  # Giải mã Public Key hex sang bytes trên đường cong secp256k1
            )
            return verifying_key.verify(  # Thực hiện kiểm tra toán học chữ ký ECDSA
                bytes.fromhex(signature_hex),  # Giải mã chữ ký hex sang bytes
                data_hash.encode("utf-8"),  # Chuyển chuỗi mã băm dữ liệu sang bytes UTF-8
                hashfunc=hashlib.sha256,  # Dùng cùng hàm băm SHA-256 như lúc ký ở Wallet.sign()
            )  # Trả về True nếu chữ ký khớp với data_hash và public_key_hex
        except (BadSignatureError, ValueError, AssertionError):  # Chữ ký sai, hex lỗi hoặc sai độ dài khóa/chữ ký
            return False  # Quy về False an toàn thay vì làm gián đoạn chương trình

    # ------------------------------------------------------------------
    # Lưu / nạp khóa để Node giữ nguyên địa chỉ ví sau khi khởi động lại
    # ------------------------------------------------------------------
    def save_to_file(self, path: str):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(
                {"private_key": self.private_key_hex, "address": self.public_key_hex},
                f,
                indent=2,
            )

    @classmethod
    def load_or_create(cls, path: str) -> "Wallet":
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                return cls(private_key_hex=json.load(f)["private_key"])
        wallet = cls()
        wallet.save_to_file(path)
        return wallet
