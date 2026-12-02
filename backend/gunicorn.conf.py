import multiprocessing
import os

bind = "0.0.0.0:8000"
# Số tiến trình xử lý song song: mặc định 2 × số CPU + 1; mỗi tiến trình ~120–200 MB RAM
workers = int(os.getenv("GUNICORN_WORKERS", multiprocessing.cpu_count() * 2 + 1))
# Mỗi tiến trình nhiều luồng: request chờ CSDL / tải ảnh không chặn request khác
threads = int(os.getenv("GUNICORN_THREADS", "4"))
worker_class = "gthread"
timeout = int(os.getenv("GUNICORN_TIMEOUT", "60"))
graceful_timeout = 30
keepalive = 5
# Tự khởi động lại tiến trình sau N request (lệch ngẫu nhiên) để giải phóng bộ nhớ, không gián đoạn dịch vụ
max_requests = int(os.getenv("GUNICORN_MAX_REQUESTS", "2000"))
max_requests_jitter = 200
# File nhịp tim của tiến trình đặt trên RAM (/dev/shm) thay vì đĩa của container: tránh treo khi đĩa chậm
worker_tmp_dir = "/dev/shm"
accesslog = None  # access log JSON do ứng dụng ghi (có request_id)
errorlog = "-"
forwarded_allow_ips = "*"  # chỉ nhận traffic qua Nginx trong mạng nội bộ
