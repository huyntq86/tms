"""Ảnh chứng từ / hóa đơn / giấy tờ: lưu trên đĩa (volume), metadata trong DB."""

import hashlib
import os
import uuid
from datetime import UTC, datetime

from flask import current_app
from sqlalchemy import select

from ..common.errors import Forbidden, NotFound, Unprocessable
from ..common.rbac import P, data_scope, has_perm
from ..extensions import db
from ..models import Attachment, Driver, DriverShift, Expense, Trip, TripEvent, User

ALLOWED = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "application/pdf": ".pdf"}
MAX_BYTES = 8 * 1024 * 1024


def _sniff(data: bytes) -> str | None:
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:5] == b"%PDF-":
        return "application/pdf"
    return None


def save(user: User, data: bytes, filename: str) -> Attachment:
    if not data:
        raise Unprocessable("File rỗng")
    if len(data) > MAX_BYTES:
        raise Unprocessable("File tối đa 8 MB")
    mime = _sniff(data)  # không tin content-type client gửi
    if mime not in ALLOWED:
        raise Unprocessable("Chỉ nhận ảnh JPG/PNG/WEBP hoặc PDF")
    now = datetime.now(UTC)
    rel = f"{now:%Y/%m}/{uuid.uuid4().hex}{ALLOWED[mime]}"
    root = current_app.config["UPLOAD_DIR"]
    full = os.path.join(root, rel)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "wb") as fh:
        fh.write(data)
    att = Attachment(path=rel, filename=(filename or "file")[:200], mime=mime, size=len(data),
                     sha256=hashlib.sha256(data).hexdigest(), uploaded_by=user.id)
    db.session.add(att)
    db.session.commit()
    return att


def claim(user: User, ids: list[int] | None, owner_type: str, owner_id: int) -> list[Attachment]:
    """Gắn các ảnh vừa upload (chưa có chủ) vào đối tượng. Chỉ người upload được gắn."""
    out = []
    for aid in ids or []:
        att = db.session.get(Attachment, aid)
        if not att or att.uploaded_by != user.id:
            raise Unprocessable(f"Ảnh #{aid} không hợp lệ", field_errors={"photo_ids": ["Không hợp lệ"]})
        if att.owner_type and (att.owner_type, att.owner_id) != (owner_type, owner_id):
            raise Unprocessable(f"Ảnh #{aid} đã gắn vào đối tượng khác")
        att.owner_type, att.owner_id = owner_type, owner_id
        out.append(att)
    return out


def list_for(owner_type: str, owner_id: int) -> list[Attachment]:
    return db.session.scalars(
        select(Attachment).where(Attachment.owner_type == owner_type, Attachment.owner_id == owner_id)
        .order_by(Attachment.id)
    ).all()


def _owner_driver_id(att: Attachment) -> int | None:
    if att.owner_type == "TRIP_EVENT":
        ev = db.session.get(TripEvent, att.owner_id)
        return db.session.get(Trip, ev.trip_id).driver_id if ev else None
    if att.owner_type == "EXPENSE":
        e = db.session.get(Expense, att.owner_id)
        return e.driver_id if e else None
    if att.owner_type == "SHIFT":
        s = db.session.get(DriverShift, att.owner_id)
        return s.driver_id if s else None
    return None


def open_for(user: User, att_id: int) -> tuple[Attachment, str]:
    att = db.session.get(Attachment, att_id)
    if not att:
        raise NotFound("Không tìm thấy file")
    allowed = att.uploaded_by == user.id
    if not allowed:
        driver_id = _owner_driver_id(att)
        if driver_id is not None:
            d = db.session.get(Driver, driver_id)
            allowed = d is not None and data_scope(user).allows_driver(d) and not has_perm(user, P.ATT_OWN)
        elif att.owner_type == "DOCUMENT":
            allowed = has_perm(user, P.FLEET_MANAGE)
    if not allowed:
        raise Forbidden("Không có quyền xem file này")
    return att, os.path.join(current_app.config["UPLOAD_DIR"], att.path)
