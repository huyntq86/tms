"""Quản lý ứng dụng theo tenant: mỗi công ty một Flask app (cùng mã nguồn) trỏ tới database riêng.

App được tạo lười và giữ trong bộ nhớ của từng worker; đổi cấu hình tenant (trạng thái, DB) thì app được tạo lại.
"""

import hashlib
import hmac
import os
import re
import secrets
import threading

from sqlalchemy import func, select, text
from sqlalchemy.engine import make_url

from . import store
from .store import Tenant, TenantStatus

_apps: dict[str, tuple[str, object]] = {}
_lock = threading.Lock()


def db_name_for(code: str) -> str:
    return "dapms_t_" + re.sub(r"\D", "_", code)


def tenant_db_url(t: dict | Tenant) -> str:
    get = (lambda k: t[k]) if isinstance(t, dict) else (lambda k: getattr(t, k))
    if get("db_url"):
        return get("db_url")
    return make_url(store.base_database_url()).set(database=get("db_name")).render_as_string(hide_password=False)


def tenant_upload_dir(t: dict | Tenant) -> str:
    get = (lambda k: t[k]) if isinstance(t, dict) else (lambda k: getattr(t, k))
    return get("upload_dir") or os.path.join(os.getenv("UPLOAD_DIR", "/tmp/tms-uploads"), get("tax_code"))


def _derive(secret: str, code: str) -> str:
    return hmac.new(secret.encode(), f"tenant:{code}".encode(), hashlib.sha256).hexdigest()


def overrides_for(t: dict | Tenant, via_domain: bool = False) -> dict:
    get = (lambda k: t[k]) if isinstance(t, dict) else (lambda k: getattr(t, k))
    code = get("tax_code")
    secret = os.getenv("SECRET_KEY", "dev-secret-change-me-0123456789abcdef")
    jwt_secret = os.getenv("JWT_SECRET", secret)
    return {
        "SQLALCHEMY_DATABASE_URI": tenant_db_url(t),
        "SQLALCHEMY_ENGINE_OPTIONS": {"pool_pre_ping": True, "pool_size": int(os.getenv("TENANT_POOL_SIZE", "3")),
                                      "max_overflow": int(os.getenv("TENANT_POOL_OVERFLOW", "5")),
                                      "pool_recycle": 1800},
        # Khóa ký phiên web và access token riêng từng công ty: token / cookie của công ty này vô hiệu ở công ty khác
        "SECRET_KEY": _derive(secret, code),
        "JWT_SECRET": _derive(jwt_secret, code),
        "SESSION_COOKIE_NAME": "dapms_" + re.sub(r"\D", "", code),
        # Vào qua tên miền riêng: trang nằm ở gốc "/" nên cookie cũng ở "/"
        "SESSION_COOKIE_PATH": "/" if via_domain else f"/t/{code}",
        "TENANT_DOMAIN": get("domain") if isinstance(t, dict) and "domain" in t else getattr(t, "domain", None),
        "TENANT_VIA_DOMAIN": via_domain,
        "UPLOAD_DIR": tenant_upload_dir(t),
        "TENANT_CODE": code,
        "TENANT_NAME": get("name"),
        "TENANT_LEGACY": bool(get("is_legacy")),
        "TENANT_MAX_USERS": (t.get("max_users") if isinstance(t, dict) else t.max_users),
        "TENANT_MAX_VEHICLES": (t.get("max_vehicles") if isinstance(t, dict) else t.max_vehicles),
        "TENANT_MAX_TRAILERS": (t.get("max_trailers") if isinstance(t, dict) else t.max_trailers),
        "TENANT_MODULES_OFF": _modules_off(t),
    }


def _modules_off(t: dict | Tenant) -> tuple[str, ...]:
    from ..modules import effective_off

    if isinstance(t, dict):
        return effective_off(t.get("modules_off"), t.get("modules_on"))
    return effective_off(t.modules_off, t.modules_on)


def build_app(t: dict | Tenant, via_domain: bool = False):
    from .. import create_app

    return create_app(overrides=overrides_for(t, via_domain))


def get_app(info: dict, via_domain: bool = False):
    """App của tenant (đã kiểm tra ACTIVE ở dispatcher). Tạo lại khi tenant đổi cấu hình.
    via_domain: bản phục vụ tên miền riêng (đường dẫn gốc "/"), tách khỏi bản phục vụ /t/<MST>."""
    key = info["tax_code"] + ("@domain" if via_domain else "")
    stamp = (f"{info['db_name']}|{info['db_url']}|{info['updated']}|{info.get('max_users')}|{info.get('domain')}"
             f"|{info.get('modules_off')}|{info.get('modules_on')}|{info.get('max_vehicles')}|{info.get('max_trailers')}")
    cur = _apps.get(key)
    if cur and cur[0] == stamp:
        return cur[1]
    with _lock:
        cur = _apps.get(key)
        if cur and cur[0] == stamp:
            return cur[1]
        if cur:
            _dispose(cur[1])
        app = build_app(info, via_domain)
        _apps[key] = (stamp, app)
        return app


def _dispose(app):
    try:
        from ..extensions import db

        with app.app_context():
            db.engine.dispose()
    except Exception:  # noqa: BLE001
        pass


def drop_cached(code: str):
    with _lock:
        curs = [_apps.pop(k, None) for k in (code, code + "@domain")]
    for cur in curs:
        if cur:
            _dispose(cur[1])


# ------------------------------------------------------------------ vòng đời tenant

class ProvisionError(Exception):
    pass


def _db_exists(name: str, url: str | None = None) -> bool:
    eng = store.maintenance_engine(url)
    try:
        with eng.connect() as c:
            return bool(c.scalar(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": name}))
    finally:
        eng.dispose()


def _create_db(name: str, url: str | None = None):
    if not re.fullmatch(r"[a-z0-9_]{1,63}", name):
        raise ProvisionError("Tên database không hợp lệ")
    eng = store.maintenance_engine(url)
    try:
        with eng.connect() as c:
            if not c.scalar(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": name}):
                c.execute(text(f'CREATE DATABASE "{name}"'))
    finally:
        eng.dispose()


def upgrade(t: Tenant) -> str:
    """Chạy migration tới bản mới nhất cho DB của tenant; trả về revision."""
    from flask_migrate import upgrade as fm_upgrade

    from ..extensions import db

    app = build_app(t)
    try:
        with app.app_context():
            fm_upgrade()
            rev = db.session.scalar(text("SELECT version_num FROM alembic_version"))
            db.session.remove()
        return rev
    finally:
        _dispose(app)


def generate_password() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(12))
        if any(c.isdigit() for c in pw) and any(c.isalpha() for c in pw):
            return pw


def provision(tax_code: str, name: str, admin_username: str = "admin", admin_password: str | None = None,
              admin_full_name: str = "Quản trị công ty", actor: str | None = None, **info) -> tuple[Tenant, str]:
    """Tạo tenant: bản ghi console -> CREATE DATABASE -> migration -> tài khoản quản trị đầu tiên.

    Trả về (tenant, mật khẩu admin). Lỗi giữa chừng: tenant ở trạng thái FAILED, gọi lại được (idempotent)."""
    code = store.normalize_tax_code(tax_code)
    if not code:
        raise ProvisionError("Mã số thuế phải gồm 10 chữ số (chi nhánh: 10 số-3 số)")
    if not (name or "").strip():
        raise ProvisionError("Nhập tên công ty")
    if not re.fullmatch(r"[A-Za-z0-9._-]{3,64}", admin_username or ""):
        raise ProvisionError("Tên đăng nhập quản trị 3–64 ký tự, không dấu, không khoảng trắng")
    from ..common.security import validate_password_strength

    password = admin_password or generate_password()
    errs = validate_password_strength(password)
    if errs:
        raise ProvisionError("; ".join(errs))
    with store.session() as s:
        t = s.scalar(select(Tenant).where(Tenant.tax_code == code))
        if t and t.status not in (TenantStatus.FAILED, TenantStatus.PROVISIONING):
            raise ProvisionError(f"Mã số thuế {code} đã có trong hệ thống")
        if t is None:
            t = Tenant(tax_code=code, db_name=db_name_for(code))
            s.add(t)
        t.name = name.strip()
        for k in ("short_name", "address", "contact_name", "contact_phone", "contact_email", "note", "max_users",
                  "max_vehicles", "max_trailers"):
            if k in info:
                setattr(t, k, info[k] or None)
        t.status, t.last_error = TenantStatus.PROVISIONING, None
        s.commit()
        s.refresh(t)
    try:
        _create_db(t.db_name, t.db_url)
        rev = upgrade(t)
        _create_admin(t, admin_username, password, admin_full_name)
        os.makedirs(tenant_upload_dir(t), exist_ok=True)
    except Exception as exc:
        with store.session() as s:
            row = s.get(Tenant, t.id)
            row.status, row.last_error = TenantStatus.FAILED, str(exc)[:2000]
            s.commit()
        store.audit(actor, "tenant.provision_failed", code, error=str(exc)[:500])
        raise ProvisionError(f"Khởi tạo thất bại: {exc}") from exc
    with store.session() as s:
        row = s.get(Tenant, t.id)
        row.status, row.schema_rev = TenantStatus.ACTIVE, rev
        s.commit()
        s.refresh(row)
        t = row
    store.invalidate(code)
    store.audit(actor, "tenant.create", code, name=t.name, admin=admin_username, db=t.db_name)
    return t, password


def _create_admin(t: Tenant, username: str, password: str, full_name: str):
    """Tạo tài khoản quản trị, hoặc đặt lại mật khẩu nếu đã có: mở khóa (kể cả khóa tạm do nhập sai nhiều lần),
    kích hoạt lại, đăng xuất các phiên cũ, bắt đổi mật khẩu khi đăng nhập."""
    from ..extensions import db
    from ..models import Role, User, UserStatus
    from ..services import user_service
    from ..services.auth_service import revoke_all_sessions

    username = (username or "admin").strip().lower()
    app = build_app(t)
    try:
        with app.app_context():
            u = db.session.scalar(select(User).where(func.lower(User.username) == username))
            if u is None:
                u = user_service.create_user(username, password, full_name, Role.ADMIN)
            else:
                from ..common.security import hash_password

                u.password_hash = hash_password(password)
                revoke_all_sessions(u.id, "password_reset")
            u.failed_logins, u.locked_until, u.status = 0, None, UserStatus.ACTIVE
            u.must_change_password = True
            db.session.commit()
            db.session.remove()
    finally:
        _dispose(app)


def register_existing(tax_code: str, name: str, db_url: str, upload_dir: str | None = None,
                      actor: str | None = None) -> Tenant:
    """Đăng ký database đang chạy (trước khi tách tenant) thành một tenant – không đụng dữ liệu."""
    code = store.normalize_tax_code(tax_code)
    if not code:
        raise ProvisionError("Mã số thuế không hợp lệ")
    with store.session() as s:
        t = s.scalar(select(Tenant).where(Tenant.tax_code == code))
        if t:
            return t
        t = Tenant(tax_code=code, name=name, db_name=make_url(db_url).database, db_url=db_url,
                   upload_dir=upload_dir, status=TenantStatus.ACTIVE, is_legacy=True)
        s.add(t)
        s.commit()
        s.refresh(t)
    store.audit(actor, "tenant.register_existing", code, db=t.db_name)
    return t


def set_domain(code: str, raw: str | None, actor: str | None = None) -> Tenant:
    """Gán / bỏ tên miền riêng cho công ty. Tên miền phải chưa thuộc công ty khác."""
    domain = None
    if (raw or "").strip():
        domain = store.normalize_domain(raw)
        if not domain:
            raise ProvisionError("Tên miền không hợp lệ (ví dụ đúng: tms.congtya.vn)")
        main = store.normalize_domain(os.getenv("SERVER_NAME", "")) or ""
        if domain == main:
            raise ProvisionError("Đây là tên miền chung của hệ thống, không gán riêng cho một công ty được")
    with store.session() as s:
        t = s.scalar(select(Tenant).where(Tenant.tax_code == code))
        if not t:
            raise ProvisionError("Không tìm thấy công ty")
        if domain:
            other = s.scalar(select(Tenant).where(Tenant.domain == domain, Tenant.id != t.id))
            if other:
                raise ProvisionError(f"Tên miền {domain} đang gán cho {other.name} ({other.tax_code})")
        before, t.domain = t.domain, domain
        s.commit()
        s.refresh(t)
    store.invalidate(code)
    drop_cached(code)
    if before != domain:
        _queue_domain(before, domain, code)
        store.audit(actor, "tenant.domain", code, before=before, after=domain)
    return t


def _queue_domain(old: str | None, new: str | None, code: str):
    """Ghi việc cho domain-agent trên máy chủ: thêm tên miền mới, gỡ tên miền cũ."""
    from .store import DomainJob, DomainStatus

    with store.session() as s:
        if old:
            j = s.scalar(select(DomainJob).where(DomainJob.domain == old))
            if j:
                j.present, j.status, j.attempts, j.next_try_at, j.note = False, DomainStatus.REMOVING, 0, None, None
        if new:
            j = s.scalar(select(DomainJob).where(DomainJob.domain == new))
            if j is None:
                j = DomainJob(domain=new)
                s.add(j)
            j.tenant_code, j.present, j.status, j.attempts, j.next_try_at, j.note = \
                code, True, DomainStatus.PENDING, 0, None, None
        s.commit()


def domain_job(domain: str | None):
    if not domain:
        return None
    from .store import DomainJob

    with store.session() as s:
        return s.scalar(select(DomainJob).where(DomainJob.domain == domain))


def set_status(code: str, status: str, actor: str | None = None) -> Tenant:
    with store.session() as s:
        t = s.scalar(select(Tenant).where(Tenant.tax_code == code))
        if not t:
            raise ProvisionError("Không tìm thấy công ty")
        if status not in (TenantStatus.ACTIVE, TenantStatus.SUSPENDED):
            raise ProvisionError("Trạng thái không hợp lệ")
        t.status = status
        s.commit()
        s.refresh(t)
    store.invalidate(code)
    drop_cached(code)
    store.audit(actor, f"tenant.{status.lower()}", code)
    return t


def reset_admin_password(code: str, username: str, actor: str | None = None) -> str:
    with store.session() as s:
        t = s.scalar(select(Tenant).where(Tenant.tax_code == code))
    if not t:
        raise ProvisionError("Không tìm thấy công ty")
    password = generate_password()
    _create_admin(t, username, password, "Quản trị công ty")
    store.audit(actor, "tenant.reset_admin", code, username=username)
    return password


def drop(code: str, actor: str | None = None):
    """Xóa hẳn công ty và database. Chỉ cho tenant đã tạm khóa, không phải dữ liệu cũ."""
    with store.session() as s:
        t = s.scalar(select(Tenant).where(Tenant.tax_code == code))
        if not t:
            raise ProvisionError("Không tìm thấy công ty")
        if t.is_legacy:
            raise ProvisionError("Không xóa được database gốc từ console")
        if t.status not in (TenantStatus.SUSPENDED, TenantStatus.FAILED):
            raise ProvisionError("Phải tạm khóa công ty trước khi xóa")
        db_name, db_url = t.db_name, t.db_url
        drop_cached(code)
        eng = store.maintenance_engine(db_url)
        try:
            with eng.connect() as c:
                c.execute(text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :n"),
                          {"n": db_name})
                c.execute(text(f'DROP DATABASE IF EXISTS "{db_name}"'))
        finally:
            eng.dispose()
        s.delete(t)
        s.commit()
    store.invalidate(code)
    store.audit(actor, "tenant.drop", code, db=db_name)


def stats(t: Tenant) -> dict:
    """Số liệu nhanh của một tenant (đọc trực tiếp DB của tenant)."""
    if t.status not in (TenantStatus.ACTIVE, TenantStatus.SUSPENDED):
        return {}
    from ..extensions import db
    from ..models import AuthSession, Driver, Trailer, User, Vehicle

    try:
        app = get_app({"tax_code": t.tax_code, "db_name": t.db_name, "db_url": t.db_url, "upload_dir": t.upload_dir,
                       "name": t.name, "is_legacy": t.is_legacy, "domain": t.domain, "max_users": t.max_users,
                       "max_vehicles": t.max_vehicles, "max_trailers": t.max_trailers, "updated": t.updated_at.isoformat() if t.updated_at else ""})
        with app.app_context():
            out = {
                "users": db.session.scalar(select(func.count()).select_from(User)),
                "drivers": db.session.scalar(select(func.count()).select_from(Driver).where(Driver.status == "ACTIVE")),
                "vehicles": db.session.scalar(select(func.count()).select_from(Vehicle).where(Vehicle.status == "ACTIVE")),
                "trailers": db.session.scalar(select(func.count()).select_from(Trailer).where(Trailer.status == "ACTIVE")),
                "last_login": db.session.scalar(select(func.max(AuthSession.created_at))),
                "db_size": db.session.scalar(text("SELECT pg_size_pretty(pg_database_size(current_database()))")),
                "rev": db.session.scalar(text("SELECT version_num FROM alembic_version")),
            }
            db.session.remove()
            return out
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)[:200]}


def all_tenants(active_only: bool = False) -> list[Tenant]:
    with store.session() as s:
        stmt = select(Tenant).order_by(Tenant.created_at)
        if active_only:
            stmt = stmt.where(Tenant.status == TenantStatus.ACTIVE)
        return list(s.scalars(stmt))


def run_for_all(fn, active_only: bool = True) -> dict:
    """Chạy fn(app) trong ngữ cảnh từng tenant (cảnh báo định kỳ, migration...). Lỗi tenant này không chặn tenant khác."""
    out = {}
    for t in all_tenants(active_only):
        app = build_app(t)
        try:
            with app.app_context():
                out[t.tax_code] = fn(app)
        except Exception as exc:  # noqa: BLE001
            out[t.tax_code] = f"ERROR: {exc}"
        finally:
            _dispose(app)
    return out
