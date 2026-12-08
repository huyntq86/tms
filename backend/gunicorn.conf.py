import multiprocessing
import os

bind = "0.0.0.0:8000"
# Số tiến trình: mặc định số CPU + 1 (tối đa 6). Mỗi tiến trình giữ app + kết nối CSDL riêng cho từng công ty
# (~120–200 MB RAM), nên nhiều tiến trình quá chỉ tốn RAM và kết nối PostgreSQL chứ không nhanh hơn;
# phần chờ CSDL / mạng do các luồng bên trong mỗi tiến trình gánh.
workers = int(os.getenv("GUNICORN_WORKERS", min(multiprocessing.cpu_count() + 1, 6)))
# Mỗi tiến trình nhiều luồng: request chờ CSDL / tải ảnh không chặn request khác
# (giữ <= TENANT_POOL_SIZE + TENANT_POOL_OVERFLOW = 8 để luồng không phải chờ kết nối CSDL)
threads = int(os.getenv("GUNICORN_THREADS", "8"))
worker_class = "gthread"
timeout = int(os.getenv("GUNICORN_TIMEOUT", "60"))
graceful_timeout = 30
keepalive = 15  # giữ kết nối với nginx lâu hơn: bớt bắt tay TCP cho mỗi request
# Tự khởi động lại tiến trình sau N request (lệch ngẫu nhiên) để giải phóng bộ nhớ, không gián đoạn dịch vụ
max_requests = int(os.getenv("GUNICORN_MAX_REQUESTS", "2000"))
max_requests_jitter = 200
# File nhịp tim của tiến trình đặt trên RAM (/dev/shm) thay vì đĩa của container: tránh treo khi đĩa chậm
worker_tmp_dir = "/dev/shm"
accesslog = None  # access log JSON do ứng dụng ghi (có request_id)
errorlog = "-"
forwarded_allow_ips = "*"  # chỉ nhận traffic qua Nginx trong mạng nội bộ
