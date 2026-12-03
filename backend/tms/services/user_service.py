"""M01-04: quản lý tài khoản, khóa, đặt lại mật khẩu, phạm vi quản lý."""

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from ..common.audit import audit, snapshot
from ..common.errors import Conflict, NotFound, Unprocessable
from ..common.security import hash_password, validate_password_strength
from ..extensions import db
from ..models import ManagerScope, Role, Team, User, UserStatus
from .auth_service import revoke_all_sessions

FIELDS = ["username", "full_name", "role", "status"]


def get_user(user_id: int) -> User:
    u = db.session.get(User, user_id)
    if not u:
        raise NotFound("Không tìm thấy tài khoản")
    return u


def create_user(username: str, password: str, full_name: str, role: str, team_ids: list[int] | None = None) -> User:
    if role not in Role.ALL:
        raise Unprocessable("Vai trò không hợp lệ", field_errors={"role": ["Không hợp lệ"]})
    errs = validate_password_strength(password)
    if errs:
        raise Unprocessable("Mật khẩu chưa đạt yêu cầu", field_errors={"password": errs})
    _check_user_quota()
    u = User(username=username.strip().lower(), password_hash=hash_password(password), full_name=full_name.strip(),
             role=role, status=UserStatus.ACTIVE, must_change_password=True)
    db.session.add(u)
    try:
        db.session.flush()
    except IntegrityError as exc:
        db.session.rollback()
        raise Conflict("Tên đăng nhập đã tồn tại", field_errors={"username": ["Đã tồn tại"]}) from exc
    _set_scopes(u, team_ids or [])
    audit("user.create", "user", u.id, after=snapshot(u, FIELDS))
    db.session.commit()
    return u


def update_user(user_id: int, full_name: str | None = None, role: str | None = None,
                team_ids: list[int] | None = None) -> User:
    u = get_user(user_id)
    before = snapshot(u, FIELDS)
    if full_name is not None:
        u.full_name = full_name.strip()
    if role is not None and role != u.role:
        if role not in Role.ALL:
            raise Unprocessable("Vai trò không hợp lệ")
        u.role = role
        revoke_all_sessions(u.id, "role_changed")
    if team_ids is not None or role is not None:
        _set_scopes(u, team_ids if team_ids is not None else [s.team_id for s in u.scopes])
    audit("user.update", "user", u.id, before=before, after=snapshot(u, FIELDS))
    db.session.commit()
    return u


def _set_scopes(u: User, team_ids: list[int]) -> None:
    """Đội phụ trách chỉ có nghĩa với vai trò xem theo đội (Quản lý, Điều độ, Trưởng ca).
    Vai trò khác (kế toán, chốt kỳ, thủ quỹ, quản trị: thấy toàn công ty; tài xế: chỉ thấy mình) -> xóa đội."""
    from ..common.rbac import TEAM_SCOPE_ROLES

    if u.role not in TEAM_SCOPE_ROLES:
        u.scopes = []
        return
    if not team_ids:
        raise Unprocessable(f"{Role.LABELS[u.role]} phải được gán ít nhất một đội (chỉ thấy tài xế thuộc đội đó)",
                            field_errors={"team_ids": ["Chọn ít nhất một đội"]})
    for tid in team_ids:
        if not db.session.get(Team, tid):
            raise Unprocessable(f"Đội {tid} không tồn tại", field_errors={"team_ids": ["Không hợp lệ"]})
    # Giữ đội đã có, bỏ đội không còn chọn, thêm đội mới (không xóa hết rồi chèn lại: trùng khóa user_id + team_id)
    want = set(team_ids)
    for s in list(u.scopes):
        if s.team_id not in want:
            u.scopes.remove(s)
    have = {s.team_id for s in u.scopes}
    db.session.flush()
    for t in sorted(want - have):
        u.scopes.append(ManagerScope(team_id=t))


def set_status(user_id: int, status: str, actor_id: int) -> User:
    u = get_user(user_id)
    if status not in (UserStatus.ACTIVE, UserStatus.LOCKED):
        raise Unprocessable("Trạng thái không hợp lệ")
    if u.id == actor_id and status == UserStatus.LOCKED:
        raise Conflict("Không thể tự khóa tài khoản của mình")
    before = snapshot(u, FIELDS)
    u.status = status
    u.failed_logins = 0
    u.locked_until = None
    if status == UserStatus.LOCKED:
        revoke_all_sessions(u.id, "locked")
    audit("user.lock" if status == UserStatus.LOCKED else "user.unlock", "user", u.id,
          before=before, after=snapshot(u, FIELDS))
    db.session.commit()
    return u


def reset_password(user_id: int, new_password: str) -> User:
    u = get_user(user_id)
    errs = validate_password_strength(new_password)
    if errs:
        raise Unprocessable("Mật khẩu chưa đạt yêu cầu", field_errors={"password": errs})
    u.password_hash = hash_password(new_password)
    u.must_change_password = True
    u.failed_logins = 0
    u.locked_until = None
    revoke_all_sessions(u.id, "password_reset")
    audit("user.reset_password", "user", u.id)
    db.session.commit()
    return u


def list_users(q: str | None = None):
    stmt = select(User).order_by(User.username)
    if q:
        like = f"%{q.lower()}%"
        stmt = stmt.where(User.username.ilike(like) | User.full_name.ilike(like))
    return stmt


def create_team(code: str, name: str) -> Team:
    t = Team(code=code.strip().upper(), name=name.strip())
    db.session.add(t)
    try:
        db.session.flush()
    except IntegrityError as exc:
        db.session.rollback()
        raise Conflict("Mã đội đã tồn tại") from exc
    audit("team.create", "team", t.id, after={"code": t.code, "name": t.name})
    db.session.commit()
    return t


def _check_user_quota():
    """Giới hạn số tài khoản theo gói của công ty (khai ở console, chỉ áp dụng khi chạy nhiều công ty)."""
    from flask import current_app, has_app_context

    limit = current_app.config.get("TENANT_MAX_USERS") if has_app_context() else None
    if limit:
        n = db.session.scalar(select(func.count()).select_from(User).where(User.status == UserStatus.ACTIVE))
        if n >= limit:
            raise Unprocessable(f"Đã đạt giới hạn {limit} tài khoản của gói dịch vụ. Liên hệ nhà cung cấp để nâng gói.")
