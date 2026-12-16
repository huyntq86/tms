"""Cơ sở dữ liệu điều khiển (console): danh sách công ty (tenant), tài khoản console, nhật ký console.

Mỗi tenant có database PostgreSQL riêng; console chỉ lưu thông tin kết nối và trạng thái, không chứa dữ liệu nghiệp vụ.
"""

import os
import re
import threading
import time
from datetime import UTC, datetime

from sqlalchemy import JSON, DateTime, Integer, String, Text, create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker


def utcnow():
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class TenantStatus:
    PROVISIONING = "PROVISIONING"
    ACTIVE = "ACTIVE"
    SUSPENDED = "SUSPENDED"
    FAILED = "FAILED"
    LABELS = {PROVISIONING: "Đang khởi tạo", ACTIVE: "Hoạt động", SUSPENDED: "Tạm khóa", FAILED: "Lỗi khởi tạo"}


class Tenant(Base):
    __tablename__ = "tenants"
    id: Mapped[int] = mapped_column(primary_key=True)
    tax_code: Mapped[str] = mapped_column(String(14), unique=True)  # MST 10 số hoặc 10-3 (chi nhánh)
    name: Mapped[str] = mapped_column(String(255))
    short_name: Mapped[str | None] = mapped_column(String(80))
    address: Mapped[str | None] = mapped_column(String(255))
    contact_name: Mapped[str | None] = mapped_column(String(120))
    contact_phone: Mapped[str | None] = mapped_column(String(30))
    contact_email: Mapped[str | None] = mapped_column(String(120))
    db_name: Mapped[str] = mapped_column(String(63), unique=True)
    db_url: Mapped[str | None] = mapped_column(Text)  # trống = máy chủ DB mặc định + db_name
    upload_dir: Mapped[str | None] = mapped_column(String(255))  # trống = UPLOAD_DIR/<MST>
    domain: Mapped[str | None] = mapped_column(String(253), unique=True)  # tên miền riêng, vd tms.congtya.vn
    status: Mapped[str] = mapped_column(String(14), default=TenantStatus.PROVISIONING)
    is_legacy: Mapped[bool] = mapped_column(default=False)  # dữ liệu cũ trước khi tách tenant
    max_users: Mapped[int | None] = mapped_column(Integer)
    max_vehicles: Mapped[int | None] = mapped_column(Integer)  # gói thuê bao: số xe đầu kéo đang hoạt động
    max_trailers: Mapped[int | None] = mapped_column(Integer)  # gói thuê bao: số romooc đang hoạt động
    modules_off: Mapped[str | None] = mapped_column(String(255))  # module tắt, cách nhau dấu phẩy
    modules_on: Mapped[str | None] = mapped_column(String(255))  # module tùy chọn đã bật (mặc định tắt)
    backup_auto: Mapped[bool] = mapped_column(default=True)  # sao lưu tự động hằng ngày
    note: Mapped[str | None] = mapped_column(Text)
    last_error: Mapped[str | None] = mapped_column(Text)
    schema_rev: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    @property
    def label(self) -> str:
        return self.short_name or self.name


class ConsoleUser(Base):
    __tablename__ = "console_users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    full_name: Mapped[str] = mapped_column(String(120))
    active: Mapped[bool] = mapped_column(default=True)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class DomainStatus:
    PENDING = "PENDING"      # chờ tiến trình trên máy chủ cấu hình
    WAIT_DNS = "WAIT_DNS"    # DNS chưa trỏ về máy chủ, tự thử lại
    ACTIVE = "ACTIVE"        # đã có nginx + SSL
    ERROR = "ERROR"          # lỗi, tự thử lại sau 15 phút
    REMOVING = "REMOVING"    # đang gỡ khỏi nginx
    LABELS = {PENDING: "Đang chờ cấu hình", WAIT_DNS: "Chờ DNS trỏ về máy chủ", ACTIVE: "Đã hoạt động (HTTPS)",
              ERROR: "Lỗi – sẽ tự thử lại", REMOVING: "Đang gỡ"}


class DomainJob(Base):
    """Trạng thái mong muốn của tên miền trên nginx máy chủ; tiến trình domain-agent đọc và thực hiện."""

    __tablename__ = "domain_jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    domain: Mapped[str] = mapped_column(String(253), unique=True)
    tenant_code: Mapped[str | None] = mapped_column(String(14))
    present: Mapped[bool] = mapped_column(default=True)  # False = cần gỡ khỏi nginx
    status: Mapped[str] = mapped_column(String(10), default=DomainStatus.PENDING)
    note: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_try_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ConsoleAudit(Base):
    __tablename__ = "console_audit"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    actor: Mapped[str | None] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(40))
    tenant_code: Mapped[str | None] = mapped_column(String(14), index=True)
    ip: Mapped[str | None] = mapped_column(String(64))
    detail: Mapped[dict | None] = mapped_column(JSON)


# ------------------------------------------------------------------ kết nối

TAX_CODE_RE = re.compile(r"^\d{10}(-\d{3})?$")


def normalize_tax_code(raw: str | None) -> str | None:
    v = re.sub(r"[\s.]", "", raw or "")
    return v if TAX_CODE_RE.match(v) else None


def base_database_url() -> str:
    return os.getenv("DATABASE_URL", "postgresql+psycopg2://postgres@localhost/tms")


def console_database_url() -> str:
    url = os.getenv("CONSOLE_DATABASE_URL")
    if url:
        return url
    return make_url(base_database_url()).set(database=os.getenv("CONSOLE_DB_NAME", "dapms_console")) \
        .render_as_string(hide_password=False)


_engine = None
_Session = None
_lock = threading.Lock()


def engine():
    global _engine, _Session
    if _engine is None:
        with _lock:
            if _engine is None:
                _engine = create_engine(console_database_url(), pool_pre_ping=True, pool_size=2, max_overflow=4)
                _Session = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


def session():
    engine()
    return _Session()


def reset_engine():
    """Dùng trong test / sau khi đổi CONSOLE_DATABASE_URL."""
    global _engine, _Session
    if _engine is not None:
        _engine.dispose()
    _engine, _Session = None, None
    _cache.clear()
    _domain_cache.clear()


def maintenance_engine(url: str | None = None):
    """Kết nối tới DB 'postgres' của cùng máy chủ để CREATE / DROP DATABASE (autocommit)."""
    u = make_url(url or base_database_url()).set(database="postgres")
    return create_engine(u, isolation_level="AUTOCOMMIT", pool_pre_ping=True)


def ensure_console_db():
    """Tạo database console nếu chưa có, rồi tạo bảng."""

    url = make_url(console_database_url())
    eng = maintenance_engine(console_database_url())
    try:
        with eng.connect() as c:
            exists = c.scalar(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": url.database})
            if not exists:
                c.execute(text(f'CREATE DATABASE "{url.database}"'))
    finally:
        eng.dispose()
    Base.metadata.create_all(engine())
    # Nâng cấp bảng đã có từ bản trước (create_all không thêm cột mới)
    with engine().begin() as c:
        c.execute(text("ALTER TABLE tenants ADD COLUMN IF NOT EXISTS domain VARCHAR(253)"))
        c.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_tenants_domain ON tenants (domain)"))
        c.execute(text("ALTER TABLE tenants ADD COLUMN IF NOT EXISTS modules_off VARCHAR(255)"))
        c.execute(text("ALTER TABLE tenants ADD COLUMN IF NOT EXISTS modules_on VARCHAR(255)"))
        c.execute(text("ALTER TABLE tenants ADD COLUMN IF NOT EXISTS backup_auto BOOLEAN NOT NULL DEFAULT TRUE"))
        c.execute(text("ALTER TABLE tenants ADD COLUMN IF NOT EXISTS max_vehicles INTEGER"))
        c.execute(text("ALTER TABLE tenants ADD COLUMN IF NOT EXISTS max_trailers INTEGER"))


# ------------------------------------------------------------------ tra cứu tenant (có cache ngắn)

_cache: dict[str, tuple[float, dict | None]] = {}
CACHE_SECONDS = 15


def lookup(code: str) -> dict | None:
    """Thông tin tối thiểu để định tuyến request: dict hoặc None. Cache 15 giây để không truy vấn mỗi request."""
    now = time.monotonic()
    hit = _cache.get(code)
    if hit and now - hit[0] < CACHE_SECONDS:
        return hit[1]
    with session() as s:
        t = s.scalar(select(Tenant).where(Tenant.tax_code == code))
        val = None if t is None else {
            "id": t.id, "tax_code": t.tax_code, "name": t.name, "label": t.label, "status": t.status,
            "db_name": t.db_name, "db_url": t.db_url, "upload_dir": t.upload_dir, "is_legacy": t.is_legacy, "max_users": t.max_users,
            "max_vehicles": t.max_vehicles, "max_trailers": t.max_trailers, "domain": t.domain, "modules_off": t.modules_off,
            "modules_on": t.modules_on,
            "updated": t.updated_at.isoformat() if t.updated_at else "",
        }
    _cache[code] = (now, val)
    return val


_domain_cache: dict[str, tuple[float, str | None]] = {}
DOMAIN_RE = re.compile(r"^(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


def normalize_domain(raw: str | None) -> str | None:
    """'https://TMS.CongTyA.vn/admin' -> 'tms.congtya.vn'; không hợp lệ -> None."""
    v = (raw or "").strip().lower()
    v = re.sub(r"^[a-z]+://", "", v).split("/")[0].split(":")[0].rstrip(".")
    return v if DOMAIN_RE.match(v) else None


def lookup_domain(host: str) -> str | None:
    """Tên miền -> MST của công ty dùng tên miền đó (cache 15 giây; không có -> None)."""
    host = (host or "").split(":")[0].strip().lower().rstrip(".")
    if not host:
        return None
    now = time.monotonic()
    hit = _domain_cache.get(host)
    if hit and now - hit[0] < CACHE_SECONDS:
        return hit[1]
    with session() as s:
        code = s.scalar(select(Tenant.tax_code).where(Tenant.domain == host))
    _domain_cache[host] = (now, code)
    return code


def invalidate(code: str | None = None):
    _domain_cache.clear()
    if code:
        _cache.pop(code, None)
    else:
        _cache.clear()


def audit(actor: str | None, action: str, tenant_code: str | None = None, ip: str | None = None, **detail):
    with session() as s:
        s.add(ConsoleAudit(actor=actor, action=action, tenant_code=tenant_code, ip=ip, detail=detail or None))
        s.commit()
