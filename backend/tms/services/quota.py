"""Hạn mức gói thuê bao: số xe đầu kéo / romooc đang hoạt động của mỗi công ty (khai ở console).

Kiểm tra ngay trước khi ghi xuống CSDL (before_flush), nên mọi đường thêm / kích hoạt lại xe đều bị chặn:
form web, API, app, nhập Excel, đổi trạng thái "ngừng" -> "hoạt động". Xe ngừng hoạt động không tính vào gói.
"""

from flask import current_app, has_app_context
from sqlalchemy import event, func, inspect, select
from sqlalchemy.orm import Session

from ..common.errors import Unprocessable

ACTIVE = "ACTIVE"


def limits() -> dict[str, int | None]:
    if not has_app_context():
        return {"vehicles": None, "trailers": None}
    cfg = current_app.config
    return {"vehicles": cfg.get("TENANT_MAX_VEHICLES") or None, "trailers": cfg.get("TENANT_MAX_TRAILERS") or None}


def usage() -> dict:
    """Số xe / romooc đang hoạt động và hạn mức (hiện ở trang Đội xe, console)."""
    from ..extensions import db
    from ..models import Trailer, Vehicle

    lim = limits()
    out = {}
    for key, model, label in (("vehicles", Vehicle, "xe đầu kéo"), ("trailers", Trailer, "romooc")):
        n = db.session.scalar(select(func.count()).select_from(model).where(model.status == ACTIVE)) or 0
        out[key] = {"used": n, "limit": lim[key], "label": label,
                    "left": (lim[key] - n) if lim[key] else None}
    return out


def _check(session: Session, model, limit: int, label: str) -> None:
    # chỉ tính xe mới thêm (đang hoạt động) và xe vừa chuyển sang "hoạt động"; sửa tên / loại xe không bị chặn
    activating = [o for o in session.new if isinstance(o, model) and (o.status or ACTIVE) == ACTIVE]
    activating += [o for o in session.dirty if isinstance(o, model) and o.status == ACTIVE
                   and inspect(o).attrs.status.history.has_changes()]
    if not activating:
        return
    with session.no_autoflush:
        in_db = session.scalar(select(func.count()).select_from(model).where(model.status == ACTIVE)) or 0
    total = in_db + len(activating)
    if total > limit:
        raise Unprocessable(
            f"Gói dịch vụ cho phép tối đa {limit} {label} đang hoạt động (đang dùng {in_db}). "
            f"Chuyển xe không dùng sang 'ngừng hoạt động' hoặc liên hệ nhà cung cấp để nâng gói.",
            code="QUOTA_EXCEEDED")


@event.listens_for(Session, "before_flush")
def _enforce(session: Session, _ctx, _instances) -> None:
    lim = limits()
    if not (lim["vehicles"] or lim["trailers"]):
        return
    from ..models import Trailer, Vehicle

    if lim["vehicles"]:
        _check(session, Vehicle, lim["vehicles"], "xe đầu kéo")
    if lim["trailers"]:
        _check(session, Trailer, lim["trailers"], "romooc")
