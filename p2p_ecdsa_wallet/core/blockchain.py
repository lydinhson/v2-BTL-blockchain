import json                             # Đọc và ghi tệp sổ cái JSON cục bộ của node
import math                             # Kiểm tra tính hữu hạn của số tiền giao dịch
import os                               # Kiểm tra tệp sổ cái tồn tại và tạo thư mục storage/
from typing import List, Optional, Tuple  # Khai báo gợi ý kiểu trả về rõ ràng

from core.block import Block                                # Nhập lớp Block để đóng gói, xác thực và khôi phục khối
from core.transaction import SYSTEM_SENDER, Transaction     # Nhập hằng SYSTEM_SENDER và lớp Transaction

TX_DUPLICATE = "Giao dịch đã tồn tại (bị phát lại)"  # Thông báo chuẩn khi phát hiện giao dịch trùng (Replay Attack)

# Kết quả khi nhận một khối do peer phát tán
BLOCK_ACCEPTED = "accepted"    # Hợp lệ và đã nối vào cuối chuỗi
BLOCK_STALE = "stale"          # Khối cũ hoặc đã có, bỏ qua
BLOCK_NEED_SYNC = "need_sync"  # Không nối được với chuỗi cục bộ (bị thiếu khối hoặc có fork), cần đồng bộ
BLOCK_REJECTED = "rejected"    # Khối không hợp lệ


class Blockchain:  # Lớp quản lý sổ cái, vùng chờ Mempool, số dư Account-based và xác thực chuỗi
    def __init__(self, storage_path: str, difficulty: int = 3, mining_reward: float = 50.0):  # Khởi tạo sổ cái cục bộ
        self.storage_path = storage_path    # Đường dẫn tệp ledger_<port>.json riêng của node
        self.difficulty = difficulty        # Độ khó Proof of Work (số chữ số '0' ở đầu mã băm khối)
        self.mining_reward = mining_reward  # Phần thưởng đào mỗi khối mới (mặc định 50 coin)
        self.chain: List[Block] = []        # Danh sách các khối đã xác nhận tạo thành chuỗi
        self.mempool: List[Transaction] = []  # Vùng chờ chứa các giao dịch hợp lệ chưa được đào

        if os.path.exists(self.storage_path):  # Nếu node đã có tệp sổ cái từ lần chạy trước
            self.load_from_disk()              # Nạp lại chuỗi khối từ tệp JSON cục bộ
        else:                                  # Nếu node chạy lần đầu hoặc đã xóa sổ cái
            self.chain = [self.create_genesis_block()]  # Khởi tạo chuỗi với khối khởi thủy (Genesis Block)
            self.save_to_disk()                         # Lưu ngay khối Genesis xuống tệp JSON

    def create_genesis_block(self) -> Block:  # Tạo khối khởi thủy #0 cố định trên toàn mạng
        # Khối khởi thủy cố định timestamp=0 để mọi node có cùng Genesis Block
        genesis = Block(index=0, transactions=[], previous_hash="0", timestamp=0.0)  # Không có giao dịch, previous_hash="0"
        genesis.hash = genesis.calculate_hash()  # Tính mã băm cố định cho khối khởi thủy
        return genesis                           # Trả về Genesis Block chuẩn

    @property  # Truy cập nhanh khối cuối cùng của chuỗi như thuộc tính
    def latest_block(self) -> Block:  # Lấy khối mới nhất hiện có ở cuối chuỗi
        return self.chain[-1]         # Trả về phần tử cuối của danh sách chain

    def get_balance(self, address: str, chain: List[Block] = None) -> float:  # Tính số dư theo mô hình Account-based
        """Tính số dư của ví theo mô hình Account-based."""
        target_chain = chain if chain is not None else self.chain  # Dùng chuỗi truyền vào hoặc chuỗi hiện tại của node
        balance = 0.0                                              # Số dư ban đầu của mọi ví là 0
        for block in target_chain:                                 # Duyệt qua từng khối đã xác nhận trong chuỗi
            for tx in block.transactions:                          # Duyệt qua từng giao dịch trong khối
                if tx.sender == address:                           # Nếu ví là người gửi
                    balance -= tx.amount                           # Trừ số tiền đã chi
                if tx.recipient == address:                        # Nếu ví là người nhận
                    balance += tx.amount                           # Cộng số tiền đã nhận
        return balance                                             # Trả về số dư hiện tại (không lưu riêng, luôn tính từ sổ cái)

    def get_next_nonce(self, address: str) -> int:  # Tính số thứ tự giao dịch tiếp theo của một ví
        """Nonce = số thứ tự giao dịch của ví: số giao dịch đã xác nhận + số giao dịch đang chờ."""
        confirmed = sum(1 for b in self.chain for tx in b.transactions if tx.sender == address)  # Đếm giao dịch đã nằm trong chuỗi
        pending = sum(1 for tx in self.mempool if tx.sender == address)                          # Đếm giao dịch đang chờ trong Mempool
        return confirmed + pending                                                               # Nonce tiếp theo = tổng số giao dịch đã gửi

    def _confirmed_tx_hashes(self) -> set:  # Tập hợp mã băm của mọi giao dịch đã được ghi vào chuỗi
        return {tx.calculate_hash() for block in self.chain for tx in block.transactions}  # Dùng để phát hiện nhanh giao dịch phát lại

    def try_add_transaction(self, tx: Transaction) -> Tuple[bool, str]:  # Kiểm tra 4 lớp bảo mật trước khi đưa vào Mempool
        """Xác minh giao dịch trước khi đưa vào Mempool, trả về (thành công, lý do)."""
        # Giao dịch thưởng chỉ được tạo bởi chính node khi đào khối, không nhận từ bên ngoài
        if tx.sender == SYSTEM_SENDER:                                # Chặn kẻ gian giả mạo giao dịch SYSTEM để tự in tiền
            return False, "Giao dịch SYSTEM không được gửi từ bên ngoài"  # Từ chối ngay với lý do rõ ràng
        if not math.isfinite(tx.amount) or tx.amount <= 0:            # Kiểm tra số tiền hợp lệ (dương và hữu hạn)
            return False, "Số tiền phải là số dương"                  # Từ chối giao dịch số tiền âm, 0, NaN hoặc inf

        # 1. Xác minh chữ ký số ECDSA bằng Public Key của người gửi
        if not tx.is_valid():                                         # Gọi Transaction.is_valid() -> Wallet.verify()
            return False, "Chữ ký ECDSA không hợp lệ (dữ liệu đã bị sửa hoặc ký sai khóa)"  # Chữ ký sai thì dừng ngay

        # 2. Chống phát lại (Replay Attack): giao dịch đã có trong chuỗi hoặc Mempool
        tx_hash = tx.calculate_hash()                                 # Tính mã băm SHA-256 của giao dịch
        if tx_hash in self._confirmed_tx_hashes() or any(             # Kiểm tra trùng trong chuỗi đã đào
            t.calculate_hash() == tx_hash for t in self.mempool       # Hoặc trùng trong Mempool hiện tại
        ):
            return False, TX_DUPLICATE                                # Từ chối vì giao dịch bị gửi lại (phát lại)

        # 3. Nonce phải đúng số thứ tự tiếp theo của ví người gửi
        expected_nonce = self.get_next_nonce(tx.sender)               # Lấy nonce kỳ vọng kế tiếp của người gửi
        if tx.nonce != expected_nonce:                                # Nếu nonce không khớp (cũ hoặc nhảy cóc)
            return False, f"Sai nonce (mong đợi {expected_nonce}, nhận {tx.nonce})"  # Từ chối để chống phát lại và giữ thứ tự

        # 4. Chống chi tiêu kép: số dư trừ các khoản đang chờ phải đủ
        pending_spent = sum(t.amount for t in self.mempool if t.sender == tx.sender)  # Tổng tiền ví này đang chờ chi trong Mempool
        available = self.get_balance(tx.sender) - pending_spent                       # Số dư khả dụng thực tế
        if available < tx.amount:                                                     # Nếu không đủ chi cho giao dịch mới
            return False, f"Không đủ số dư (khả dụng {available:g}, cần {tx.amount:g})"  # Chặn chi tiêu vượt số dư / chi tiêu kép

        self.mempool.append(tx)                                       # Đạt mọi kiểm tra -> thêm giao dịch vào Mempool
        return True, "Chữ ký ECDSA hợp lệ, đã thêm vào Mempool"       # Trả về thành công kèm thông báo

    def add_transaction(self, tx: Transaction) -> bool:  # Hàm bọc trả về True/False cho các chỗ chỉ cần kết quả boolean
        """Xác minh chữ ký số, nonce và số dư trước khi đưa vào Mempool."""
        return self.try_add_transaction(tx)[0]           # Trả về phần tử bool đầu tiên của try_add_transaction

    def mine_pending_transactions(self, miner_address: str) -> Block:  # Đóng gói Mempool, giải PoW và nối khối mới vào chuỗi
        """Đóng gói Mempool + giao dịch thưởng vào Block mới và đào PoW."""
        reward_tx = Transaction(sender=SYSTEM_SENDER, recipient=miner_address, amount=self.mining_reward)  # Tạo giao dịch Coinbase thưởng cho thợ đào
        block_txs = [reward_tx] + self.mempool                         # Đặt giao dịch thưởng ở đầu khối, theo sau là toàn bộ Mempool
        new_block = Block(                                             # Khởi tạo khối mới
            index=len(self.chain),                                     # Chỉ số khối tiếp theo
            transactions=block_txs,                                    # Danh sách giao dịch của khối
            previous_hash=self.latest_block.hash,                      # Liên kết tới hash của khối cuối hiện tại
        )
        new_block.mine_block(self.difficulty)                          # Giải Proof of Work cho đến khi hash đủ số '0' ở đầu
        self.chain.append(new_block)                                   # Nối khối vừa đào vào chuỗi cục bộ
        self.mempool = []                                              # Xóa sạch Mempool vì các giao dịch đã vào khối
        self.save_to_disk()                                            # Ghi ngay chuỗi mới xuống tệp ledger_<port>.json
        return new_block                                               # Trả về khối vừa đào để phát tán lên mạng

    def validate_chain(self, chain_to_check: List[Block]) -> Optional[str]:  # Kiểm tra tính hợp lệ toàn chuỗi từ Genesis
        """Xác thực toàn bộ chuỗi; trả về None nếu hợp lệ, ngược lại trả về lý do."""
        if not chain_to_check:  # Chuỗi rỗng là không hợp lệ
            return "Chuỗi rỗng"  # Trả về lý do chuỗi rỗng

        # Kiểm tra khối khởi thủy
        genesis = self.create_genesis_block()           # Tạo bản chuẩn khối Genesis để đối chiếu
        if chain_to_check[0].hash != genesis.hash:      # Khối đầu tiên của chuỗi ứng viên phải khớp Genesis chuẩn
            return "Khối khởi thủy (Genesis) không khớp"  # Từ chối nếu khác khối Genesis chuẩn

        balances = {}          # Bảng theo dõi số dư tích lũy từng ví khi duyệt tuần tự từ khối 1
        next_nonces = {}       # Bảng theo dõi nonce kế tiếp của từng ví để kiểm tra tính tuần tự
        seen_tx_hashes = set() # Tập mã băm giao dịch đã gặp để phát hiện giao dịch trùng lặp
        target = "0" * self.difficulty  # Tiền tố hash mục tiêu của Proof of Work

        for i in range(1, len(chain_to_check)):  # Duyệt từng khối từ khối #1 trở đi
            current = chain_to_check[i]          # Khối hiện tại đang kiểm tra
            previous = chain_to_check[i - 1]     # Khối liền trước dùng để kiểm tra liên kết hash

            # 1. Kiểm tra liên kết chuỗi và tính toàn vẹn của Block
            if current.index != i:                                        # Chỉ số khối phải liên tiếp 1, 2, 3...
                return f"Khối {i}: sai số thứ tự (index = {current.index})"  # Báo lỗi sai thứ tự khối
            if current.previous_hash != previous.hash:                    # previous_hash phải khớp tuyệt đối với hash khối trước
                return f"Khối {i}: previous_hash không khớp hash của khối {i - 1}"  # Báo lỗi đứt liên kết chuỗi
            if current.hash != current.calculate_hash():                  # Tự tính lại hash khối để phát hiện sửa đổi dữ liệu bên trong
                return f"Khối {i}: hash không khớp nội dung (dữ liệu khối đã bị sửa)"  # Báo lỗi hash không khớp
            if not current.hash.startswith(target):                       # Kiểm tra khối có thực sự đã giải Proof of Work
                return f"Khối {i}: không thỏa mãn Proof of Work (độ khó {self.difficulty})"  # Báo lỗi chưa đủ độ khó PoW

            # 2. Mỗi khối có đúng 1 giao dịch thưởng (Coinbase) ở vị trí đầu, đúng mức thưởng
            if not current.transactions:                                  # Mọi khối đào đều phải có ít nhất giao dịch thưởng
                return f"Khối {i}: không có giao dịch thưởng"            # Từ chối khối rỗng không có Coinbase
            coinbase = current.transactions[0]                            # Giao dịch đầu tiên phải là giao dịch thưởng
            if coinbase.sender != SYSTEM_SENDER or coinbase.amount != self.mining_reward:  # Phải từ SYSTEM và đúng 50 coin
                return f"Khối {i}: giao dịch thưởng không hợp lệ"          # Từ chối nếu thưởng sai mức hoặc không phải SYSTEM
            if any(tx.sender == SYSTEM_SENDER for tx in current.transactions[1:]):  # Không cho phép thêm giao dịch SYSTEM khác
                return f"Khối {i}: có nhiều hơn một giao dịch thưởng"      # Chặn gian lận tự chèn thêm giao dịch in tiền

            # 3. Xác minh chữ ký số ECDSA, chống trùng lặp, nonce và số dư từng giao dịch
            for tx in current.transactions:                               # Kiểm tra từng giao dịch trong khối
                if not tx.is_valid():                                     # Xác minh định dạng và chữ ký số ECDSA
                    return f"Khối {i}: chữ ký ECDSA của giao dịch không hợp lệ"  # Từ chối chuỗi nếu có chữ ký sai
                tx_hash = tx.calculate_hash()                             # Tính mã băm của giao dịch
                if tx_hash in seen_tx_hashes:                             # Nếu mã băm đã từng xuất hiện trước đó trong chuỗi
                    return f"Khối {i}: giao dịch bị lặp lại"              # Từ chối giao dịch trùng (Replay)
                seen_tx_hashes.add(tx_hash)                               # Đánh dấu mã băm giao dịch này đã tồn tại

                if tx.sender != SYSTEM_SENDER:                            # Với giao dịch chuyển tiền thông thường
                    expected_nonce = next_nonces.get(tx.sender, 0)        # Nonce đầu tiên của một ví phải bắt đầu từ 0
                    if tx.nonce != expected_nonce:                        # Kiểm tra nonce có tăng tuần tự đúng không
                        return f"Khối {i}: sai nonce (mong đợi {expected_nonce}, nhận {tx.nonce})"  # Từ chối nếu sai thứ tự nonce
                    next_nonces[tx.sender] = expected_nonce + 1           # Tăng nonce kỳ vọng cho giao dịch kế tiếp của ví này
                    if balances.get(tx.sender, 0.0) < tx.amount:          # Kiểm tra tại thời điểm thực thi ví có đủ tiền không
                        return f"Khối {i}: giao dịch chi vượt số dư"      # Từ chối giao dịch chi tiêu vượt số dư
                    balances[tx.sender] -= tx.amount                      # Trừ số dư người gửi
                balances[tx.recipient] = balances.get(tx.recipient, 0.0) + tx.amount  # Cộng số dư người nhận (gồm cả thưởng Coinbase)

        return None  # Chuỗi vượt qua toàn bộ kiểm tra -> hợp lệ

    def is_chain_valid(self, chain_to_check: List[Block]) -> bool:  # Trả về True/False dựa trên validate_chain
        """Thuật toán xác thực toàn bộ chuỗi khi đồng bộ từ Full Node khác."""
        return self.validate_chain(chain_to_check) is None          # Hợp lệ khi không có thông báo lỗi

    def try_add_block(self, block: Block) -> Tuple[str, str]:  # Xử lý khối mới nhận từ peer qua gossip
        """Nhận một khối do peer phát tán, trả về (trạng thái, mô tả)."""
        if block.index < len(self.chain):                      # Nếu khối có chỉ số nhỏ hơn độ dài hiện tại (đã có hoặc cũ)
            return BLOCK_STALE, f"Khối {block.index} đã có hoặc cũ hơn chuỗi cục bộ"  # Trả trạng thái khối cũ để bỏ qua
        if block.index > len(self.chain) or block.previous_hash != self.latest_block.hash:  # Bị thiếu khối giữa hoặc có fork
            return BLOCK_NEED_SYNC, (                          # Yêu cầu đồng bộ chuỗi dài nhất từ mạng
                f"Khối {block.index} không nối được với chuỗi cục bộ (độ dài {len(self.chain)})"  # Thông báo không nối được
            )

        candidate = self.chain + [block]                       # Tạo chuỗi ứng viên bằng cách nối thử khối mới vào cuối
        error = self.validate_chain(candidate)                 # Kiểm tra toàn diện chuỗi ứng viên (PoW, liên kết, chữ ký, số dư)
        if error:                                              # Nếu phát hiện khối giả mạo hoặc không hợp lệ
            return BLOCK_REJECTED, error                       # Từ chối khối kèm lý do cụ thể
        self.replace_chain(candidate)                          # Hợp lệ -> cập nhật chuỗi, dọn Mempool và lưu đĩa
        return BLOCK_ACCEPTED, f"Khối {block.index} hợp lệ, đã nối vào chuỗi"  # Trả trạng thái đã chấp nhận khối

    def replace_chain(self, new_chain: List[Block]):  # Thay thế chuỗi cục bộ bằng chuỗi hợp lệ mới và đồng bộ lại Mempool
        """Thay sổ cái bằng chuỗi mới và dọn Mempool (bỏ giao dịch đã được đóng khối)."""
        # Giao dịch nằm trong các khối bị bỏ (do fork) được trả lại Mempool để không bị mất
        new_hashes = {tx.calculate_hash() for b in new_chain for tx in b.transactions}  # Tập hash giao dịch đã xác nhận trên chuỗi mới
        orphaned = [                                           # Tìm các giao dịch từng ở nhánh cũ nhưng chưa có trong chuỗi mới
            tx
            for b in self.chain                                # Duyệt từng khối trong chuỗi cũ
            for tx in b.transactions                           # Duyệt từng giao dịch trong khối cũ
            if tx.sender != SYSTEM_SENDER and tx.calculate_hash() not in new_hashes  # Bỏ qua Coinbase, giữ lại giao dịch mồ côi
        ]
        pending = orphaned + self.mempool                      # Gom giao dịch mồ côi và giao dịch đang chờ trong Mempool

        self.chain = new_chain                                 # Ghi đè chuỗi cục bộ bằng chuỗi mới
        self.mempool = []                                      # Làm rỗng Mempool trước khi nạp lọc lại
        # Nạp lại theo đúng thứ tự nonce; tự loại giao dịch đã xác nhận hoặc không còn đủ số dư
        for tx in sorted(pending, key=lambda t: (t.sender, t.nonce)):  # Sắp theo (người gửi, nonce) để nạp đúng trình tự
            self.add_transaction(tx)                           # Tái xác thực từng giao dịch qua 4 lớp kiểm tra
        self.save_to_disk()                                    # Lưu chuỗi mới xuống tệp JSON cục bộ

    def save_to_disk(self):  # Ghi toàn bộ chuỗi khối xuống tệp JSON cục bộ
        directory = os.path.dirname(self.storage_path)         # Lấy tên thư mục chứa tệp sổ cái
        if directory:                                          # Nếu đường dẫn có phần thư mục
            os.makedirs(directory, exist_ok=True)              # Tự động tạo thư mục nếu chưa tồn tại
        with open(self.storage_path, "w", encoding="utf-8") as f:  # Mở tệp ở chế độ ghi UTF-8
            json.dump([b.to_dict() for b in self.chain], f, indent=2)  # Tuần tự hóa toàn bộ danh sách khối thành JSON dễ đọc

    def load_from_disk(self):  # Nạp lại chuỗi khối từ tệp JSON cục bộ khi khởi động
        with open(self.storage_path, "r", encoding="utf-8") as f:  # Mở tệp sổ cái đã lưu
            raw_chain = json.load(f)                           # Phân tích nội dung JSON thành danh sách dict
            self.chain = [Block.from_dict(b) for b in raw_chain]  # Dựng lại từng đối tượng Block và Transaction
