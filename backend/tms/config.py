import os
from datetime import timedelta


def _bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).lower() in ("1", "true", "yes", "on")


class Config:
    SECRET_KEY = os.getenv("SECRET_KEY", "dev-secret-change-me-0123456789abcdef")
    JWT_SECRET = os.getenv("JWT_SECRET", SECRET_KEY)
    JWT_ALGORITHM = "HS256"
    ACCESS_TOKEN_TTL = timedelta(minutes=int(os.getenv("ACCESS_TOKEN_MINUTES", "15")))
    REFRESH_TOKEN_TTL = timedelta(days=int(os.getenv("REFRESH_TOKEN_DAYS", "30")))

    SQLALCHEMY_DATABASE_URI = os.getenv("DATABASE_URL", "postgresql+psycopg2://postgres@localhost/tms")
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    BUSINESS_TZ = "Asia/Ho_Chi_Minh"
    CURRENCY = "VND"

    LOGIN_MAX_FAILED = int(os.getenv("LOGIN_MAX_FAILED", "5"))
    LOGIN_LOCK_MINUTES = int(os.getenv("LOGIN_LOCK_MINUTES", "15"))

    # Tách quyền: người tạo khoản điều chỉnh không được tự duyệt
    REQUIRE_SEPARATE_ADJUSTMENT_APPROVER = True

    SESSION_COOKIE_NAME = os.getenv("SESSION_COOKIE_NAME", "dapms_session")
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _bool("SESSION_COOKIE_SECURE", False)
    PERMANENT_SESSION_LIFETIME = timedelta(hours=8)

    JSON_AS_ASCII = False
    MAX_CONTENT_LENGTH = 10 * 1024 * 1024
    UPLOAD_DIR = os.getenv("UPLOAD_DIR", "/tmp/tms-uploads")
    # Đọc chứng từ bằng AI (ảnh chụp, PDF): để trống thì chỉ đọc XML, mã QR, PDF có chữ và chữ app nhận dạng
    DOC_AI_API_KEY = os.getenv("DOC_AI_API_KEY", "")
    DOC_AI_MODEL = os.getenv("DOC_AI_MODEL", "claude-sonnet-5-5")
    # Cổng báo giá: tìm địa chỉ (Nominatim / OpenStreetMap) và tính tuyến đường (OSRM). Có thể trỏ sang máy chủ
    # riêng; để trống ROUTING_URL thì chỉ ước tính theo đường chim bay × hệ số đường bộ
    GEOCODE_URL = os.getenv("GEOCODE_URL", "https://nominatim.openstreetmap.org")
    ROUTING_URL = os.getenv("ROUTING_URL", "https://router.project-osrm.org")
    MAP_USER_AGENT = os.getenv("MAP_USER_AGENT", "TMS-quote/1.0 (container transport)")
    LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")


class DevConfig(Config):
    DEBUG = True


class TestConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = os.getenv("TEST_DATABASE_URL", "postgresql+psycopg2://postgres@localhost/tms_test")
    LOGIN_MAX_FAILED = 3


class ProdConfig(Config):
    # "auto": Secure khi vào bằng HTTPS (qua nginx), không Secure khi vào thẳng http://<IP nội bộ>
    SESSION_COOKIE_SECURE = os.getenv("SESSION_COOKIE_SECURE", "auto")
    if SESSION_COOKIE_SECURE in ("1", "true", "True"):
        SESSION_COOKIE_SECURE = True


CONFIGS = {"dev": DevConfig, "test": TestConfig, "prod": ProdConfig}
