"""M01-02, M01-04: đăng nhập, refresh rotation, logout, khóa tài khoản, đặt lại mật khẩu."""

from datetime import timedelta

from flask import current_app
from sqlalchemy import select, update

from ..common.audit import audit
from ..common.errors import Conflict, Unauthorized, Unprocessable
from ..common.security import (
    create_access_token,
    hash_password,
    new_refresh_token,
    new_sid,
    sha256,
    validate_password_strength,
    verify_password,
)
from ..common.timeutil import utcnow
from ..extensions import db
from ..models import AuthSession, RefreshToken, User, UserStatus

GENERIC_LOGIN_ERROR = "Tên đăng nhập hoặc mật khẩu không đúng"


def _issue_tokens(user: User, session: AuthSession) -> dict:
    access, ttl = create_access_token(user.id, user.role, session.sid)
    raw_refresh = new_refresh_token()
    db.session.add(
        RefreshToken(
            session_id=session.id,
            token_hash=sha256(raw_refresh),
            expires_at=utcnow() + current_app.config["REFRESH_TOKEN_TTL"],
        )
    )
    return {
        "access_token": access,
        "token_type": "Bearer",
        "expires_in": ttl,
        "refresh_token": raw_refresh,
    }


def authenticate(username: str, password: str) -> User:
    """Kiểm tra mật khẩu + khóa tạm khi sai nhiều lần. Dùng chung cho API và Web Admin."""
    user = db.session.scalar(select(User).where(User.username == username.strip().lower()))
    now = utcnow()
    if user is None:
        verify_password(hash_password("timing-equalizer"), password)  # giảm timing leak
        raise Unauthorized(GENERIC_LOGIN_ERROR, code="INVALID_CREDENTIALS")
    if user.status == UserStatus.LOCKED:
        raise Unauthorized("Tài khoản đã bị khóa, liên hệ quản trị", code="ACCOUNT_LOCKED")
    if user.locked_until and user.locked_until > now:
        raise Unauthorized("Đăng nhập sai nhiều lần, vui lòng thử lại sau", code="LOGIN_THROTTLED")
    if not verify_password(user.password_hash, password):
        user.failed_logins += 1
        if user.failed_logins >= current_app.config["LOGIN_MAX_FAILED"]:
            user.locked_until = now + timedelta(minutes=current_app.config["LOGIN_LOCK_MINUTES"])
            user.failed_logins = 0
            audit("auth.throttled", "user", user.id, actor_id=user.id)
        db.session.commit()
        raise Unauthorized(GENERIC_LOGIN_ERROR, code="INVALID_CREDENTIALS")
    user.failed_logins = 0
    user.locked_until = None
    return user


def login(username: str, password: str, user_agent: str | None = None) -> dict:
    user = authenticate(username, password)
    session = AuthSession(sid=new_sid(), user_id=user.id, user_agent=(user_agent or "")[:255])
    db.session.add(session)
    db.session.flush()
    tokens = _issue_tokens(user, session)
    audit("auth.login", "user", user.id, actor_id=user.id)
    db.session.commit()
    from ..common.serializers import user_out

    return {**tokens, "user": user_out(user)}


def refresh(raw_token: str) -> dict:
    rt = db.session.execute(
        select(RefreshToken).where(RefreshToken.token_hash == sha256(raw_token or "")).with_for_update()
    ).scalar_one_or_none()
    if rt is None:
        raise Unauthorized("Refresh token không hợp lệ", code="TOKEN_INVALID")
    session = rt.session
    now = utcnow()
    if rt.used_at is not None:
        # Phát hiện dùng lại refresh token đã xoay vòng -> thu hồi toàn bộ phiên
        if session.revoked_at is None:
            session.revoked_at = now
            session.revoke_reason = "refresh_reuse"
            audit("auth.refresh_reuse", "user", session.user_id, actor_id=session.user_id)
        db.session.commit()
        raise Unauthorized("Refresh token đã được sử dụng", code="TOKEN_REUSED")
    if session.revoked_at is not None:
        raise Unauthorized("Phiên đăng nhập đã bị thu hồi", code="SESSION_REVOKED")
    if rt.expires_at <= now:
        raise Unauthorized("Refresh token đã hết hạn", code="TOKEN_EXPIRED")
    user = db.session.get(User, session.user_id)
    if user is None or not user.is_active:
        raise Unauthorized("Tài khoản không hoạt động", code="ACCOUNT_LOCKED")
    rt.used_at = now
    tokens = _issue_tokens(user, session)
    db.session.commit()
    return tokens


def logout(sid: str) -> None:
    sess = db.session.scalar(select(AuthSession).where(AuthSession.sid == sid))
    if sess and sess.revoked_at is None:
        sess.revoked_at = utcnow()
        sess.revoke_reason = "logout"
        audit("auth.logout", "user", sess.user_id)
    db.session.commit()


def revoke_all_sessions(user_id: int, reason: str) -> None:
    db.session.execute(
        update(AuthSession)
        .where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=utcnow(), revoke_reason=reason)
    )


def change_password(user: User, old_password: str, new_password: str) -> None:
    if not verify_password(user.password_hash, old_password):
        raise Unprocessable("Mật khẩu hiện tại không đúng", field_errors={"old_password": ["Không đúng"]})
    errs = validate_password_strength(new_password)
    if errs:
        raise Unprocessable("Mật khẩu mới chưa đạt yêu cầu", field_errors={"new_password": errs})
    if verify_password(user.password_hash, new_password):
        raise Conflict("Mật khẩu mới phải khác mật khẩu cũ")
    user.password_hash = hash_password(new_password)
    user.must_change_password = False
    audit("auth.change_password", "user", user.id)
    db.session.commit()
