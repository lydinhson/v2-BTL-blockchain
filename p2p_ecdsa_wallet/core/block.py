import hashlib          # Cung cấp hàm băm SHA-256 để tính mã băm khối và giải Proof of Work
import json             # Tuần tự hóa dữ liệu khối thành JSON chuẩn hóa khi băm
import time             # Lấy dấu thời gian tạo khối khi không truyền timestamp
from typing import List  # Khai báo gợi ý kiểu danh sách giao dịch

from core.transaction import Transaction  # Nhập lớp Transaction để đóng gói và khôi phục giao dịch trong khối


class Block:  # Lớp biểu diễn một khối (Block) trong chuỗi Blockchain
    def __init__(  # Hàm khởi tạo một khối mới hoặc dựng lại khối từ sổ cái
        self,
        index: int,                       # Số thứ tự của khối trong chuỗi (Genesis là 0)
        transactions: List[Transaction],  # Danh sách các giao dịch được ghi vào khối
        previous_hash: str,               # Mã băm của khối liền trước (tạo liên kết chuỗi bất biến)
        timestamp: float = None,          # Thời điểm tạo khối (Genesis cố định 0.0)
        nonce: int = 0,                   # Giá trị thử trong thuật toán Proof of Work
        block_hash: str = None,           # Mã băm của khối (nếu nạp lại từ JSON/peer)
    ):
        self.index = index                # Lưu chỉ số vị trí khối
        self.transactions = transactions  # Lưu danh sách giao dịch thuộc khối
        self.previous_hash = previous_hash  # Lưu liên kết tới mã băm khối trước
        # Dùng "is None" để Genesis Block (timestamp = 0.0) giống hệt nhau trên mọi node
        self.timestamp = timestamp if timestamp is not None else time.time()  # Giữ nguyên 0.0 nếu có, ngược lại lấy giờ hiện tại
        self.nonce = nonce                # Lưu giá trị nonce của PoW
        self.hash = block_hash or self.calculate_hash()  # Dùng hash đã có khi nạp lại, hoặc tự tính hash mới

    def calculate_hash(self) -> str:  # Tính mã băm SHA-256 cho toàn bộ nội dung khối
        block_data = json.dumps(  # Chuyển dữ liệu khối thành chuỗi JSON có thứ tự khóa cố định
            {
                "index": self.index,                                    # Đưa số thứ tự khối vào dữ liệu băm
                "transactions": [tx.to_dict() for tx in self.transactions],  # Tuần tự hóa từng giao dịch (gồm cả chữ ký)
                "previous_hash": self.previous_hash,                    # Đưa hash khối trước để khóa chặt liên kết
                "timestamp": self.timestamp,                            # Đưa thời gian tạo khối
                "nonce": self.nonce,                                    # Đưa nonce để kết quả băm thay đổi theo mỗi lần thử PoW
            },
            sort_keys=True,  # Sắp xếp khóa nhất quán giữa mọi node
        ).encode("utf-8")    # Mã hóa chuỗi JSON thành byte UTF-8
        return hashlib.sha256(block_data).hexdigest()  # Trả về mã băm SHA-256 dài 64 ký tự hex

    def mine_block(self, difficulty: int):  # Giải bài toán đồng thuận Proof of Work
        """Thuật toán Proof of Work tìm nonce sao cho hash bắt đầu bằng 'difficulty' số 0."""
        target = "0" * difficulty                 # Chuỗi tiền tố mục tiêu gồm 'difficulty' chữ số '0'
        while not self.hash.startswith(target):   # Lặp khi mã băm hiện tại chưa đạt độ khó mục tiêu
            self.nonce += 1                       # Tăng nonce thêm 1 để thử giá trị mới
            self.hash = self.calculate_hash()     # Tính lại mã băm SHA-256 ứng với nonce mới

    def to_dict(self) -> dict:  # Chuyển đối tượng Block sang dictionary để lưu JSON hoặc phát tán P2P
        return {
            "index": self.index,                                     # Chỉ số khối
            "transactions": [tx.to_dict() for tx in self.transactions],  # Danh sách dict của các giao dịch
            "previous_hash": self.previous_hash,                     # Mã băm khối liền trước
            "timestamp": self.timestamp,                             # Dấu thời gian của khối
            "nonce": self.nonce,                                     # Nonce tìm được sau khi đào PoW
            "block_hash": self.hash,                                 # Mã băm của chính khối này
        }

    @classmethod  # Phương thức lớp dựng lại Block từ dictionary (đọc từ đĩa hoặc nhận từ peer)
    def from_dict(cls, data: dict):  # Khôi phục đối tượng Block từ JSON dict
        txs = [Transaction.from_dict(tx) for tx in data["transactions"]]  # Chuyển từng dict giao dịch thành đối tượng Transaction
        return cls(
            index=data["index"],                  # Khôi phục số thứ tự khối
            transactions=txs,                     # Khôi phục danh sách giao dịch
            previous_hash=data["previous_hash"],  # Khôi phục hash khối trước
            timestamp=data["timestamp"],          # Khôi phục timestamp
            nonce=data["nonce"],                  # Khôi phục nonce PoW
            block_hash=data["block_hash"],        # Khôi phục block_hash đã lưu
        )
