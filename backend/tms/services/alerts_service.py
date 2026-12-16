"""M16-03 / M19-02: cảnh báo định kỳ. Chạy bằng cron: `flask --app wsgi run-alerts` mỗi 15 phút."""

from datetime import timedelta

from sqlalchemy import delete, func, select

from ..common.timeutil import BUSINESS_TZ, business_date, utcnow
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


def trip_plan_watch() -> int:
    """Mốc kế hoạch chuyến: sắp tới giờ bắt đầu mà chưa giao; quá giờ bắt đầu mà chưa chạy; tự thu hồi lệnh treo."""
    now = utcnow()
    n = 0
    hours = int(cfg.get("dispatch.unassigned_alert_hours"))
    for t in db.session.scalars(select(Trip).where(Trip.status == TripStatus.PLANNED, Trip.partner_id.is_(None),
                                                   Trip.planned_start.isnot(None),
                                                   Trip.planned_start <= now + timedelta(hours=hours))):
        late = t.planned_start < now
        n += ns.notify(ns.role_users(*OPS_ROLES), "trip.unassigned_soon",
                       f"Chuyến {t.code} {'đã quá' if late else 'sắp tới'} giờ bắt đầu "
                       f"{t.planned_start.astimezone(BUSINESS_TZ):%d/%m %H:%M} nhưng chưa giao tài xế",
                       link=f"/admin/trips/{t.id}", dedup_key=f"unassigned:{t.id}:{'late' if late else 'soon'}")
    grace = int(cfg.get("dispatch.late_start_minutes"))
    for t in db.session.scalars(select(Trip).where(Trip.status.in_([TripStatus.ASSIGNED, TripStatus.ACCEPTED]),
                                                   Trip.planned_start.isnot(None),
                                                   Trip.planned_start < now - timedelta(minutes=grace))):
        n += ns.notify(ns.team_staff(t.driver_id, OPS_ROLES) + ([t.driver.user_id] if t.driver else []),
                       "trip.late_start", f"Chuyến {t.code} quá giờ bắt đầu dự kiến {grace} phút chưa có mốc",
                       link=f"/admin/trips/{t.id}", dedup_key=f"latestart:{t.id}:{t.planned_start:%Y%m%d%H%M}")
    auto = int(cfg.get("dispatch.auto_unassign_min"))
    if auto:
        for t in db.session.scalars(select(Trip).where(Trip.status == TripStatus.ASSIGNED,
                                                       Trip.assigned_at < now - timedelta(minutes=auto))
                                    .with_for_update(skip_locked=True)):
            driver = t.driver
            t.driver_id = t.vehicle_id = t.trailer_id = None
            for lg in t.legs:
                lg.driver_id = None
            t.status = TripStatus.PLANNED
            t.version += 1
            db.session.add(TripEvent(trip_id=t.id, event_type="UNASSIGN", at=now, received_at=now,
                                     note=f"Tự thu hồi: tài xế không nhận lệnh sau {auto} phút"))
            n += ns.notify(ns.team_staff(driver.id if driver else None, OPS_ROLES)
                           + ([driver.user_id] if driver else []), "trip.auto_unassigned",
                           f"Chuyến {t.code} tự thu hồi vì {driver.full_name if driver else 'tài xế'} chưa nhận lệnh",
                           link=f"/admin/trips/{t.id}", dedup_key=f"autoun:{t.id}:{t.version}")
    return n


def container_deadlines() -> int:
    """Hạn lưu bãi (hàng nhập) / hạn trả rỗng của container chưa xong."""
    today = business_date()
    days = int(cfg.get("order.deadline_alert_days"))
    n = 0
    for o in db.session.scalars(select(Order).where(Order.status.in_([OrderStatus.NEW, OrderStatus.IN_PROGRESS]))):
        for field, label in (("storage_deadline", "hạn lưu bãi"), ("empty_return_deadline", "hạn trả rỗng")):
            due = getattr(o, field)
            if not due or due > today + timedelta(days=days):
                continue
            open_cont = db.session.scalar(select(func.count()).where(Container.order_id == o.id,
                                                                     Container.status.in_(["NEW", "IN_PROGRESS"])))
            if not open_cont:
                continue
            left = (due - today).days
            n += ns.notify(ns.role_users(*OPS_ROLES), "order.deadline",
                           f"{o.ref_no}: {label} {due:%d/%m} "
                           + ("đã quá hạn" if left < 0 else f"còn {left} ngày") + f", {open_cont} cont chưa xong",
                           link=f"/admin/orders/{o.id}", dedup_key=f"{field}:{o.id}:{due}:{max(left, -1)}")
    return n


def shift_watch() -> int:
    now = utcnow()
    hours = int(cfg.get("shift.forgot_checkout_hours"))
    n = 0
    for s in db.session.scalars(select(DriverShift).where(DriverShift.status == ShiftStatus.OPEN,
                                                          DriverShift.checkin_at < now - timedelta(hours=hours))):
        n += ns.notify([s.driver.user_id] + ns.team_staff(s.driver_id, (Role.SHIFT_LEAD,)), "shift.forgot",
                       f"{s.driver.full_name} chưa kết thúc ca sau {hours} giờ", link=f"/admin/shifts/{s.id}",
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


def leg_orders() -> int:
    """Lệnh hãng tàu: chuyến sắp tới chặng hạ mà chưa có lệnh hạ; lệnh sắp hết hạn (12 giờ) khi chặng chưa xong."""
    from ..models import LegStatus, LegType, TripLeg

    now = utcnow()
    n = 0
    running = (TripStatus.ASSIGNED, TripStatus.ACCEPTED, TripStatus.IN_PROGRESS)
    for t in db.session.scalars(select(Trip).where(Trip.status.in_(running))):
        nxt = next((lg for lg in t.legs if lg.status == LegStatus.PENDING), None)
        if nxt is not None and nxt.leg_type in LegType.DROP_ORDER and not nxt.order_no and t.status == TripStatus.IN_PROGRESS:
            label = LegType.ORDER_LABELS[nxt.leg_type].lower()
            n += ns.notify(ns.team_staff(t.driver_id, OPS_ROLES), "trip.leg_order_missing",
                           f"Chuyến {t.code}: tài xế sắp tới chặng hạ nhưng chưa có {label}",
                           link=f"/admin/trips/{t.id}", dedup_key=f"legorder:{nxt.id}:missing")
    soon = now + timedelta(hours=12)
    for lg in db.session.scalars(select(TripLeg).join(Trip).where(
            Trip.status.in_(running), TripLeg.status != LegStatus.DONE, TripLeg.order_expires_at.isnot(None),
            TripLeg.order_expires_at <= soon)):
        t = lg.trip
        late = lg.order_expires_at < now
        users = ns.team_staff(t.driver_id, OPS_ROLES) if t.driver_id else ns.role_users(*OPS_ROLES)
        if t.driver_id:
            users.append(ns.driver_user(t.driver_id))
        label = LegType.ORDER_LABELS.get(lg.leg_type, "Lệnh")
        local = lg.order_expires_at.astimezone(BUSINESS_TZ)
        n += ns.notify(users, "trip.leg_order_expiry",
                       f"Chuyến {t.code}: {label.lower()} {lg.order_no or ''} {'ĐÃ HẾT HẠN' if late else 'sắp hết hạn'}"
                       f" ({local:%H:%M %d/%m})", link=f"/admin/trips/{t.id}",
                       dedup_key=f"legorder:{lg.id}:{'late' if late else 'soon'}:{lg.order_expires_at:%Y%m%d%H%M}")
    return n


def run_all() -> dict:
    out = {}
    from . import plan_service

    for fn in (document_expiry, maintenance_due, cutoff_soon, trip_watch, trip_plan_watch, container_deadlines,
               shift_watch, advance_overdue, purge_locations, plan_service.task_alerts, plan_service.hr_alerts,
               plan_service.period_alerts, leg_orders):
        out[fn.__name__] = fn()
    db.session.commit()
    return out
