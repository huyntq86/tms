import hashlib
import secrets
import uuid

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from flask import current_app

from .timeutil import utcnow

_ph = PasswordHasher()  # Argon2id


def hash_password(raw: str) -> str:
    return _ph.hash(raw)


def verify_password(hashed: str, raw: str) -> bool:
    try:
        return _ph.verify(hashed, raw)
    except (VerifyMismatchError, InvalidHashError):
        return False


def validate_password_strength(raw: str) -> list[str]:
    errs = []
    if len(raw) < 8:
        errs.append("Mật khẩu tối thiểu 8 ký tự")
    if raw.isdigit() or raw.isalpha():
        errs.append("Mật khẩu cần có cả chữ và số")
    return errs


def new_sid() -> str:
    return uuid.uuid4().hex


def new_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def create_access_token(user_id: int, role: str, sid: str) -> tuple[str, int]:
    ttl = current_app.config["ACCESS_TOKEN_TTL"]
    now = utcnow()
    payload = {
        "sub": str(user_id),
        "role": role,
        "sid": sid,
        "iat": int(now.timestamp()),
        "exp": int((now + ttl).timestamp()),
        "typ": "access",
    }
    if current_app.config.get("TENANT_CODE"):
        payload["tid"] = current_app.config["TENANT_CODE"]  # token chỉ hợp lệ trong đúng công ty đã cấp
    token = jwt.encode(payload, current_app.config["JWT_SECRET"], algorithm=current_app.config["JWT_ALGORITHM"])
    return token, int(ttl.total_seconds())


def decode_access_token(token: str) -> dict:
    return jwt.decode(
        token,
        current_app.config["JWT_SECRET"],
        algorithms=[current_app.config["JWT_ALGORITHM"]],
        options={"require": ["exp", "sub", "sid"]},
    )
