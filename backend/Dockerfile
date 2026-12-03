FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    APP_ENV=prod \
    TZ=Asia/Ho_Chi_Minh

# postgresql-client-16 (pg_dump / pg_restore cùng phiên bản máy chủ CSDL) cho chức năng sao lưu ở console
RUN apt-get update && apt-get install -y --no-install-recommends tzdata curl ca-certificates gnupg \
    && install -d /usr/share/postgresql-common/pgdg \
    && curl -fsSL -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc https://www.postgresql.org/media/keys/ACCC4CF8.asc \
    && echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt $(. /etc/os-release && echo $VERSION_CODENAME)-pgdg main" > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update && apt-get install -y --no-install-recommends postgresql-client-16 \
    && apt-get purge -y gnupg && apt-get autoremove -y && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 app

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY --chown=app:app . .
# Ảnh EIR / hóa đơn / chứng từ (mount volume 'uploads')
RUN mkdir -p /data/uploads /data/backups && chown app:app /data/uploads /data/backups
ENV UPLOAD_DIR=/data/uploads
USER app

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD curl -fsS http://127.0.0.1:8000/health || exit 1

# Migration chạy bằng service riêng (xem docker-compose: migrate) trước khi api khởi động
CMD ["gunicorn", "-c", "gunicorn.conf.py", "wsgi:app"]
