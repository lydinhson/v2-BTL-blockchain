import hashlib  # Cung cấp hàm băm SHA-256 dùng khi ký và xác minh chữ ký ECDSA
import json     # Đọc và ghi tệp khóa ví dưới dạng JSON
import os       # Kiểm tra tồn tại tệp và tạo thư mục lưu trữ nếu chưa có

# Nhập đường cong secp256k1, ngoại lệ chữ ký lỗi và các lớp khóa ký/xác minh từ thư viện ecdsa
from ecdsa import SECP256k1, BadSignatureError, SigningKey, VerifyingKey


class Wallet:  # Lớp quản lý cặp khóa ECDSA (địa chỉ ví, ký số và xác minh chữ ký)
    def __init__(self, private_key_hex: str = None):  # Khởi tạo ví từ khóa bí mật có sẵn hoặc sinh mới
        if private_key_hex:  # Nếu truyền vào chuỗi hex khóa bí mật (nạp lại ví cũ)
            self.private_key = SigningKey.from_string(  # Khôi phục đối tượng Private Key từ chuỗi byte
                bytes.fromhex(private_key_hex), curve=SECP256k1  # Chuyển hex -> 32 byte trên đường cong secp256k1
            )
        else:  # Nếu không truyền khóa bí mật (tạo ví mới lần đầu)
            # Sinh khóa bí mật mới trên đường cong secp256k1 (chuẩn Bitcoin/Ethereum)
            self.private_key = SigningKey.generate(curve=SECP256k1)  # Chọn ngẫu nhiên d trong [1, n-1]
        self.public_key = self.private_key.get_verifying_key()  # Suy ra Public Key Q = d * G từ Private Key

    @property  # Cho phép truy cập như thuộc tính mà không cần gọi hàm
    def private_key_hex(self) -> str:  # Trả về Private Key dạng chuỗi hex (64 ký tự = 32 byte)
        return self.private_key.to_string().hex()  # Chuyển khóa bí mật thành byte thô rồi mã hóa hex

    @property  # Cho phép truy cập địa chỉ ví như thuộc tính
    def public_key_hex(self) -> str:  # Trả về Public Key dạng chuỗi hex (128 ký tự = 64 byte x||y)
        # Dùng trực tiếp chuỗi hex của Public Key làm địa chỉ ví để dễ xác minh
        return self.public_key.to_string().hex()  # Xuất tọa độ (x, y) của điểm Q thành hex

    def sign(self, data_hash: str) -> str:  # Ký lên chuỗi mã băm giao dịch và trả về chữ ký (r, s) dạng hex
        """Ký lên mã băm SHA-256 của giao dịch bằng Private Key."""
        signature_bytes = self.private_key.sign(  # Thực hiện thuật toán ký ECDSA với số ngẫu nhiên k mới
            data_hash.encode("utf-8"), hashfunc=hashlib.sha256  # Chuyển chuỗi hex thành UTF-8 rồi băm SHA-256 trước khi ký
        )
        return signature_bytes.hex()  # Trả về chữ ký 64 byte (r || s) dưới dạng 128 ký tự hex

    @staticmethod  # Phương thức tĩnh vì bất kỳ node nào cũng xác minh được mà không cần ví riêng
    def verify(public_key_hex: str, data_hash: str, signature_hex: str) -> bool:  # Kiểm tra chữ ký số bằng Public Key
        """Xác minh chữ ký số bằng Public Key (không cần biết Private Key)."""
        try:  # Bọc khối kiểm tra để bắt dữ liệu giả mạo hoặc sai định dạng mà không làm sập node
            verifying_key = VerifyingKey.from_string(  # Dựng Public Key và kiểm tra điểm Q có nằm trên secp256k1
                bytes.fromhex(public_key_hex), curve=SECP256k1  # Giải mã 128 ký tự hex thành 64 byte tọa độ điểm Q
            )
            return verifying_key.verify(  # Tính u1*G + u2*Q và đối chiếu hoành độ x1 mod n == r
                bytes.fromhex(signature_hex),  # Giải mã chữ ký hex (r, s) thành 64 byte
                data_hash.encode("utf-8"),     # Chuyển mã băm dữ liệu nhận được thành byte UTF-8
                hashfunc=hashlib.sha256,       # Dùng cùng hàm băm SHA-256 như lúc ký
            )
        except (BadSignatureError, ValueError, AssertionError):  # Bắt lỗi chữ ký sai, hex hỏng hoặc điểm không hợp lệ
            return False  # Trả về False nếu xác minh thất bại hoặc dữ liệu đầu vào bị lỗi

    # ------------------------------------------------------------------
    # Lưu / nạp khóa để Node giữ nguyên địa chỉ ví sau khi khởi động lại
    # ------------------------------------------------------------------
    def save_to_file(self, path: str):  # Lưu cặp khóa ví xuống tệp JSON cục bộ
        os.makedirs(os.path.dirname(path), exist_ok=True)  # Tạo thư mục chứa tệp (ví dụ storage/) nếu chưa tồn tại
        with open(path, "w", encoding="utf-8") as f:  # Mở tệp để ghi đè theo chuẩn UTF-8
            json.dump(  # Tuần tự hóa khóa bí mật và địa chỉ ví thành JSON
                {"private_key": self.private_key_hex, "address": self.public_key_hex},  # Gồm private_key và public_key (address)
                f,         # Đối tượng tệp đích
                indent=2,  # Thụt lề 2 dấu cách cho dễ đọc khi mở kiểm tra
            )

    @classmethod  # Phương thức lớp để trả về một thực thể Wallet hoàn chỉnh
    def load_or_create(cls, path: str) -> "Wallet":  # Nạp ví từ tệp nếu đã có, ngược lại tạo ví mới và lưu lại
        if os.path.exists(path):  # Kiểm tra tệp ví của node đã tồn tại trên đĩa chưa
            with open(path, "r", encoding="utf-8") as f:  # Mở tệp ví ở chế độ đọc
                return cls(private_key_hex=json.load(f)["private_key"])  # Đọc private_key và khôi phục đúng ví cũ
        wallet = cls()             # Nếu chưa có tệp thì sinh cặp khóa ECDSA mới
        wallet.save_to_file(path)  # Lưu ví vừa tạo xuống đĩa để dùng cho các lần chạy sau
        return wallet              # Trả về ví mới tạo
