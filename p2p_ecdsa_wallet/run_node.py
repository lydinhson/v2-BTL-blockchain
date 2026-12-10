import argparse  # Phân tích các tham số dòng lệnh (--port, --peers, --difficulty)
import logging   # Cấu hình định dạng nhật ký in ra console
import sys       # Truy cập luồng stdout/stderr để thiết lập mã hóa UTF-8

from network.node import create_node_app  # Hàm khởi tạo ứng dụng Flask cho một Full Node

if __name__ == "__main__":  # Chỉ chạy máy chủ khi thực thi trực tiếp tệp này
    # Console Windows mặc định cp1252 sẽ lỗi khi in tiếng Việt có dấu
    for stream in (sys.stdout, sys.stderr):              # Lặp qua cả luồng chuẩn và luồng lỗi
        if hasattr(stream, "reconfigure"):               # Kiểm tra Python hỗ trợ reconfigure (3.7+)
            stream.reconfigure(encoding="utf-8", errors="replace")  # Đổi mã hóa sang UTF-8 để hiển thị tiếng Việt

    parser = argparse.ArgumentParser(description="Khởi chạy Full Node ví điện tử P2P")  # Tạo bộ đọc tham số CLI
    parser.add_argument("--port", type=int, default=5001, help="Cổng chạy Full Node")    # Cổng HTTP của node (mặc định 5001)
    parser.add_argument("--peers", nargs="*", default=[], help="Danh sách URL các peer lân cận (seed node)")  # Danh sách peer ban đầu
    parser.add_argument("--difficulty", type=int, default=3, help="Độ khó Proof of Work (số chữ số 0 đầu hash)")  # Độ khó PoW
    args = parser.parse_args()  # Đọc và kiểm tra các tham số dòng lệnh truyền vào

    logging.basicConfig(                   # Cấu hình logger gốc in log ra terminal theo thời gian thực
        level=logging.INFO,                # Hiển thị các bản ghi từ mức INFO trở lên
        format="[%(asctime)s] %(message)s",  # Định dạng dòng log: [HH:MM:SS] Nội dung
        datefmt="%H:%M:%S",                # Định dạng mốc thời gian giờ:phút:giây
        stream=sys.stdout,                 # Đẩy log ra stdout đã cấu hình UTF-8
    )
    logging.getLogger("werkzeug").setLevel(logging.WARNING)  # Ẩn log từng request cho gọn

    app = create_node_app(port=args.port, initial_peers=args.peers, difficulty=args.difficulty)  # Khởi tạo Full Node (tạo ví, đồng bộ chuỗi)
    print(f"Mở giao diện ví tại: http://127.0.0.1:{args.port}/", flush=True)  # In địa chỉ truy cập giao diện Web của node
    app.run(host="127.0.0.1", port=args.port, threaded=True)  # Chạy Flask đa luồng cục bộ trên cổng chỉ định
