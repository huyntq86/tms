from datetime import date, datetime
from decimal import Decimal

from flask import g, has_request_context, request

from ..extensions import db
from ..models import AuditLog

_SECRET_KEYS = {"password", "password_hash", "token", "refresh_token", "access_token", "token_hash"}


def _clean(value):
    if isinstance(value, dict):
        return {k: ("***" if k in _SECRET_KEYS else _clean(v)) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_clean(v) for v in value]
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, date | datetime):
        return value.isoformat()
    return value


def snapshot(obj, fields: list[str]) -> dict:
    return _clean({f: getattr(obj, f) for f in fields})


def audit(action: str, entity_type: str, entity_id=None, before: dict | None = None,
          after: dict | None = None, actor_id: int | None = None) -> None:
    """Ghi audit vào session hiện tại; commit cùng transaction nghiệp vụ."""
    if actor_id is None and has_request_context():
        user = getattr(g, "user", None)
        actor_id = user.id if user else None
    db.session.add(
        AuditLog(
            actor_id=actor_id,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id) if entity_id is not None else None,
            before=_clean(before) if before else None,
            after=_clean(after) if after else None,
            request_id=getattr(g, "request_id", None) if has_request_context() else None,
            ip=request.headers.get("X-Real-IP", request.remote_addr) if has_request_context() else None,
        )
    )
