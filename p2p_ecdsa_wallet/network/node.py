import logging                                   # Ghi nhận và phân loại log sự kiện của Full Node
import os                                        # Xác định đường dẫn tuyệt đối tới thư mục storage/
import queue                                     # Hàng đợi FIFO tách riêng cho từng peer khi gửi tin gossip
import threading                                 # Khóa đồng bộ đa luồng (RLock, Lock) và luồng nền gửi gossip
import time                                      # Định dạng giờ cho log và đo thời gian đào khối
from collections import deque                    # Bộ đệm vòng giới hạn tối đa 200 dòng log gần nhất
from concurrent.futures import ThreadPoolExecutor  # Hỏi song song địa chỉ ví của nhiều peer cùng lúc

import requests                                  # Gửi HTTP request ngang hàng tới các peer khác
from flask import Flask, jsonify, request        # Tạo REST API và phục vụ giao diện Web cho Full Node

from core.block import Block                     # Khôi phục Block từ JSON nhận qua mạng
from core.blockchain import (                    # Nhập lớp Blockchain và các hằng trạng thái nhận khối/giao dịch
    BLOCK_ACCEPTED,                              # Khối hợp lệ và đã nối vào chuỗi
    BLOCK_NEED_SYNC,                             # Thiếu khối hoặc fork, cần đồng bộ chuỗi dài nhất
    BLOCK_REJECTED,                              # Khối không hợp lệ (sai PoW, chữ ký, thưởng...)
    TX_DUPLICATE,                                # Thông báo giao dịch trùng lặp khi gossip
    Blockchain,                                  # Lớp quản lý sổ cái và Mempool
)
from core.transaction import Transaction         # Dựng và ký giao dịch ECDSA
from core.wallet import Wallet                   # Quản lý cặp khóa ECDSA của node

# Thư mục storage/ nằm cạnh run_node.py, không phụ thuộc thư mục đang đứng khi chạy lệnh
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # Đường dẫn thư mục gốc p2p_ecdsa_wallet/
STORAGE_DIR = os.path.join(BASE_DIR, "storage")                         # Thư mục lưu ledger_<port>.json và wallet_<port>.json

NODE_HEADER = "X-Node-Url"  # Peer gửi kèm URL của mình để tránh phát tán ngược lại


def short(value: str, n: int = 8) -> str:  # Rút gọn chuỗi hex dài (hash, địa chỉ ví) khi ghi log
    return value if not value or len(value) <= n else f"{value[:n]}…"  # Giữ nguyên nếu ngắn, ngược lại lấy n ký tự đầu


class _MemoryLogHandler(logging.Handler):  # Bộ xử lý log lưu sự kiện vào bộ nhớ để API /logs trả cho Web UI
    """Giữ lại các dòng log gần nhất để giao diện Web hiển thị (GET /logs)."""

    def __init__(self, buffer: deque):     # Nhận tham chiếu hàng đợi vòng chứa log
        super().__init__()                 # Khởi tạo lớp cha logging.Handler
        self.buffer = buffer               # Lưu tham chiếu bộ đệm log

    def emit(self, record):                # Hàm tự động chạy mỗi khi node ghi một dòng log
        self.buffer.append({               # Thêm bản ghi log có thời gian, loại (ok/bad/info) và nội dung
            "time": time.strftime("%H:%M:%S", time.localtime(record.created)),  # Định dạng giờ:phút:giây
            "kind": getattr(record, "kind", "info"),  # Phân loại màu hiển thị trên giao diện
            "message": record.getMessage(),           # Nội dung thông điệp đã định dạng
        })


def create_node_app(  # Hàm khởi tạo ứng dụng Flask đóng vai trò một Full Node P2P hoàn chỉnh
    port: int,                      # Cổng lắng nghe của node (ví dụ 5001, 5002, 5003)
    initial_peers: list,            # Danh sách URL các seed peer truyền vào lúc khởi động
    difficulty: int = 3,            # Độ khó Proof of Work của mạng
    storage_dir: str = STORAGE_DIR, # Thư mục lưu ví và sổ cái riêng của node
    host: str = "127.0.0.1",        # Địa chỉ host cục bộ của node
):
    app = Flask(__name__, static_folder="static")  # Tạo ứng dụng Flask và trỏ thư mục tĩnh chứa giao diện Web
    app.json.ensure_ascii = False                  # Hiển thị tiếng Việt có dấu trong JSON trả về
    self_url = f"http://{host}:{port}"             # URL định danh chính node này trên mạng P2P

    # ---------------------------------------------------------------- Nhật ký
    log_buffer = deque(maxlen=200)                 # Chỉ giữ 200 dòng log mới nhất trong RAM
    logger = logging.getLogger(f"node.{port}.{id(app)}")  # Tạo logger riêng biệt cho từng instance node
    logger.setLevel(logging.INFO)                  # Ghi từ mức INFO trở lên
    logger.addHandler(_MemoryLogHandler(log_buffer))  # Gắn handler đẩy log vào bộ đệm cho Web UI

    def log(kind: str, message: str):              # Hàm tiện ích ghi log ra terminal và bộ đệm giao diện
        """kind: ok (xanh) | bad (đỏ) | info."""
        level = logging.WARNING if kind == "bad" else logging.INFO  # Lỗi/từ chối ghi ở mức WARNING, còn lại INFO
        logger.log(level, f"[Node {port}] {message}", extra={"kind": kind})  # Gắn tiền tố [Node <port>] và loại log

    # ---------------------------------------------------------------- Trạng thái node
    # Ví của node được lưu lại để giữ nguyên địa chỉ sau khi khởi động lại
    wallet = Wallet.load_or_create(os.path.join(storage_dir, f"wallet_{port}.json"))  # Nạp hoặc sinh mới ví ECDSA riêng
    blockchain = Blockchain(                       # Khởi tạo sổ cái Blockchain cục bộ cho node
        storage_path=os.path.join(storage_dir, f"ledger_{port}.json"),  # Tệp JSON sổ cái riêng theo cổng
        difficulty=difficulty,                     # Áp dụng độ khó PoW cấu hình
    )
    peers = set()                                  # Tập hợp URL các peer lân cận đã biết (không trùng lặp)
    peers_lock = threading.Lock()                  # Khóa bảo vệ khi đọc/ghi danh sách peers từ nhiều luồng
    lock = threading.RLock()                       # Khóa tái nhập bảo vệ thao tác sửa chuỗi và Mempool khi Flask chạy đa luồng

    def add_peers(urls) -> list:                   # Thêm các URL peer hợp lệ vào tập peers và trả về danh sách vừa thêm mới
        added = []                                 # Lưu những peer mới biết để ghi log hoặc tiếp tục discovery
        with peers_lock:                           # Đảm bảo an toàn luồng khi cập nhật tập peers
            for url in urls:                       # Duyệt từng URL nhận được
                if not isinstance(url, str) or not url.startswith("http"):  # Bỏ qua giá trị không phải URL HTTP hợp lệ
                    continue                       # Chuyển sang URL tiếp theo
                url = url.rstrip("/")              # Chuẩn hóa URL bằng cách bỏ dấu '/' ở cuối
                if url != self_url and url not in peers:  # Không tự thêm chính mình và không thêm trùng
                    peers.add(url)                 # Lưu peer mới vào tập
                    added.append(url)              # Ghi nhận peer vừa học được
        return added                               # Trả về danh sách các peer mới thêm

    def peer_list() -> list:                       # Trả về bản sao đã sắp xếp danh sách peer hiện biết
        with peers_lock:                           # Khóa đọc để tránh xung đột khi có luồng khác đang thêm peer
            return sorted(peers)                   # Sắp xếp tăng dần cho ổn định hiển thị

    def source_of_request() -> str:                # Xác định yêu cầu đến từ peer nào hay từ client/UI
        return request.headers.get(NODE_HEADER, "client")  # Đọc header X-Node-Url, mặc định là "client"

    add_peers(initial_peers)                       # Nạp danh sách seed peer truyền từ tham số dòng lệnh

    # ---------------------------------------------------------------- Phát tán (Gossip)
    # Mỗi peer có một hàng đợi + luồng gửi riêng:
    #  - tin tới cùng một peer luôn đúng thứ tự (giao dịch nonce 0 đến trước nonce 1);
    #  - peer ngoại tuyến (mất ~2s mỗi lần thử trên Windows) không làm chậm các peer khác;
    #  - API trả kết quả ngay, không phải chờ gửi xong.
    outboxes = {}                                  # Ánh xạ peer URL -> hàng đợi FIFO riêng
    outboxes_lock = threading.Lock()               # Khóa bảo vệ khi khởi tạo hàng đợi cho peer mới

    def peer_worker(peer: str, outbox: queue.Queue):  # Luồng nền chuyên rút tin từ hàng đợi để gửi tới một peer cố định
        while True:                                   # Chạy liên tục suốt vòng đời của node
            path, payload = outbox.get()              # Chờ và lấy cặp (đường dẫn API, dữ liệu JSON) tiếp theo
            try:                                      # Gửi HTTP POST tới peer kèm header định danh nguồn gửi
                requests.post(f"{peer}{path}", json=payload, headers={NODE_HEADER: self_url}, timeout=3)  # Gửi đồng bộ tới peer với timeout 3s
            except requests.exceptions.RequestException:  # Bắt lỗi mạng nếu peer đang tắt hoặc quá thời gian chờ
                pass  # Bỏ qua peer đang ngoại tuyến

    def outbox_for(peer: str) -> queue.Queue:      # Lấy (hoặc tạo mới) hàng đợi và luồng gửi cho một peer
        with outboxes_lock:                        # Tránh tạo trùng 2 worker cho cùng một peer
            if peer not in outboxes:               # Nếu peer này chưa có hàng đợi gửi
                outboxes[peer] = queue.Queue()     # Tạo hàng đợi FIFO mới
                threading.Thread(                  # Khởi chạy luồng nền daemon gửi tuần tự cho riêng peer này
                    target=peer_worker, args=(peer, outboxes[peer]), daemon=True, name=f"gossip-{port}-{peer}"  # Tên luồng theo cổng và peer
                ).start()                          # Bắt đầu chạy luồng gửi nền
            return outboxes[peer]                  # Trả về hàng đợi của peer

    def broadcast(path: str, payload: dict = None, exclude: str = None):  # Phát tán giao dịch hoặc khối tới mọi peer
        for peer in peer_list():                   # Duyệt toàn bộ danh sách peer hiện biết
            if peer != exclude:                    # Loại trừ peer vừa gửi tin tới mình để tránh dội ngược
                outbox_for(peer).put((path, payload))  # Đẩy bản tin vào hàng đợi riêng của từng peer (bất đồng bộ)

    # ---------------------------------------------------------------- Đồng bộ chuỗi
    def sync_chain() -> bool:                      # Thực thi Quy tắc chuỗi dài nhất (Longest Chain Rule)
        """
        Thuật toán đồng bộ hóa (Longest Chain Rule):
        Hỏi tất cả các Full Node lân cận, lấy chuỗi dài hơn và kiểm tra hợp lệ toàn bộ.
        """
        longest_chain = None                       # Lưu chuỗi ứng viên hợp lệ dài nhất tìm được
        longest_peer = None                        # Lưu địa chỉ peer sở hữu chuỗi dài nhất đó
        max_length = len(blockchain.chain)         # Mốc độ dài tối thiểu phải lớn hơn chuỗi cục bộ hiện tại

        for peer in peer_list():                   # Hỏi từng peer trong mạng
            try:                                   # Gửi GET /chain để tải toàn bộ sổ cái của peer
                resp = requests.get(f"{peer}/chain", timeout=3)  # Tải chuỗi khối từ peer với timeout 3s
                if resp.status_code != 200:        # Bỏ qua nếu peer trả mã lỗi HTTP
                    continue                       # Thử sang peer kế tiếp
                candidate_chain = [Block.from_dict(b) for b in resp.json()["chain"]]  # Dựng lại danh sách Block từ JSON
            except (requests.exceptions.RequestException, ValueError, KeyError, TypeError):  # Bỏ qua peer tắt hoặc JSON lỗi
                continue  # Bỏ qua các peer ngoại tuyến hoặc trả về dữ liệu lỗi

            if len(candidate_chain) <= max_length:  # Nếu không dài hơn chuỗi tốt nhất hiện tại thì bỏ qua
                continue                           # Chuyển sang peer tiếp theo
            error = blockchain.validate_chain(candidate_chain)  # Tự xác thực lại toàn bộ chuỗi từ Genesis (hash, PoW, ECDSA, số dư)
            if error:                              # Nếu peer gửi chuỗi gian lận hoặc hỏng
                log("bad", f"Chuỗi {len(candidate_chain)} khối từ {peer} không hợp lệ: {error}")  # Ghi log cảnh báo
                continue                           # Không chấp nhận chuỗi không hợp lệ
            max_length = len(candidate_chain)      # Cập nhật độ dài lớn nhất hợp lệ
            longest_chain = candidate_chain        # Giữ lại chuỗi ứng viên hợp lệ này
            longest_peer = peer                    # Ghi nhận peer cung cấp chuỗi

        if longest_chain:                          # Nếu tìm được chuỗi dài hơn và hợp lệ 100%
            with lock:                             # Khóa sổ cái trước khi thay thế chuỗi
                old_length = len(blockchain.chain)  # Ghi lại độ dài cũ để báo cáo log
                if len(longest_chain) > old_length:  # Kiểm tra lại điều kiện sau khi giữ khóa (tránh race condition)
                    blockchain.replace_chain(longest_chain)  # Thay chuỗi, hoàn trả giao dịch fork và lưu tệp JSON
                    log(                           # Ghi log xanh xác nhận đã đồng bộ thành công
                        "ok",
                        f"Đồng bộ: thay chuỗi cục bộ {old_length} → {len(longest_chain)} khối từ "
                        f"{longest_peer} (đã xác minh liên kết băm, PoW và toàn bộ chữ ký ECDSA)",
                    )
                    return True                    # Trả về True báo đã cập nhật chuỗi mới
        log("info", f"Đồng bộ: chuỗi cục bộ đã là mới nhất ({len(blockchain.chain)} khối)")  # Không có chuỗi nào dài hơn
        return False                               # Không thay đổi chuỗi

    def register_with_peers():                     # Cơ chế khám phá nút mạng (Peer Discovery) khi node khởi động
        """Peer Discovery: giới thiệu mình với các peer và học thêm peer từ họ."""
        to_contact = peer_list()                   # Danh sách peer cần liên hệ ban đầu (từ --peers)
        contacted = set()                          # Tập các peer đã hỏi để tránh lặp vô hạn
        while to_contact:                          # Duyệt theo kiểu BFS/DFS cho tới khi hết peer mới
            peer = to_contact.pop()                # Lấy một peer ra để đăng ký
            if peer in contacted:                  # Bỏ qua nếu đã liên hệ peer này rồi
                continue                           # Không hỏi lặp lại cùng một peer
            contacted.add(peer)                    # Đánh dấu đã liên hệ
            try:                                   # Gửi URL của mình tới /nodes/register của peer và nhận lại danh sách peer của họ
                resp = requests.post(              # Gọi API đăng ký peer trên node lân cận
                    f"{peer}/nodes/register",      # Đường dẫn đăng ký peer
                    json={"peers": [self_url]},    # Gửi kèm địa chỉ của chính node này
                    headers={NODE_HEADER: self_url},  # Gắn header định danh nguồn
                    timeout=3,                     # Giới hạn chờ phản hồi 3 giây
                )
                learned = add_peers(resp.json().get("peers", []))  # Thêm các peer mới học được vào danh sách cục bộ
            except (requests.exceptions.RequestException, ValueError, AttributeError):  # Bỏ qua nếu peer chưa bật
                continue                           # Thử peer khác nếu peer này chưa sẵn sàng
            for url in learned:                    # Ghi log từng peer mới khám phá được qua mạng
                log("info", f"Biết thêm peer {url} qua {peer}")  # Báo đã học được địa chỉ peer mới
            to_contact.extend(learned)             # Tiếp tục đăng ký với các peer mới học được

    # ---------------------------------------------------------------- Giao diện Web
    @app.route("/", methods=["GET"])               # Endpoint trang chủ phục vụ giao diện Web của ví
    def index():                                   # Hàm xử lý route GET /
        return app.send_static_file("index.html")  # Trả về tệp static/index.html

    # ---------------------------------------------------------------- Ví & sổ cái
    @app.route("/wallet", methods=["GET"])         # API lấy thông tin ví của node (địa chỉ, số dư, nonce kế tiếp)
    def get_wallet():                              # Hàm xử lý route GET /wallet
        return jsonify({                           # Trả JSON thông tin ví của node
            "address": wallet.public_key_hex,                          # Địa chỉ ví chính là Public Key hex
            "balance": blockchain.get_balance(wallet.public_key_hex),  # Số dư tính từ sổ cái đã xác nhận
            "next_nonce": blockchain.get_next_nonce(wallet.public_key_hex),  # Nonce kế tiếp để chống phát lại
        })

    @app.route("/status", methods=["GET"])         # API tổng hợp trạng thái node cho giao diện tự làm mới mỗi 3 giây
    def get_status():                              # Hàm xử lý route GET /status
        with lock:                                 # Đọc đồng bộ trạng thái chuỗi và Mempool
            return jsonify({                       # Đóng gói toàn bộ thông số node thành JSON
                "port": port,                                              # Cổng chạy của node
                "url": self_url,                                           # URL đầy đủ của node
                "address": wallet.public_key_hex,                          # Địa chỉ ví của node
                "balance": blockchain.get_balance(wallet.public_key_hex),  # Số dư hiện tại
                "next_nonce": blockchain.get_next_nonce(wallet.public_key_hex),  # Nonce giao dịch kế tiếp
                "chain_length": len(blockchain.chain),                     # Độ dài chuỗi khối hiện tại
                "latest_hash": blockchain.latest_block.hash,               # Hash của khối mới nhất
                "mempool_size": len(blockchain.mempool),                   # Số giao dịch đang chờ trong Mempool
                "difficulty": blockchain.difficulty,                       # Độ khó PoW
                "mining_reward": blockchain.mining_reward,                 # Mức thưởng đào khối
                "peers": peer_list(),                                      # Danh sách các peer đã biết
            })

    @app.route("/balance/<address>", methods=["GET"])  # API tra cứu số dư của một địa chỉ bất kỳ trên chuỗi
    def get_balance(address):                      # Hàm xử lý route GET /balance/<address>
        return jsonify({"address": address, "balance": blockchain.get_balance(address)})  # Tính trực tiếp từ sổ cái

    @app.route("/chain", methods=["GET"])          # API trả toàn bộ chuỗi khối (dùng cho UI và peer tải về khi sync)
    def get_chain():                               # Hàm xử lý route GET /chain
        with lock:                                 # Khóa đọc để đảm bảo ảnh chụp chuỗi nhất quán
            return jsonify({                       # Trả về độ dài và toàn bộ các khối dạng JSON
                "length": len(blockchain.chain),                       # Tổng số khối (kể cả Genesis)
                "chain": [b.to_dict() for b in blockchain.chain],      # Danh sách toàn bộ khối dạng dict
            })

    @app.route("/mempool", methods=["GET"])        # API trả danh sách giao dịch đang chờ được đóng khối
    def get_mempool():                             # Hàm xử lý route GET /mempool
        with lock:                                 # Khóa đọc tránh xung đột khi có khối mới làm trống Mempool
            return jsonify({                       # Trả về số lượng và danh sách giao dịch đang chờ
                "size": len(blockchain.mempool),                       # Số lượng giao dịch chờ
                "transactions": [tx.to_dict() for tx in blockchain.mempool],  # Chi tiết từng giao dịch chờ
            })

    @app.route("/logs", methods=["GET"])           # API trả tối đa 200 sự kiện nhật ký gần nhất của node
    def get_logs():                                # Hàm xử lý route GET /logs
        return jsonify({"logs": list(log_buffer)})  # Sao chép bộ đệm deque thành danh sách JSON

    # ---------------------------------------------------------------- Giao dịch
    def build_signed_tx(data: dict):               # Hàm dùng chung để tạo Transaction với nonce tự động và ký ECDSA
        if "recipient" not in data or "amount" not in data:  # Kiểm tra đủ trường bắt buộc từ client
            raise ValueError("Thiếu trường 'recipient' hoặc 'amount'")  # Báo lỗi dữ liệu thiếu trường
        tx = Transaction(                          # Khởi tạo đối tượng giao dịch mới
            sender=wallet.public_key_hex,          # Người gửi là ví của chính node này
            recipient=str(data["recipient"]).strip(),  # Cắt khoảng trắng thừa quanh địa chỉ người nhận
            amount=data["amount"],                 # Số tiền chuyển
            nonce=blockchain.get_next_nonce(wallet.public_key_hex),  # Tự điền số thứ tự giao dịch kế tiếp
        )
        tx.sign_transaction(wallet)                # Ký lên SHA-256 của giao dịch bằng Private Key của node
        return tx                                  # Trả về giao dịch đã có chữ ký

    @app.route("/transactions/send", methods=["POST"])  # API tạo giao dịch, ký ECDSA, đưa vào Mempool và phát tán
    def create_and_broadcast_tx():                 # Hàm xử lý route POST /transactions/send
        """Tạo giao dịch từ ví của node này, ký ECDSA và phát tán lên mạng P2P."""
        data = request.get_json(silent=True) or {}  # Đọc JSON body an toàn (tránh crash nếu rỗng/sai kiểu)
        with lock:                                  # Giữ khóa để tính nonce, ký và thêm Mempool nguyên tử
            try:
                tx = build_signed_tx(data)          # Tạo và ký giao dịch bằng Private Key
            except (TypeError, ValueError) as e:    # Bắt lỗi thiếu trường hoặc số tiền không hợp lệ
                return jsonify({"error": f"Dữ liệu giao dịch không hợp lệ: {e}"}), 400  # Trả HTTP 400 Bad Request
            accepted, reason = blockchain.try_add_transaction(tx)  # Tự xác minh chữ ký, nonce và số dư trước khi phát

        tx_hash = short(tx.calculate_hash())        # Rút gọn mã băm giao dịch để ghi log
        if not accepted:                            # Nếu giao dịch bị từ chối (ví dụ vượt số dư)
            log("bad", f"Từ chối giao dịch {tx_hash} ({tx.amount:g} → {short(tx.recipient)}): {reason}")  # Ghi log đỏ
            return jsonify({"error": reason}), 400  # Trả HTTP 400 và KHÔNG phát tán sang peer khác

        log(                                        # Ghi log xanh khi giao dịch hợp lệ
            "ok",
            f"Đã ký giao dịch {tx_hash}: {tx.amount:g} → {short(tx.recipient)} (nonce {tx.nonce}). "
            f"Xác minh ECDSA hợp lệ → thêm vào Mempool và phát tán",
        )
        broadcast("/transactions/receive", tx.to_dict())  # Phát tán giao dịch đã ký sang toàn bộ peer
        return jsonify({"message": "Đã ký và phát tán giao dịch", "transaction": tx.to_dict()}), 201  # Trả HTTP 201 Created

    @app.route("/transactions/sign", methods=["POST"])  # API chỉ ký giao dịch mà không gửi (phục vụ kịch bản giả mạo Đề K)
    def sign_only():                               # Hàm xử lý route POST /transactions/sign
        """Ký giao dịch nhưng KHÔNG gửi đi — dùng để thử sửa dữ liệu sau khi ký (kịch bản giả mạo)."""
        data = request.get_json(silent=True) or {}  # Đọc dữ liệu người nhận và số tiền từ JSON
        with lock:                                  # Giữ khóa khi lấy nonce kế tiếp
            try:
                tx = build_signed_tx(data)          # Dựng và ký giao dịch nhưng chưa đưa vào Mempool
            except (TypeError, ValueError) as e:    # Trả lỗi 400 nếu dữ liệu đầu vào sai
                return jsonify({"error": f"Dữ liệu giao dịch không hợp lệ: {e}"}), 400  # Trả mã lỗi dữ liệu đầu vào
        log("info", f"Đã ký (chưa gửi) giao dịch {short(tx.calculate_hash())}: {tx.amount:g} → {short(tx.recipient)}")  # Ghi log vừa ký
        return jsonify({"transaction": tx.to_dict(), "hash": tx.calculate_hash()}), 200  # Trả JSON đã ký và mã băm

    @app.route("/transactions/receive", methods=["POST"])  # API nhận giao dịch từ peer hoặc client để xác minh ECDSA
    def receive_tx():                              # Hàm xử lý route POST /transactions/receive
        """Nhận giao dịch từ peer khác và xác minh chữ ký số ECDSA."""
        source = source_of_request()                # Xác định nguồn gửi (peer URL hoặc "client")
        try:                                        # Dựng lại đối tượng Transaction từ JSON nhận được
            tx = Transaction.from_dict(request.get_json(silent=True) or {})  # Giải mã JSON thành Transaction
        except (KeyError, TypeError, ValueError):   # Nếu thiếu trường hoặc sai kiểu dữ liệu
            log("bad", f"Từ chối dữ liệu giao dịch sai định dạng từ {source}")  # Ghi log đỏ dữ liệu lỗi
            return jsonify({"error": "Dữ liệu giao dịch không đúng định dạng"}), 400  # Trả HTTP 400

        with lock:                                  # Khóa khi kiểm tra chữ ký, trùng lặp, nonce, số dư và ghi Mempool
            accepted, reason = blockchain.try_add_transaction(tx)  # Chạy 4 bước xác minh giao dịch
        tx_hash = short(tx.calculate_hash())        # Rút gọn mã băm để ghi log

        if accepted:                                # Nếu chữ ký ECDSA, nonce và số dư đều hợp lệ
            log(                                    # Ghi log xanh xác nhận giao dịch hợp lệ
                "ok",
                f"Nhận giao dịch {tx_hash} từ {source}: {tx.amount:g} → {short(tx.recipient)} "
                f"(nonce {tx.nonce}). Xác minh ECDSA hợp lệ, đủ số dư → thêm vào Mempool",
            )
            broadcast("/transactions/receive", tx.to_dict(), exclude=source)  # Chuyển tiếp (gossip) trừ peer vừa gửi
            return jsonify({"message": reason}), 201  # Trả HTTP 201 báo đã chấp nhận giao dịch

        if reason == TX_DUPLICATE and source != "client":  # Nếu nhận lại giao dịch đã có do mạng gossip nhiều nhánh
            # Bình thường trong gossip: cùng một giao dịch đến từ nhiều peer, không cần báo lỗi
            return jsonify({"error": reason}), 409  # Trả 409 Conflict và dừng chuyển tiếp để tránh lặp vô hạn
        log("bad", f"Từ chối giao dịch {tx_hash} từ {source}: {reason}")  # Ghi log đỏ cho giao dịch giả mạo / sai số dư / phát lại
        return jsonify({"error": f"Từ chối: {reason}"}), 400  # Trả HTTP 400 kèm lý do từ chối

    # ---------------------------------------------------------------- Khối
    @app.route("/mine", methods=["POST"])           # API kích hoạt đào một khối mới từ Mempool hiện tại
    def mine():                                     # Hàm xử lý route POST /mine
        started = time.time()                       # Bắt đầu đo thời gian giải Proof of Work
        with lock:                                  # Khóa sổ cái trong lúc đóng gói Mempool và đào khối
            tx_count = len(blockchain.mempool)      # Đếm số giao dịch người dùng được gom vào khối
            new_block = blockchain.mine_pending_transactions(wallet.public_key_hex)  # Đào khối và nhận thưởng vào ví node
        elapsed = time.time() - started             # Tính thời gian đào (giây)
        log(                                        # Ghi log xanh kết quả đào khối
            "ok",
            f"Đào khối #{new_block.index} thành công sau {elapsed:.2f}s: nonce={new_block.nonce}, "
            f"hash={new_block.hash[:16]}…, {tx_count} giao dịch + thưởng {blockchain.mining_reward:g}",
        )
        # Phát tán khối mới cho các peer
        broadcast("/blocks/receive", new_block.to_dict())  # Đẩy trực tiếp khối vừa đào sang các peer
        return jsonify({                            # Trả về khối mới và thời gian đào cho client
            "message": "Đào khối thành công",       # Thông báo thành công
            "mining_time": round(elapsed, 3),       # Thời gian đào làm tròn 3 chữ số thập phân
            "block": new_block.to_dict(),           # Dữ liệu chi tiết của khối mới
        }), 200                                     # Trả mã HTTP 200 OK

    @app.route("/blocks/receive", methods=["POST"])  # API nhận khối mới do peer phát tán sang
    def receive_block():                            # Hàm xử lý route POST /blocks/receive
        """Nhận khối do peer phát tán: xác minh rồi nối vào chuỗi, hoặc đồng bộ nếu bị thiếu khối."""
        source = source_of_request()                # Lấy URL của peer gửi khối (hoặc "client")
        try:                                        # Dựng lại đối tượng Block từ JSON
            block = Block.from_dict(request.get_json(silent=True) or {})  # Giải mã JSON thành đối tượng Block
        except (KeyError, TypeError, ValueError):   # Từ chối nếu cấu trúc JSON của khối bị lỗi
            log("bad", f"Từ chối dữ liệu khối sai định dạng từ {source}")  # Ghi log đỏ dữ liệu khối lỗi
            return jsonify({"error": "Dữ liệu khối không đúng định dạng"}), 400  # Trả HTTP 400

        with lock:                                  # Khóa sổ cái khi kiểm tra và nối khối mới
            status, reason = blockchain.try_add_block(block)  # Phân loại accepted / stale / need_sync / rejected
            length = len(blockchain.chain)          # Ghi nhận độ dài chuỗi sau xử lý

        if status == BLOCK_ACCEPTED:                # Nếu khối nối khít và hợp lệ toàn bộ
            log(                                    # Ghi log xanh đã nối khối vào chuỗi
                "ok",
                f"Nhận khối #{block.index} từ {source}: hợp lệ (PoW + {len(block.transactions)} "
                f"chữ ký/giao dịch) → nối vào chuỗi, độ dài {length}",
            )
            broadcast("/blocks/receive", block.to_dict(), exclude=source)  # Tiếp tục phát tán khối tới các peer khác
            return jsonify({"message": reason, "length": length}), 200  # Trả HTTP 200 kèm độ dài mới
        if status == BLOCK_NEED_SYNC:               # Nếu node bị thiếu khối trước đó hoặc gặp fork
            log("info", f"{reason} → chạy đồng bộ chuỗi")  # Ghi log thông báo chuẩn bị đồng bộ
            sync_chain()                            # Tải và xác thực chuỗi dài nhất từ mạng
            return jsonify({"message": reason, "length": len(blockchain.chain)}), 202  # Trả 202 Accepted sau khi đồng bộ
        if status == BLOCK_REJECTED:                # Nếu khối vi phạm PoW, hash, coinbase, chữ ký hoặc số dư
            log("bad", f"Từ chối khối #{block.index} từ {source}: {reason}")  # Ghi log đỏ lý do từ chối khối
            return jsonify({"error": reason}), 400  # Trả HTTP 400 từ chối khối gian lận
        return jsonify({"message": reason, "length": length}), 200  # BLOCK_STALE: khối cũ/đã có thì bỏ qua

    # ---------------------------------------------------------------- Mạng P2P
    @app.route("/nodes/sync", methods=["POST", "GET"])  # API kích hoạt đồng bộ thủ công theo Longest Chain Rule
    def trigger_sync():                             # Hàm xử lý route /nodes/sync
        replaced = sync_chain()                     # So sánh với các peer và thay chuỗi nếu có nhánh dài hơn hợp lệ
        msg = "Đã đồng bộ chuỗi dài hơn từ mạng!" if replaced else "Chuỗi hiện tại đã là mới nhất."  # Thông báo kết quả đồng bộ
        return jsonify({"message": msg, "length": len(blockchain.chain)}), 200  # Trả kết quả và độ dài chuỗi

    @app.route("/nodes", methods=["GET"])           # API trả danh sách các peer mà node hiện biết
    def list_peers():                               # Hàm xử lý route GET /nodes
        return jsonify({"peers": peer_list()})      # Trả danh sách URL các peer đã sắp xếp

    @app.route("/nodes/register", methods=["POST"])  # API tiếp nhận đăng ký peer mới và chia sẻ danh sách peer đã biết
    def register_peers():                           # Hàm xử lý route POST /nodes/register
        data = request.get_json(silent=True) or {}  # Đọc danh sách URL peer gửi lên
        new_peers = data.get("peers", [])           # Lấy danh sách peer trong payload JSON
        if not isinstance(new_peers, list):         # Kiểm tra trường 'peers' phải là mảng/list
            return jsonify({"error": "'peers' phải là danh sách URL"}), 400  # Trả lỗi 400 nếu sai kiểu
        for url in add_peers(new_peers):            # Thêm các peer mới và ghi log thông báo
            log("info", f"Peer mới đăng ký: {url}")  # Ghi log khi có peer mới tham gia mạng
        # Trả về danh sách peer (kèm chính mình) để node mới học thêm peer
        return jsonify({"message": "Đã cập nhật danh sách peer", "peers": peer_list() + [self_url]}), 201  # Trả HTTP 201 kèm danh sách peer

    @app.route("/nodes/addresses", methods=["GET"])  # API kiểm tra trạng thái online và lấy địa chỉ ví của từng peer
    def peer_addresses():                           # Hàm xử lý route GET /nodes/addresses
        """Hỏi địa chỉ ví của từng peer (dùng cho danh sách người nhận trên giao diện)."""
        def fetch(peer):                            # Hàm tác vụ hỏi GET /wallet của một peer
            try:
                resp = requests.get(f"{peer}/wallet", timeout=2)  # Gọi API /wallet của peer với timeout 2s
                return {"url": peer, "online": True, "address": resp.json()["address"]}  # Peer đang hoạt động, trả kèm địa chỉ ví
            except (requests.exceptions.RequestException, ValueError, KeyError):  # Bắt lỗi kết nối hoặc dữ liệu phản hồi hỏng
                return {"url": peer, "online": False, "address": None}  # Đánh dấu ngoại tuyến nếu không kết nối được

        targets = peer_list()                       # Lấy danh sách peer cần kiểm tra
        if not targets:                             # Trả mảng rỗng ngay nếu chưa có peer nào
            return jsonify({"peers": []})           # Trả về danh sách rỗng
        with ThreadPoolExecutor(max_workers=len(targets)) as pool:  # Hỏi song song mọi peer để giao diện không bị chờ lâu
            return jsonify({"peers": list(pool.map(fetch, targets))})  # Gom kết quả kiểm tra tất cả peer

    # ---------------------------------------------------------------- Khởi động
    log("info", f"Khởi động Full Node tại {self_url}, sổ cái {len(blockchain.chain)} khối, độ khó PoW {difficulty}")  # Ghi log thông số khởi động node
    log("info", f"Địa chỉ ví: {wallet.public_key_hex}")  # Ghi log địa chỉ Public Key của node
    if peers:                                       # Nếu có seed peer lúc khởi động
        register_with_peers()                       # Đăng ký và khám phá thêm các peer khác trong mạng
        sync_chain()  # Tự động đồng bộ ngay khi Full Node khởi động lại

    return app                                      # Trả về đối tượng Flask app đã cấu hình xong
