"""Idempotency-Key (BR13): retry cùng key trả lại kết quả cũ; cùng key khác payload trả 409."""

import hashlib
import json
from functools import wraps

from flask import g, jsonify, make_response, request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..models import IdempotencyKey
from .errors import AppError, Conflict, Unprocessable, error_body

IN_PROGRESS = 0


def _request_hash() -> str:
    body = request.get_json(silent=True)
    canonical = json.dumps(body, sort_keys=True, ensure_ascii=False) if body is not None else ""
    raw = f"{request.method} {request.path}\n{canonical}"
    return hashlib.sha256(raw.encode()).hexdigest()


def idempotent(required: bool = False):
    def deco(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            key = request.headers.get("Idempotency-Key")
            if not key:
                if required:
                    raise Unprocessable("Thiếu header Idempotency-Key", code="IDEMPOTENCY_KEY_REQUIRED")
                return fn(*args, **kwargs)
            if len(key) > 100:
                raise Unprocessable("Idempotency-Key quá dài")

            user_id = g.user.id
            req_hash = _request_hash()
            existing = db.session.scalar(
                select(IdempotencyKey).where(IdempotencyKey.user_id == user_id, IdempotencyKey.key == key)
            )
            if existing:
                return _replay(existing, req_hash)

            record = IdempotencyKey(user_id=user_id, key=key, endpoint=request.path,
                                    request_hash=req_hash, response_status=IN_PROGRESS)
            db.session.add(record)
            try:
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                existing = db.session.scalar(
                    select(IdempotencyKey).where(IdempotencyKey.user_id == user_id, IdempotencyKey.key == key)
                )
                return _replay(existing, req_hash)
            record_id = record.id

            try:
                resp = make_response(fn(*args, **kwargs))
            except Exception as exc:
                db.session.rollback()
                # Lỗi validation 4xx: lưu để retry nhận cùng kết quả.
                # Lỗi 409 / 5xx: xóa key để client có thể thử lại sau khi trạng thái thay đổi.
                rec = db.session.get(IdempotencyKey, record_id)
                if isinstance(exc, AppError) and exc.status < 500 and exc.status != 409:
                    rec.response_status = exc.status
                    rec.response_body = error_body(exc.code, exc.message, exc.field_errors, exc.extra)
                else:
                    db.session.delete(rec)
                db.session.commit()
                raise

            rec = db.session.get(IdempotencyKey, record_id)
            if resp.status_code >= 500:
                db.session.delete(rec)
            else:
                rec.response_status = resp.status_code
                rec.response_body = resp.get_json(silent=True)
            db.session.commit()
            return resp

        return wrapper

    return deco


def _replay(existing: IdempotencyKey, req_hash: str):
    if existing.request_hash != req_hash:
        raise Conflict("Idempotency-Key đã được dùng cho yêu cầu khác", code="IDEMPOTENCY_KEY_REUSED")
    if existing.response_status == IN_PROGRESS:
        raise Conflict("Thao tác này đang được xử lý, vui lòng chờ giây lát rồi thử lại", code="REQUEST_IN_PROGRESS")
    resp = jsonify(existing.response_body)
    resp.status_code = existing.response_status
    resp.headers["Idempotent-Replayed"] = "true"
    return resp
