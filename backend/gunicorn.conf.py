import multiprocessing
import os

bind = "0.0.0.0:8000"
workers = int(os.getenv("GUNICORN_WORKERS", multiprocessing.cpu_count() * 2 + 1))
threads = int(os.getenv("GUNICORN_THREADS", "2"))
timeout = 60
graceful_timeout = 30
keepalive = 5
accesslog = None  # access log JSON do ứng dụng ghi (có request_id)
errorlog = "-"
forwarded_allow_ips = "*"  # chỉ nhận traffic qua Nginx trong mạng nội bộ
