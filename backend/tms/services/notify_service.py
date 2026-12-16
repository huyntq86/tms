"""Thông báo trong hệ thống (chuông trên web, danh sách trên app) + đẩy về điện thoại qua Firebase nếu đã cấu hình."""

import logging

from sqlalchemy import select

from ..extensions import db
from ..models import Driver, Notification, User, UserStatus

log = logging.getLogger("tms.notify")


def notify(user_ids, kind: str, title: str, body: str | None = None, link: str | None = None,
           dedup_key: str | None = None) -> int:
    """Thêm thông báo vào session hiện tại (commit cùng nghiệp vụ). Bỏ qua nếu dedup_key đã có cho user."""
    added = []
    for uid in {u for u in user_ids if u}:
        if dedup_key and db.session.scalar(
            select(Notification.id).where(Notification.user_id == uid, Notification.dedup_key == dedup_key)
        ):
            continue
        db.session.add(Notification(user_id=uid, kind=kind, title=title[:200], body=body, link=link,
                                    dedup_key=dedup_key))
        added.append(uid)
    if added:
        _push(added, title, body, kind, link)
    return len(added)


def driver_user(driver_id: int | None) -> int | None:
    if not driver_id:
        return None
    d = db.session.get(Driver, driver_id)
    return d.user_id if d else None


def team_staff(driver_id: int | None, roles: tuple[str, ...]) -> list[int]:
    """Người có vai trò trong `roles` phụ trách đội của tài xế (vai trò toàn công ty thì luôn nhận)."""
    d = db.session.get(Driver, driver_id) if driver_id else None
    users = db.session.scalars(select(User).where(User.role.in_(roles), User.status == UserStatus.ACTIVE)).all()
    out = []
    from ..common.rbac import data_scope

    for u in users:
        # Cùng phạm vi với quyền xem: vai trò toàn công ty, người chưa giao đội, hoặc đội phụ trách / tài xế chưa xếp đội
        if d is None or data_scope(u).allows_driver(d):
            out.append(u.id)
    return out


def role_users(*roles: str) -> list[int]:
    return list(db.session.scalars(select(User.id).where(User.role.in_(roles), User.status == UserStatus.ACTIVE)))


def users_with(perm: str) -> list[int]:
    """Người dùng đang hoạt động có quyền `perm` (theo vai trò, gồm tùy chỉnh của công ty)."""
    from ..common.rbac import ROLE_PERMS, role_perms

    roles = [r for r in ROLE_PERMS if perm in role_perms(r)]
    return role_users(*roles) if roles else []


def _push(user_ids, title, body, kind=None, link=None):
    """Đẩy về điện thoại (Firebase Cloud Messaging) sau khi giao dịch commit; chưa cấu hình FCM thì bỏ qua."""
    from flask import current_app

    from . import push_service

    try:
        push_service.queue(user_ids, title, body, {"kind": kind, "link": link,
                                                   "tenant": current_app.config.get("TENANT_CODE")})
    except Exception:  # noqa: BLE001 - thông báo đẩy không được làm hỏng nghiệp vụ
        log.warning("fcm_queue_failed", exc_info=True)
