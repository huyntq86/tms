"""M16-03 / M19-02: cảnh báo định kỳ. Chạy bằng cron: `flask --app wsgi run-alerts` mỗi 15 phút."""

from datetime import timedelta

from sqlalchemy import delete, func, select

from ..common.timeutil import business_date, utcnow
from ..extensions import db
from ..models import (
    Advance,
    AdvStatus,
    Container,
    DocType,
    Document,
    Driver,
    DriverShift,
    LocationPing,
    Order,
    OrderStatus,
    Role,
    ShiftStatus,
    Trailer,
    Trip,
    TripEvent,
    TripStatus,
    Vehicle,
)
from . import notify_service as ns
from . import settings_service as cfg

FLEET_ROLES = (Role.MANAGER, Role.ADMIN)
OPS_ROLES = (Role.DISPATCHER, Role.SHIFT_LEAD)


def _owner_label(doc: Document) -> str:
    if doc.owner_type == "VEHICLE":
        v = db.session.get(Vehicle, doc.owner_id)
        return f"Xe {v.license_plate}" if v else "Xe"
    if doc.owner_type == "TRAILER":
        t = db.session.get(Trailer, doc.owner_id)
        return f"Romooc {t.plate}" if t else "Romooc"
    d = db.session.get(Driver, doc.owner_id)
    return f"Tài xế {d.full_name}" if d else "Tài xế"


def document_expiry() -> int:
    today = business_date()
    n = 0
    for doc in db.session.scalars(select(Document).where(Document.expires_on.isnot(None),
                                                         Document.expires_on <= today + timedelta(days=30))):
        left = (doc.expires_on - today).days
        bucket = "expired" if left < 0 else ("10" if left <= 10 else ("20" if left <= 20 else "30"))
        title = (f"{_owner_label(doc)}: {DocType.LABELS[doc.doc_type]} "
                 + ("đã hết hạn" if left < 0 else f"còn {left} ngày") + f" ({doc.expires_on:%d/%m/%Y})")
        users = ns.role_users(*FLEET_ROLES)
        if doc.owner_type == "DRIVER":
            users.append(ns.driver_user(doc.owner_id))
        n += ns.notify(users, "doc.expiry", title, link="/admin/r/documents",
                       dedup_key=f"doc:{doc.id}:{doc.expires_on}:{bucket}")
    return n


def maintenance_due() -> int:
    today = business_date()
    n = 0
    for v in db.session.scalars(select(Vehicle).where(Vehicle.status == "ACTIVE")):
        due = []
        if v.maint_interval_km and v.odometer_km is not None:
            next_km = (v.last_maint_km or 0) + v.maint_interval_km
            if v.odometer_km >= next_km - 500:
                due.append(f"km {v.odometer_km:,}/{next_km:,}")
        if v.maint_interval_days and v.last_maint_date:
            next_day = v.last_maint_date + timedelta(days=v.maint_interval_days)
            if today >= next_day - timedelta(days=7):
                due.append(f"ngày {next_day:%d/%m}")
        if due:
            n += ns.notify(ns.role_users(*FLEET_ROLES), "maint.due",
                           f"Xe {v.license_plate} sắp đến hạn bảo trì ({', '.join(due)})",
                           link="/admin/r/maintenances", dedup_key=f"maint:{v.id}:{v.last_maint_date}:{v.last_maint_km}")
    return n


def cutoff_soon() -> int:
    now = utcnow()
    hours = int(cfg.get("dispatch.cutoff_alert_hours"))
    n = 0
    for o in db.session.scalars(select(Order).where(Order.status.in_([OrderStatus.NEW, OrderStatus.IN_PROGRESS]),
                                                    Order.cutoff_cy.isnot(None),
                                                    Order.cutoff_cy <= now + timedelta(hours=hours))):
        open_cont = db.session.scalar(select(func.count()).where(Container.order_id == o.id,
                                                                 Container.status.in_(["NEW", "IN_PROGRESS"])))
        if not open_cont:
            continue
        late = o.cutoff_cy < now
        n += ns.notify(ns.role_users(*OPS_ROLES), "order.cutoff",
                       f"{'QUÁ' if late else 'Sắp'} cắt máng {o.ref_no}: còn {open_cont} cont chưa xong",
                       link=f"/admin/orders/{o.id}", dedup_key=f"cutoff:{o.id}:{'late' if late else 'soon'}")
    return n


def trip_watch() -> int:
    now = utcnow()
    n = 0
    timeout = int(cfg.get("dispatch.accept_timeout_min"))
    for t in db.session.scalars(select(Trip).where(Trip.status == TripStatus.ASSIGNED,
                                                   Trip.assigned_at < now - timedelta(minutes=timeout))):
        n += ns.notify(ns.team_staff(t.driver_id, OPS_ROLES), "trip.not_accepted",
                       f"Chuyến {t.code}: tài xế chưa nhận lệnh sau {timeout} phút", link=f"/admin/trips/{t.id}",
                       dedup_key=f"accept:{t.id}:{t.assigned_at:%Y%m%d%H%M}")
    idle = int(cfg.get("dispatch.idle_alert_hours"))
    for t in db.session.scalars(select(Trip).where(Trip.status == TripStatus.IN_PROGRESS)):
        last = db.session.scalar(select(func.max(TripEvent.at)).where(TripEvent.trip_id == t.id))
        if last and last < now - timedelta(hours=idle):
            n += ns.notify(ns.team_staff(t.driver_id, OPS_ROLES), "trip.idle",
                           f"Chuyến {t.code} không có mốc mới hơn {idle} giờ", link=f"/admin/trips/{t.id}",
                           dedup_key=f"idle:{t.id}:{last:%Y%m%d%H}")
    return n


def shift_watch() -> int:
    now = utcnow()
    hours = int(cfg.get("shift.forgot_checkout_hours"))
    n = 0
    for s in db.session.scalars(select(DriverShift).where(DriverShift.status == ShiftStatus.OPEN,
                                                          DriverShift.checkin_at < now - timedelta(hours=hours))):
        n += ns.notify([s.driver.user_id] + ns.team_staff(s.driver_id, (Role.SHIFT_LEAD,)), "shift.forgot",
                       f"{s.driver.full_name} chưa check-out sau {hours} giờ", link=f"/admin/shifts/{s.id}",
                       dedup_key=f"forgot:{s.id}")
    return n


def advance_overdue() -> int:
    days = int(cfg.get("advance.settle_days"))
    n = 0
    for a in db.session.scalars(select(Advance).where(Advance.status == AdvStatus.PAID,
                                                      Advance.purpose == "TRIP_COST",
                                                      Advance.paid_at < utcnow() - timedelta(days=days))):
        from .cash_service import ledger_balance

        if ledger_balance(a.driver_id) > 0:
            n += ns.notify([a.driver.user_id] + ns.role_users(Role.ACCOUNTANT), "advance.overdue",
                           f"Tạm ứng {a.code} của {a.driver.full_name} quá {days} ngày chưa giải trừ",
                           link="/admin/advances", dedup_key=f"advdue:{a.id}")
    return n


def purge_locations() -> int:
    keep = int(cfg.get("shift.location_retention_days"))
    res = db.session.execute(delete(LocationPing).where(LocationPing.at < utcnow() - timedelta(days=keep)))
    return res.rowcount or 0


def run_all() -> dict:
    out = {}
    for fn in (document_expiry, maintenance_due, cutoff_soon, trip_watch, shift_watch, advance_overdue,
               purge_locations):
        out[fn.__name__] = fn()
    db.session.commit()
    return out
