"""M13–M14: đơn hàng, container, chuyến, giao lệnh, mốc chuyến, duyệt chuyến."""

import re
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from ..common.audit import audit
from ..common.errors import Conflict, Forbidden, NotFound, Unprocessable
from ..common.rbac import P, current_driver, data_scope, has_perm, require_perm
from ..common.timeutil import BUSINESS_TZ, business_date, utcnow
from ..extensions import db
from ..models import (
    Container,
    Customer,
    DocType,
    Document,
    Driver,
    DriverShift,
    LeaveRequest,
    LegStatus,
    LegType,
    Location,
    Maintenance,
    Order,
    OrderKind,
    OrderStatus,
    Partner,
    PeriodStatus,
    Role,
    ShiftStatus,
    ShippingLine,
    Trailer,
    Trip,
    TripContainer,
    TripEvent,
    TripLeg,
    TripPayLine,
    TripStatus,
    User,
    Vehicle,
)
from . import attachment_service, notify_service, pay_engine, period_service
from . import settings_service as cfg

# ------------------------------------------------------------------ helpers

ISO_VALUES = {c: v for c, v in zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                                   [10, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 23, 24, 25, 26, 27, 28, 29, 30, 31,
                                    32, 34, 35, 36, 37, 38], strict=True)}


def valid_container_no(no: str) -> bool:
    """ISO 6346: 4 chữ + 6 số + 1 số kiểm tra."""
    no = (no or "").upper().replace(" ", "").replace("-", "")
    if not re.fullmatch(r"[A-Z]{3}[UJZR]\d{7}", no):
        return False
    total = sum((ISO_VALUES[ch] if ch.isalpha() else int(ch)) * (2 ** i) for i, ch in enumerate(no[:10]))
    return (total % 11) % 10 == int(no[10])


def norm_container_no(no: str | None) -> str | None:
    if not no:
        return None
    no = no.upper().replace(" ", "").replace("-", "")
    if not valid_container_no(no):
        raise Unprocessable(f"Số container {no} chưa đúng: cần 4 chữ + 7 số và chữ số cuối phải khớp số kiểm tra. "
                            "Kiểm tra lại từng ký tự trên vỏ cont",
                            field_errors={"container_no": ["Số cont chưa đúng"]})
    return no


def _get(model, obj_id, label):
    obj = db.session.get(model, obj_id) if obj_id else None
    if not obj:
        raise NotFound(f"Không tìm thấy {label}")
    return obj


def _event(trip: Trip, event_type: str, actor_id: int | None, leg: TripLeg | None = None, note: str | None = None,
           at: datetime | None = None, **kw) -> TripEvent:
    ev = TripEvent(trip_id=trip.id, leg_id=leg.id if leg else None, event_type=event_type, at=at or utcnow(),
                   received_at=utcnow(), actor_id=actor_id, note=note, **kw)
    db.session.add(ev)
    db.session.flush()
    return ev


def _lock_trip(trip_id: int) -> Trip:
    trip = db.session.execute(
        select(Trip).where(Trip.id == trip_id).with_for_update().execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if not trip:
        raise NotFound("Không tìm thấy chuyến")
    return trip


def _scope_ok(user: User, trip: Trip) -> bool:
    """Trưởng ca / điều độ theo đội: chuyến chưa giao ai thì ai có quyền điều độ cũng thấy."""
    if trip.driver_id is None:
        return True
    return data_scope(user).allows_driver(db.session.get(Driver, trip.driver_id))


def _check_version(trip: Trip, version: int | None):
    if version is not None and version != trip.version:
        raise Conflict("Chuyến đã thay đổi, vui lòng tải lại", code="VERSION_CONFLICT",
                       extra={"current_version": trip.version})


def _next_code(prefix: str, model, col) -> str:
    stamp = f"{prefix}{business_date():%y%m}"
    n = db.session.scalar(select(func.count()).where(col.like(f"{stamp}%"))) or 0
    return f"{stamp}{n + 1:04d}"


# ------------------------------------------------------------------ orders & containers

def create_order(user: User, kind: str, ref_no: str, customer_id: int, shipping_line_id: int | None = None,
                 vessel: str | None = None, cutoff_si: datetime | None = None, cutoff_cy: datetime | None = None,
                 storage_deadline: date | None = None, empty_return_deadline: date | None = None,
                 note: str | None = None, source: str = "MANUAL", source_partner_id: int | None = None) -> Order:
    require_perm(user, P.DISPATCH)
    if kind not in OrderKind.ALL:
        raise Unprocessable("Loại đơn không hợp lệ", field_errors={"kind": ["Không hợp lệ"]})
    _get(Customer, customer_id, "khách hàng")
    if shipping_line_id:
        _get(ShippingLine, shipping_line_id, "hãng tàu")
    o = Order(kind=kind, ref_no=ref_no.strip().upper(), customer_id=customer_id, shipping_line_id=shipping_line_id,
              vessel=vessel, cutoff_si=cutoff_si, cutoff_cy=cutoff_cy, storage_deadline=storage_deadline,
              empty_return_deadline=empty_return_deadline, note=note, source=source,
              source_partner_id=source_partner_id, created_by=user.id)
    db.session.add(o)
    try:
        db.session.flush()
    except IntegrityError as exc:
        db.session.rollback()
        raise Conflict("Số booking / bill đã tồn tại cho hãng tàu này", code="ORDER_EXISTS") from exc
    audit("order.create", "order", o.id, after={"kind": kind, "ref_no": o.ref_no})
    db.session.commit()
    return o


ORDER_EDITABLE = ("shipping_line_id", "vessel", "cutoff_si", "cutoff_cy", "storage_deadline", "empty_return_deadline",
                  "note", "do_received_at", "customer_id")


def update_order(user: User, order_id: int, **fields) -> Order:
    require_perm(user, P.DISPATCH)
    o = _get(Order, order_id, "đơn hàng")
    if o.status in (OrderStatus.DONE, OrderStatus.CANCELLED):
        raise Conflict("Đơn đã hoàn thành / hủy", code="INVALID_STATE")
    for k, v in fields.items():
        if k in ORDER_EDITABLE:
            setattr(o, k, v)
    audit("order.update", "order", o.id, after={k: str(v) for k, v in fields.items()})
    db.session.commit()
    return o


def cancel_order(user: User, order_id: int, reason: str) -> Order:
    require_perm(user, P.DISPATCH)
    o = _get(Order, order_id, "đơn hàng")
    active = db.session.scalar(select(func.count()).where(
        Trip.order_id == o.id, Trip.status.in_([TripStatus.IN_PROGRESS, TripStatus.COMPLETED, TripStatus.APPROVED,
                                                TripStatus.LOCKED])))
    if active:
        raise Conflict("Đơn đã có chuyến đang chạy / hoàn thành, không hủy được", code="INVALID_STATE")
    for t in db.session.scalars(select(Trip).where(Trip.order_id == o.id, Trip.status.in_(TripStatus.OPEN))):
        t.status = TripStatus.CANCELLED
        _event(t, "CANCEL", user.id, note=reason)
    o.status = OrderStatus.CANCELLED
    for c in o.containers:
        c.status = "CANCELLED"
    audit("order.cancel", "order", o.id, after={"reason": reason})
    db.session.commit()
    return o


def add_container(user: User, order_id: int, size_type: str, container_no: str | None = None,
                  seal_no: str | None = None, weight_kg: int | None = None, loc_a_id: int | None = None,
                  loc_b_id: int | None = None, loc_c_id: int | None = None, note: str | None = None,
                  commit: bool = True) -> Container:
    require_perm(user, P.DISPATCH)
    o = _get(Order, order_id, "đơn hàng")
    if o.status == OrderStatus.CANCELLED:
        raise Conflict("Đơn đã hủy")
    if not re.fullmatch(r"(20|40|45)[A-Z]{2}", (size_type or "").upper()):
        raise Unprocessable("Loại cont dạng 20DC / 40DC / 40HC / 45HC / 20RF...", field_errors={"size_type": ["Sai"]})
    for lid in (loc_a_id, loc_b_id, loc_c_id):
        if lid:
            _get(Location, lid, "địa điểm")
    no = norm_container_no(container_no)
    if no:
        dup = db.session.scalar(select(Container).where(Container.order_id == o.id, Container.container_no == no))
        if dup:
            raise Conflict(f"Container {no} đã có trong đơn")
    c = Container(order_id=o.id, size_type=size_type.upper(), container_no=no, seal_no=seal_no, weight_kg=weight_kg,
                  loc_a_id=loc_a_id, loc_b_id=loc_b_id, loc_c_id=loc_c_id, note=note)
    db.session.add(c)
    db.session.flush()
    audit("container.create", "container", c.id, after={"order": o.ref_no, "no": no, "size": c.size_type})
    if commit:
        db.session.commit()
    return c


def update_container(user: User, container_id: int, **fields) -> Container:
    require_perm(user, P.DISPATCH)
    c = _get(Container, container_id, "container")
    if "container_no" in fields:
        fields["container_no"] = norm_container_no(fields["container_no"])
    for k in ("container_no", "seal_no", "weight_kg", "loc_a_id", "loc_b_id", "loc_c_id", "note", "size_type"):
        if k in fields:
            setattr(c, k, fields[k])
    audit("container.update", "container", c.id, after={k: str(v) for k, v in fields.items()})
    db.session.commit()
    return c


def refresh_order_status(order: Order) -> None:
    trips = db.session.scalars(select(Trip).where(Trip.order_id == order.id, Trip.status != TripStatus.CANCELLED)).all()
    if order.status == OrderStatus.CANCELLED:
        return
    if any(t.status != TripStatus.PLANNED for t in trips):
        order.status = OrderStatus.IN_PROGRESS
    done_types = {}
    for t in trips:
        for lg in t.legs:
            if lg.status == LegStatus.DONE:
                for c in t.containers:
                    done_types.setdefault(c.id, set()).add(lg.leg_type)
    required = [lt for lt, _ in LegType.TEMPLATE[order.kind]]
    all_done = bool(order.containers)
    for c in order.containers:
        if c.status == "CANCELLED":
            continue
        got = done_types.get(c.id, set())
        if set(required) <= got:
            c.status = "DONE"
        else:
            all_done = False
            if got:
                c.status = "IN_PROGRESS"
    if all_done:
        order.status = OrderStatus.DONE


# ------------------------------------------------------------------ trips

def create_trip(user: User, order_id: int, container_ids: list[int], legs: list[dict] | None = None,
                leg_types: list[str] | None = None, planned_start: datetime | None = None,
                distance_km: float | None = None, note: str | None = None, commit: bool = True) -> Trip:
    """legs: [{leg_type, location_id}] đặt tay; hoặc leg_types = tập con của mẫu theo loại đơn (vd chỉ LẤY RỖNG)."""
    require_perm(user, P.DISPATCH)
    order = _get(Order, order_id, "đơn hàng")
    if order.status in (OrderStatus.CANCELLED, OrderStatus.DONE):
        raise Conflict("Đơn đã hủy / hoàn thành")
    containers = [_get(Container, cid, "container") for cid in container_ids]
    if any(c.order_id != order.id for c in containers):
        raise Unprocessable("Container không thuộc đơn này")
    if order.kind != OrderKind.DOMESTIC and not containers:
        raise Unprocessable("Chọn ít nhất một container", field_errors={"container_ids": ["Bắt buộc"]})
    if legs is None:
        first = containers[0] if containers else None
        tpl = LegType.TEMPLATE[order.kind]
        legs = [{"leg_type": lt, "location_id": getattr(first, f"{attr}_id") if first else None}
                for lt, attr in tpl if not leg_types or lt in leg_types]
    if not legs:
        raise Unprocessable("Chuyến phải có ít nhất một chặng")
    trip = Trip(code=_next_code("CH", Trip, Trip.code), order_id=order.id, status=TripStatus.PLANNED,
                planned_start=planned_start, distance_km=distance_km, dispatch_note=note, created_by=user.id)
    db.session.add(trip)
    db.session.flush()
    for c in containers:
        trip.trip_containers.append(TripContainer(container_id=c.id))
    for i, lg in enumerate(legs, 1):
        if lg["leg_type"] not in LegType.ALL:
            raise Unprocessable(f"Loại chặng không hợp lệ: {lg['leg_type']}")
        if lg.get("location_id"):
            _get(Location, lg["location_id"], "địa điểm")
        trip.legs.append(TripLeg(seq=i, leg_type=lg["leg_type"], location_id=lg.get("location_id"),
                                 note=lg.get("note")))
    db.session.flush()
    _event(trip, "CREATE", user.id)
    audit("trip.create", "trip", trip.id, after={"code": trip.code, "order": order.ref_no,
                                                 "containers": [c.container_no for c in containers]})
    if commit:
        db.session.commit()
    return trip


def create_trips_for_order(user: User, order_id: int, per_container: bool = True,
                           leg_types: list[str] | None = None) -> list[Trip]:
    order = _get(Order, order_id, "đơn hàng")
    planned = {tc.container_id for t in db.session.scalars(select(Trip).where(
        Trip.order_id == order.id, Trip.status != TripStatus.CANCELLED)) for tc in t.trip_containers}
    pending = [c for c in order.containers if c.id not in planned and c.status != "CANCELLED"]
    if not pending:
        raise Conflict("Tất cả container đã có chuyến")
    groups = [[c] for c in pending] if per_container else [pending]
    trips = [create_trip(user, order.id, [c.id for c in g], leg_types=leg_types, commit=False) for g in groups]
    db.session.commit()
    return trips


def quick_dispatch(user: User, kind: str, ref_no: str, customer_id: int, containers: list[dict],
                   shipping_line_id: int | None = None, vessel: str | None = None,
                   cutoff_cy: datetime | None = None, empty_return_deadline: date | None = None,
                   storage_deadline: date | None = None, loc_a_id: int | None = None, loc_b_id: int | None = None,
                   loc_c_id: int | None = None, planned_start: datetime | None = None, per_container: bool = True,
                   driver_id: int | None = None, vehicle_id: int | None = None, trailer_id: int | None = None,
                   force: bool = False, distance_km: float | None = None, note: str | None = None,
                   pickup_order: dict | None = None, drop_order: dict | None = None,
                   pickup_files: list[int] | None = None, drop_files: list[int] | None = None) -> dict:
    """Lệnh điều độ một bước: booking / bill xuất nhập + container + điểm lấy / đóng-rút / hạ-trả + giao tài xế.

    containers: [{size_type, qty?, container_no?, seal_no?, weight_kg?}] (qty > 1 khi chưa biết số cont).
    Không giao được tài xế (chưa vào ca, giấy tờ hết hạn...) thì đơn và chuyến vẫn được tạo, trả về lý do.
    """
    require_perm(user, P.DISPATCH)
    rows = []
    for c in containers or []:
        qty = int(c.get("qty") or 1)
        if qty < 1 or qty > 50:
            raise Unprocessable("Số lượng cont 1 – 50", field_errors={"containers": ["Không hợp lệ"]})
        if c.get("container_no") and qty > 1:
            raise Unprocessable("Đã nhập số cont thì số lượng là 1", field_errors={"containers": ["Không hợp lệ"]})
        rows += [c] * qty
    if kind != OrderKind.DOMESTIC and not rows:
        raise Unprocessable("Nhập ít nhất một container", field_errors={"containers": ["Bắt buộc"]})
    if driver_id:  # kiểm tra trước để không tạo đơn rồi mới báo sai tài xế
        d = _get(Driver, driver_id, "tài xế")
        if not data_scope(user).allows_driver(d):
            raise NotFound("Không tìm thấy tài xế")
    order = create_order(user, kind, ref_no, customer_id, shipping_line_id, vessel, cutoff_cy=cutoff_cy,
                         storage_deadline=storage_deadline, empty_return_deadline=empty_return_deadline, note=note)
    try:
        conts = [add_container(user, order.id, c["size_type"], c.get("container_no"), c.get("seal_no"),
                               c.get("weight_kg"), loc_a_id, loc_b_id, loc_c_id, commit=False) for c in rows]
        groups = [[c] for c in conts] if per_container else ([conts] if conts else [[]])
        trips = [create_trip(user, order.id, [c.id for c in g], planned_start=planned_start,
                             distance_km=distance_km, commit=False) for g in groups]
        _event(trips[0], "QUICK", user.id, note="Lệnh điều độ nhanh")
        # lệnh lấy cont / lệnh hạ cont của hãng tàu: ghi vào chặng lấy đầu tiên và chặng hạ cuối cùng mỗi chuyến
        db.session.flush()
        for t in trips:
            pick = next((lg for lg in t.legs if lg.leg_type in LegType.PICKUP_ORDER), None)
            drop = next((lg for lg in reversed(t.legs) if lg.leg_type in LegType.DROP_ORDER), None)
            if pick is not None:
                _apply_leg_order(pick, pickup_order)
            if drop is not None:
                _apply_leg_order(drop, drop_order)
        db.session.commit()
        for ids, kinds in ((pickup_files, LegType.PICKUP_ORDER), (drop_files, LegType.DROP_ORDER)):
            if not ids:
                continue
            legs = [next((lg for lg in t.legs if lg.leg_type in kinds), None) for t in trips]
            legs = [lg for lg in legs if lg is not None]
            if legs:
                files = attachment_service.claim(user, ids, "LEG_ORDER", legs[0].id)
                for lg in legs[1:]:  # cùng một lệnh cho mọi chuyến của đơn
                    for f in files:
                        attachment_service.copy_to(f, "LEG_ORDER", lg.id)
        db.session.commit()
    except Exception:
        db.session.rollback()
        db.session.delete(db.session.get(Order, order.id))  # đơn vừa tạo: bỏ luôn để nhập lại
        db.session.commit()
        raise
    problems: list[str] = []
    assigned: list[int] = []
    if driver_id:
        for t in trips:
            try:
                assign(user, t.id, driver_id, vehicle_id, trailer_id, force=force)
                assigned.append(t.id)
            except Conflict as exc:
                db.session.rollback()
                problems.append(f"{t.code}: {exc.message}")
    return {"order": db.session.get(Order, order.id), "trips": [db.session.get(Trip, t.id) for t in trips],
            "assigned": assigned, "problems": problems}


def _apply_leg_order(leg: TripLeg, info: dict | None) -> bool:
    """Ghi lệnh (số lệnh, PIN, hạn, ghi chú) vào chặng; trả về True nếu có thay đổi."""
    if not info:
        return False
    changed = False
    for key, col, size in (("no", "order_no", 60), ("pin", "order_pin", 60), ("note", "order_note", 255)):
        if key in info:
            val = (str(info[key]).strip() or None) if info[key] is not None else None
            if val and len(val) > size:
                raise Unprocessable(f"Quá dài (tối đa {size} ký tự)", field_errors={col: ["Quá dài"]})
            if getattr(leg, col) != val:
                setattr(leg, col, val)
                changed = True
    if "expires_at" in info and leg.order_expires_at != info["expires_at"]:
        leg.order_expires_at = info["expires_at"]
        changed = True
    return changed


def set_leg_order(user: User, trip_id: int, leg_id: int, info: dict, location_id: int | None = None,
                  attachment_ids: list[int] | None = None) -> TripLeg:
    """Điều độ nhập / bổ sung lệnh hãng tàu cho một chặng (vd lệnh hạ có sau khi đã giao tài xế); đổi nơi lấy / hạ
    khi chặng chưa tới. Tài xế đang giữ chuyến nhận thông báo ngay."""
    require_perm(user, P.DISPATCH)
    trip = _lock_trip(trip_id)
    if trip.status in (TripStatus.CANCELLED, TripStatus.APPROVED, TripStatus.LOCKED):
        raise Conflict("Chuyến đã hủy hoặc đã duyệt, không sửa lệnh được", code="INVALID_STATE")
    leg = next((lg for lg in trip.legs if lg.id == leg_id), None)
    if not leg:
        raise NotFound("Không tìm thấy chặng")
    changed = _apply_leg_order(leg, info)
    moved = False
    if location_id and location_id != leg.location_id:
        if leg.status != LegStatus.PENDING:
            raise Conflict("Tài xế đã tới chặng này, không đổi địa điểm được", code="INVALID_STATE")
        _get(Location, location_id, "địa điểm")
        leg.location_id = location_id
        moved = changed = True
    files = attachment_service.claim(user, attachment_ids, "LEG_ORDER", leg.id) if attachment_ids else []
    if not changed and not files:
        return leg
    label = LegType.ORDER_LABELS.get(leg.leg_type, "Lệnh")
    _event(trip, "LEG_ORDER", user.id, leg, note=f"{label}: {leg.order_no or '—'}" + (" · đổi địa điểm" if moved else ""))
    audit("trip.leg_order", "trip", trip.id, after={"leg": leg.seq, "order_no": leg.order_no, "moved": moved})
    db.session.commit()
    if trip.driver_id and trip.status in (TripStatus.ASSIGNED, TripStatus.ACCEPTED, TripStatus.IN_PROGRESS):
        where = f" – nơi mới: {leg.location.name}" if moved and leg.location else ""
        notify_service.notify([notify_service.driver_user(trip.driver_id)], "trip.leg_order",
                              f"Chuyến {trip.code}: cập nhật {label.lower()}{where}",
                              f"Số lệnh {leg.order_no or '—'}" + (f" · PIN {leg.order_pin}" if leg.order_pin else ""),
                              link=f"/trips/{trip.id}")
    return leg


def update_trip(user: User, trip_id: int, version: int | None = None, legs: list[dict] | None = None,
                **fields) -> Trip:
    require_perm(user, P.DISPATCH)
    trip = _lock_trip(trip_id)
    _check_version(trip, version)
    if trip.status not in (TripStatus.PLANNED, TripStatus.ASSIGNED, TripStatus.ACCEPTED):
        raise Conflict("Chỉ sửa được chuyến chưa chạy", code="INVALID_STATE")
    for k in ("planned_start", "distance_km", "dispatch_note"):
        if k in fields:
            setattr(trip, k, fields[k])
    if legs is not None:
        trip.legs.clear()
        db.session.flush()
        for i, lg in enumerate(legs, 1):
            if lg["leg_type"] not in LegType.ALL:
                raise Unprocessable("Loại chặng không hợp lệ")
            trip.legs.append(TripLeg(seq=i, leg_type=lg["leg_type"], location_id=lg.get("location_id")))
    trip.version += 1
    audit("trip.update", "trip", trip.id, after={k: str(v) for k, v in fields.items()})
    db.session.commit()
    return trip


def availability_problems(driver: Driver | None, vehicle: Vehicle | None, trailer: Trailer | None,
                          day: date | None = None) -> list[str]:
    day = day or business_date()
    problems = []
    if driver:
        if driver.status != "ACTIVE":
            problems.append("Tài xế ngừng hoạt động")
        problems += _expired_docs("DRIVER", driver.id, day, f"Tài xế {driver.driver_code}")
    if vehicle:
        if vehicle.status != "ACTIVE":
            problems.append(f"Xe {vehicle.license_plate} ngừng hoạt động")
        if db.session.scalar(select(Maintenance.id).where(Maintenance.vehicle_id == vehicle.id,
                                                          Maintenance.status == "OPEN")):
            problems.append(f"Xe {vehicle.license_plate} đang bảo trì / sửa chữa")
        problems += _expired_docs("VEHICLE", vehicle.id, day, f"Xe {vehicle.license_plate}")
    if trailer:
        if trailer.status != "ACTIVE":
            problems.append(f"Romooc {trailer.plate} ngừng hoạt động")
        if db.session.scalar(select(Maintenance.id).where(Maintenance.trailer_id == trailer.id,
                                                          Maintenance.status == "OPEN")):
            problems.append(f"Romooc {trailer.plate} đang sửa chữa")
        problems += _expired_docs("TRAILER", trailer.id, day, f"Romooc {trailer.plate}")
    return problems


def leave_problems(driver: Driver, day: date | None = None) -> list[str]:
    """Tài xế có đơn nghỉ đã duyệt trùng ngày: không giao / không chuyển chuyến cho người đang nghỉ."""
    day = day or business_date()
    lv = db.session.scalar(select(LeaveRequest).where(
        LeaveRequest.driver_id == driver.id, LeaveRequest.status == "APPROVED",
        LeaveRequest.date_from <= day, LeaveRequest.date_to >= day).limit(1))
    if not lv:
        return []
    return [f"Tài xế {driver.driver_code} đang nghỉ phép ({lv.date_from:%d/%m} – {lv.date_to:%d/%m})"]


def on_leave_ids(day: date | None = None) -> set[int]:
    day = day or business_date()
    return set(db.session.scalars(select(LeaveRequest.driver_id).where(
        LeaveRequest.status == "APPROVED", LeaveRequest.date_from <= day, LeaveRequest.date_to >= day)))


def _expired_docs(owner_type: str, owner_id: int, day: date, who: str) -> list[str]:
    out = []
    for dt in DocType.BLOCKING:
        latest = db.session.scalar(select(func.max(Document.expires_on)).where(
            Document.owner_type == owner_type, Document.owner_id == owner_id, Document.doc_type == dt))
        if latest is not None and latest < day:
            out.append(f"{who}: {DocType.LABELS[dt]} hết hạn {latest:%d/%m/%Y}")
    return out


def equipment_conflicts(driver_id: int, vehicle: Vehicle | None, trailer: Trailer | None,
                        trip_id: int | None = None) -> list[str]:
    """Xe / romooc đang trong ca của tài xế khác hoặc đang chạy chuyến của tài xế khác."""
    out = []
    for obj, col_s, col_t, label in ((vehicle, DriverShift.vehicle_id, Trip.vehicle_id, "Xe"),
                                     (trailer, DriverShift.trailer_id, Trip.trailer_id, "Romooc")):
        if obj is None:
            continue
        name = obj.license_plate if label == "Xe" else obj.plate
        sh = db.session.scalar(select(DriverShift).where(col_s == obj.id, DriverShift.status == ShiftStatus.OPEN,
                                                         DriverShift.driver_id != driver_id))
        if sh:
            out.append(f"{label} {name} đang trong ca của {sh.driver.full_name}")
            continue
        busy = db.session.scalar(select(Trip).where(col_t == obj.id, Trip.status == TripStatus.IN_PROGRESS,
                                                    Trip.driver_id != driver_id, Trip.id != (trip_id or 0)))
        if busy:
            out.append(f"{label} {name} đang chạy chuyến {busy.code}")
    return out


def trip_mode() -> bool:
    """Giao theo chuyến: không bắt buộc tài xế vào ca (ca vẫn dùng được nếu công ty muốn)."""
    return cfg.get("dispatch.mode") != "SHIFT"


def need_shift(key: str = "dispatch.require_open_shift") -> bool:
    return not trip_mode() and bool(cfg.get(key))


def default_equipment(driver_id: int) -> tuple[int | None, int | None]:
    """Xe / romooc mặc định khi giao: xe đang nhận ca > xe phân bổ cho tài xế > xe, romooc của chuyến gần nhất."""
    shift = open_shift(driver_id)
    if shift:
        return shift.vehicle_id, shift.trailer_id
    from . import fleet_service

    v = fleet_service.default_vehicle(driver_id, business_date())
    last = db.session.scalar(select(Trip).where(Trip.driver_id == driver_id, Trip.vehicle_id.isnot(None),
                                                Trip.status != TripStatus.CANCELLED).order_by(Trip.id.desc()).limit(1))
    return (v.id if v else (last.vehicle_id if last else None)), (last.trailer_id if last else None)


def equipment_board(exclude_trip_id: int | None = None) -> dict[str, list[dict]]:
    """Xe / romooc đang hoạt động kèm tình trạng để điều độ chọn: đang trong lệnh nào chưa xong, ca của ai,
    đang bảo trì. Xe rảnh xếp trước. exclude_trip_id: bỏ qua chính chuyến đang giao."""
    busy: dict[tuple[str, int], list[str]] = {}
    for t in db.session.scalars(select(Trip).where(Trip.status.in_(TripStatus.ACTIVE)).order_by(Trip.id)):
        if t.id == exclude_trip_id:
            continue
        who = t.driver.full_name if t.driver else (t.partner.name if t.partner else "chưa giao tài xế")
        note = f"đang lệnh {t.code} ({who}, {TripStatus.LABELS.get(t.status, t.status).lower()})"
        if t.vehicle_id:
            busy.setdefault(("V", t.vehicle_id), []).append(note)
        if t.trailer_id:
            busy.setdefault(("T", t.trailer_id), []).append(note)
    for sh in db.session.scalars(select(DriverShift).where(DriverShift.status == ShiftStatus.OPEN)):
        if sh.vehicle_id and ("V", sh.vehicle_id) not in busy:
            busy.setdefault(("V", sh.vehicle_id), []).append(f"trong ca của {sh.driver.full_name}")
        if sh.trailer_id and ("T", sh.trailer_id) not in busy:
            busy.setdefault(("T", sh.trailer_id), []).append(f"trong ca của {sh.driver.full_name}")
    for m in db.session.scalars(select(Maintenance).where(Maintenance.status == "OPEN")):
        if m.vehicle_id:
            busy.setdefault(("V", m.vehicle_id), []).insert(0, "đang bảo trì / sửa chữa")
        if m.trailer_id:
            busy.setdefault(("T", m.trailer_id), []).insert(0, "đang sửa chữa")

    def build(kind, model, plate_attr):
        out = []
        for x in db.session.scalars(select(model).where(model.status == "ACTIVE")):
            notes = busy.get((kind, x.id), [])
            plate = getattr(x, plate_attr)
            out.append({"id": x.id, "plate": plate, "busy": bool(notes), "note": "; ".join(notes),
                        "label": plate + (f" · {'; '.join(notes)}" if notes else " · rảnh")})
        out.sort(key=lambda r: (r["busy"], r["plate"]))
        return out

    return {"vehicles": build("V", Vehicle, "license_plate"), "trailers": build("T", Trailer, "plate")}


def open_shift(driver_id: int) -> DriverShift | None:
    return db.session.scalar(select(DriverShift).where(DriverShift.driver_id == driver_id,
                                                       DriverShift.status == ShiftStatus.OPEN))


def assign(user: User, trip_id: int, driver_id: int, vehicle_id: int | None = None, trailer_id: int | None = None,
           version: int | None = None, force: bool = False) -> Trip:
    require_perm(user, P.DISPATCH)
    trip = _lock_trip(trip_id)
    _check_version(trip, version)
    if trip.status not in (TripStatus.PLANNED, TripStatus.ASSIGNED):
        raise Conflict("Chỉ giao được chuyến chưa nhận", code="INVALID_STATE")
    driver = _get(Driver, driver_id, "tài xế")
    if not data_scope(user).allows_driver(driver):
        raise NotFound("Không tìm thấy tài xế")
    shift = open_shift(driver.id)
    if vehicle_id is None or trailer_id is None:
        dv, dt = default_equipment(driver.id)
        vehicle_id = vehicle_id if vehicle_id is not None else dv
        trailer_id = trailer_id if trailer_id is not None else dt
    vehicle = _get(Vehicle, vehicle_id, "xe") if vehicle_id else None
    trailer = _get(Trailer, trailer_id, "romooc") if trailer_id else None
    problems = availability_problems(driver, vehicle, trailer)
    problems += equipment_conflicts(driver.id, vehicle, trailer, trip.id)
    if need_shift() and not shift:
        problems.append(f"Tài xế {driver.driver_code} chưa vào ca")
    limit = int(cfg.get("dispatch.max_active_trips"))
    active = db.session.scalar(select(func.count()).where(Trip.driver_id == driver.id, Trip.id != trip.id,
                                                          Trip.status.in_(TripStatus.ACTIVE)))
    if limit and active >= limit:
        problems.append(f"Tài xế đang có {active} lệnh chưa xong (tối đa {limit})")
    problems += leave_problems(driver)
    if problems and not (force and has_perm(user, P.TRIP_APPROVE)):
        raise Conflict("Không giao được chuyến: " + "; ".join(problems), code="NOT_AVAILABLE",
                       extra={"problems": problems})
    prev_driver = trip.driver_id
    trip.driver_id, trip.vehicle_id, trip.trailer_id = driver.id, vehicle_id, trailer_id
    trip.partner_id = None
    trip.reject_reason = None
    trip.status = TripStatus.ASSIGNED
    trip.assigned_at = utcnow()
    trip.version += 1
    for lg in trip.legs:
        lg.driver_id = driver.id
    _event(trip, "ASSIGN", user.id, data={"driver_id": driver.id, "vehicle_id": vehicle_id, "trailer_id": trailer_id,
                                          "forced": bool(problems)})
    if prev_driver and prev_driver != driver.id:
        notify_service.notify([notify_service.driver_user(prev_driver)], "trip.unassigned",
                              f"Chuyến {trip.code} đã chuyển cho tài xế khác")
    notify_service.notify([driver.user_id], "trip.assigned", f"Lệnh mới: chuyến {trip.code}",
                          f"{trip.order.ref_no} · {', '.join(c.container_no or c.size_type for c in trip.containers)}",
                          link=f"/trips/{trip.id}")
    audit("trip.assign", "trip", trip.id, after={"driver": driver.driver_code, "forced": bool(problems)})
    db.session.commit()
    return trip


def unassign(user: User, trip_id: int, reason: str | None = None) -> Trip:
    require_perm(user, P.DISPATCH)
    trip = _lock_trip(trip_id)
    if not _scope_ok(user, trip):
        raise NotFound("Không tìm thấy chuyến")
    if trip.status not in (TripStatus.ASSIGNED, TripStatus.ACCEPTED):
        raise Conflict("Chỉ thu hồi được lệnh chưa chạy", code="INVALID_STATE")
    notify_service.notify([notify_service.driver_user(trip.driver_id)], "trip.unassigned",
                          f"Chuyến {trip.code} đã bị thu hồi", reason)
    trip.driver_id = trip.vehicle_id = trip.trailer_id = None
    for lg in trip.legs:
        lg.driver_id = None
    trip.status = TripStatus.PLANNED
    trip.version += 1
    _event(trip, "UNASSIGN", user.id, note=reason)
    db.session.commit()
    return trip


def outsource(user: User, trip_id: int, partner_id: int, partner_cost: Decimal | None, note: str | None = None) -> Trip:
    require_perm(user, P.DISPATCH)
    trip = _lock_trip(trip_id)
    if trip.status not in (TripStatus.PLANNED, TripStatus.ASSIGNED, TripStatus.ACCEPTED):
        raise Conflict("Chỉ chuyển đối tác chuyến chưa chạy", code="INVALID_STATE")
    _get(Partner, partner_id, "đối tác")
    if trip.driver_id:
        notify_service.notify([notify_service.driver_user(trip.driver_id)], "trip.unassigned",
                              f"Chuyến {trip.code} đã chuyển cho đối tác")
    trip.partner_id, trip.partner_cost = partner_id, partner_cost
    trip.driver_id = trip.vehicle_id = trip.trailer_id = None
    for lg in trip.legs:
        lg.driver_id = None
    trip.status = TripStatus.ACCEPTED
    trip.accepted_at = utcnow()
    trip.version += 1
    _event(trip, "OUTSOURCE", user.id, note=note, data={"partner_id": partner_id, "cost": str(partner_cost)})
    audit("trip.outsource", "trip", trip.id, after={"partner_id": partner_id, "cost": partner_cost})
    db.session.commit()
    return trip


def _driver_trip(user: User, trip_id: int, acting: bool = False) -> tuple[Trip, Driver]:
    """acting=True: thao tác trên chuyến (nhận lệnh, báo mốc, sửa số cont, báo sự cố) chỉ dành cho tài xế
    đang được giao. Tài xế cũ sau khi chuyến chuyển người vẫn xem được (và kê chi phí phần mình đã chạy)."""
    driver = current_driver(user)
    trip = _lock_trip(trip_id)
    if trip.driver_id != driver.id and not any(lg.driver_id == driver.id for lg in trip.legs):
        raise NotFound("Không tìm thấy chuyến")
    if acting and trip.driver_id != driver.id:
        raise Conflict(f"Chuyến {trip.code} đã chuyển cho tài xế khác, bạn không thao tác trên chuyến này nữa",
                       code="HANDED_OVER")
    return trip, driver


def respond(user: User, trip_id: int, accept: bool, reason: str | None = None) -> Trip:
    """Tài xế nhận / từ chối lệnh."""
    trip, driver = _driver_trip(user, trip_id, acting=True)
    if trip.status != TripStatus.ASSIGNED:
        raise Conflict("Lệnh không ở trạng thái chờ nhận", code="INVALID_STATE")
    if accept and need_shift("dispatch.require_shift_to_accept") and not open_shift(driver.id):
        raise Conflict("Bạn cần vào ca trước khi nhận lệnh", code="NO_OPEN_SHIFT")
    if accept:
        trip.status = TripStatus.ACCEPTED
        trip.accepted_at = utcnow()
        _event(trip, "ACCEPT", user.id)
    else:
        reason = (reason or "").strip()
        if not reason:
            raise Unprocessable("Từ chối lệnh phải có lý do", code="REASON_REQUIRED",
                                field_errors={"reason": ["Bắt buộc"]})
        trip.status = TripStatus.PLANNED
        trip.reject_reason = reason
        trip.driver_id = trip.vehicle_id = trip.trailer_id = None
        for lg in trip.legs:
            lg.driver_id = None
        _event(trip, "REJECT", user.id, note=reason)
        notify_service.notify(notify_service.team_staff(driver.id, ("DISPATCHER", "SHIFT_LEAD")), "trip.rejected",
                              f"{driver.full_name} từ chối chuyến {trip.code}", reason, link=f"/admin/trips/{trip.id}")
    trip.version += 1
    db.session.commit()
    return trip


def _effective_time(client_at: datetime | None) -> tuple[datetime, bool, datetime | None]:
    """Giờ hiệu lực của mốc: dùng giờ máy nếu hợp lý (gửi bù khi mất sóng), không tin vô điều kiện."""
    now = utcnow()
    if client_at is None:
        return now, False, None
    if client_at.tzinfo is None:  # app gửi giờ máy không kèm múi giờ: coi là giờ Việt Nam
        client_at = client_at.replace(tzinfo=BUSINESS_TZ)
    if client_at > now + timedelta(minutes=2) or client_at < now - timedelta(hours=24):
        return now, False, client_at
    late = (now - client_at) > timedelta(minutes=int(cfg.get("trip.late_sync_minutes")))
    return client_at, late, client_at


def milestone(user: User, trip_id: int, leg_id: int, action: str, lat: float | None = None,
              lng: float | None = None, accuracy_m: float | None = None, mock_location: bool = False,
              client_at: datetime | None = None, photo_ids: list[int] | None = None,
              container_no: str | None = None, seal_no: str | None = None, note: str | None = None,
              container_id: int | None = None) -> Trip:
    """Tài xế (hoặc điều độ thay cho chuyến đối tác) báo mốc ARRIVE / DONE của một chặng."""
    if action not in ("ARRIVE", "DONE"):
        raise Unprocessable("Thao tác báo mốc chỉ có Đã đến hoặc Hoàn thành")
    if has_perm(user, P.ATT_OWN):
        trip, driver = _driver_trip(user, trip_id, acting=True)
        if need_shift() and not open_shift(driver.id):
            raise Conflict("Bạn cần vào ca trước khi báo mốc", code="NO_OPEN_SHIFT")
    else:
        require_perm(user, P.DISPATCH)
        trip = _lock_trip(trip_id)
        if not _scope_ok(user, trip):
            raise NotFound("Không tìm thấy chuyến")
        if trip.driver_id and not (note or "").strip():
            raise Unprocessable("Báo mốc thay tài xế phải ghi lý do", code="REASON_REQUIRED",
                                field_errors={"note": ["Bắt buộc"]})
    if trip.status not in (TripStatus.ACCEPTED, TripStatus.IN_PROGRESS):
        raise Conflict("Chuyến chưa được nhận hoặc đã hoàn thành", code="INVALID_STATE")
    leg = next((lg for lg in trip.legs if lg.id == leg_id), None)
    if not leg:
        raise NotFound("Không tìm thấy chặng")
    if leg.status in (LegStatus.DONE, LegStatus.SKIPPED):
        raise Conflict("Chặng đã xong", code="INVALID_STATE")
    pending_before = [lg for lg in trip.legs if lg.seq < leg.seq and lg.status not in (LegStatus.DONE, LegStatus.SKIPPED)]
    if pending_before:
        raise Conflict(f"Cần hoàn thành chặng {pending_before[0].seq} trước", code="LEG_ORDER")
    at, late, raw_client = _effective_time(client_at)
    if action == "DONE" and leg.leg_type in cfg.get("trip.photo_required_legs") and not photo_ids \
            and has_perm(user, P.ATT_OWN):
        raise Unprocessable("Chặng này bắt buộc chụp ảnh chứng từ (EIR / seal / phiếu giao nhận)",
                            code="PHOTO_REQUIRED", field_errors={"photo_ids": ["Bắt buộc"]})
    if action == "ARRIVE":
        if leg.status == LegStatus.ARRIVED:
            return trip
        leg.status, leg.arrived_at = LegStatus.ARRIVED, at
    else:
        if leg.arrived_at is None:
            leg.arrived_at = at
        leg.status, leg.done_at = LegStatus.DONE, at
    if container_no or seal_no:
        if container_id:
            target = next((c for c in trip.containers if c.id == container_id), None)
            if target is None:
                raise NotFound("Container không thuộc chuyến này")
        else:
            target = trip.containers[0] if len(trip.containers) == 1 else None
        if target is None and container_no:
            raise Unprocessable("Chuyến nhiều cont: chọn container cần cập nhật", code="CONTAINER_REQUIRED",
                                field_errors={"container_id": ["Bắt buộc"]})
        if target is not None:
            if container_no:
                target.container_no = norm_container_no(container_no)
            if seal_no:
                target.seal_no = seal_no.strip().upper()
    data = {"container_no": container_no, "seal_no": seal_no} if (container_no or seal_no) else {}
    loc = leg.location
    if lat is not None and lng is not None and loc is not None and loc.lat is not None and loc.lng is not None:
        from .shift_service import haversine_m

        dist = haversine_m(lat, lng, loc.lat, loc.lng)
        if dist > max(int(cfg.get("trip.leg_radius_m")), loc.radius_m or 0):
            data["off_site_m"] = round(dist)
            notify_service.notify(notify_service.team_staff(trip.driver_id, ("SHIFT_LEAD",)), "trip.off_site",
                                  f"Chuyến {trip.code}: báo '{LegType.LABELS.get(leg.leg_type)}' cách "
                                  f"{loc.name} {dist / 1000:.1f} km", link=f"/admin/trips/{trip.id}")
    ev = _event(trip, action, user.id, leg=leg, at=at, note=note, lat=lat, lng=lng, accuracy_m=accuracy_m,
                mock_location=bool(mock_location), late_sync=late, client_at=raw_client, data=data or None)
    attachment_service.claim(user, photo_ids, "TRIP_EVENT", ev.id)
    if trip.status == TripStatus.ACCEPTED:
        trip.status, trip.started_at = TripStatus.IN_PROGRESS, at
    if all(lg.status in (LegStatus.DONE, LegStatus.SKIPPED) for lg in trip.legs):
        trip.status, trip.completed_at = TripStatus.COMPLETED, at
        notify_service.notify(notify_service.team_staff(trip.driver_id, ("SHIFT_LEAD",)), "trip.completed",
                              f"Chuyến {trip.code} hoàn thành, chờ duyệt", link=f"/admin/trips/{trip.id}")
    trip.version += 1
    refresh_order_status(trip.order)
    db.session.commit()
    return trip


def driver_set_container(user: User, trip_id: int, container_id: int, container_no: str | None = None,
                         seal_no: str | None = None, photo_ids: list[int] | None = None,
                         note: str | None = None) -> Trip:
    """Tài xế cập nhật số cont / seal (quét camera) bất cứ lúc nào trong chuyến; điều độ được báo nếu sửa số cũ."""
    trip, _driver = _driver_trip(user, trip_id, acting=True)
    if trip.status not in (TripStatus.ACCEPTED, TripStatus.IN_PROGRESS, TripStatus.COMPLETED):
        raise Conflict("Chuyến chưa nhận hoặc đã chốt, không sửa số cont được", code="INVALID_STATE")
    c = next((x for x in trip.containers if x.id == container_id), None)
    if c is None:
        raise NotFound("Container không thuộc chuyến này")
    if not container_no and not seal_no:
        raise Unprocessable("Nhập số cont hoặc số seal", field_errors={"container_no": ["Bắt buộc"]})
    before = {"container_no": c.container_no, "seal_no": c.seal_no}
    if container_no:
        no = norm_container_no(container_no)
        dup = db.session.scalar(select(Container).where(Container.order_id == c.order_id, Container.container_no == no,
                                                        Container.id != c.id))
        if dup is not None:
            raise Conflict(f"Số cont {no} đã có trong đơn hàng", code="DUPLICATE")
        c.container_no = no
    if seal_no:
        c.seal_no = seal_no.strip().upper()[:30]
    after = {"container_no": c.container_no, "seal_no": c.seal_no}
    ev = _event(trip, "CONTAINER", user.id, note=note, data={"container_id": c.id, "before": before, "after": after})
    attachment_service.claim(user, photo_ids, "TRIP_EVENT", ev.id)
    audit("trip.container", "container", c.id, before=before, after=after)
    if before["container_no"] and before["container_no"] != c.container_no:
        notify_service.notify(notify_service.team_staff(trip.driver_id, ("DISPATCHER", "SHIFT_LEAD")), "trip.container",
                              f"Chuyến {trip.code}: tài xế sửa số cont {before['container_no']} → {c.container_no}",
                              link=f"/admin/trips/{trip.id}")
    trip.version += 1
    db.session.commit()
    return trip


def incident(user: User, trip_id: int, kind: str, note: str, lat: float | None = None, lng: float | None = None,
             photo_ids: list[int] | None = None) -> TripEvent:
    if has_perm(user, P.ATT_OWN):
        trip, driver = _driver_trip(user, trip_id, acting=True)
    else:
        require_perm(user, P.DISPATCH)
        trip = _lock_trip(trip_id)
    if not (note or "").strip():
        raise Unprocessable("Mô tả sự cố", field_errors={"note": ["Bắt buộc"]})
    ev = _event(trip, "INCIDENT", user.id, note=note, lat=lat, lng=lng, data={"kind": kind})
    attachment_service.claim(user, photo_ids, "TRIP_EVENT", ev.id)
    notify_service.notify(notify_service.team_staff(trip.driver_id, ("SHIFT_LEAD", "DISPATCHER")), "trip.incident",
                          f"Sự cố chuyến {trip.code}: {kind}", note, link=f"/admin/trips/{trip.id}")
    db.session.commit()
    return ev


def skip_leg(user: User, trip_id: int, leg_id: int, reason: str) -> Trip:
    require_perm(user, P.DISPATCH)
    trip = _lock_trip(trip_id)
    if not _scope_ok(user, trip):
        raise NotFound("Không tìm thấy chuyến")
    if not (reason or "").strip():
        raise Unprocessable("Nhập lý do bỏ chặng", field_errors={"reason": ["Bắt buộc"]})
    leg = next((lg for lg in trip.legs if lg.id == leg_id), None)
    if not leg or leg.status in (LegStatus.DONE, LegStatus.SKIPPED):
        raise Conflict("Chặng không bỏ qua được")
    if trip.status not in TripStatus.OPEN or trip.status == TripStatus.COMPLETED:
        raise Conflict("Chuyến không còn chạy", code="INVALID_STATE")
    leg.status = LegStatus.SKIPPED
    leg.note = reason
    _event(trip, "SKIP", user.id, leg=leg, note=reason)
    if trip.driver_id:
        notify_service.notify([notify_service.driver_user(trip.driver_id)], "trip.leg_skipped",
                              f"Chuyến {trip.code}: bỏ chặng {leg.seq} ({LegType.LABELS.get(leg.leg_type)})", reason,
                              link=f"/trips/{trip.id}")
    if trip.status in (TripStatus.ACCEPTED, TripStatus.IN_PROGRESS) and all(
            lg.status in (LegStatus.DONE, LegStatus.SKIPPED) for lg in trip.legs):
        trip.status, trip.completed_at = TripStatus.COMPLETED, utcnow()
    refresh_order_status(trip.order)
    trip.version += 1
    db.session.commit()
    return trip


def reassign_remaining(user: User, trip_id: int, driver_id: int, vehicle_id: int | None, reason: str) -> Trip:
    """Đổi tài xế / xe giữa chuyến: các chặng chưa xong chuyển cho tài xế mới."""
    require_perm(user, P.DISPATCH)
    trip = _lock_trip(trip_id)
    if trip.status != TripStatus.IN_PROGRESS:
        raise Conflict("Chỉ đổi tài xế khi chuyến đang chạy; chưa chạy thì giao lại", code="INVALID_STATE")
    if not (reason or "").strip():
        raise Unprocessable("Nhập lý do đổi tài xế", field_errors={"reason": ["Bắt buộc"]})
    driver = _get(Driver, driver_id, "tài xế")
    if not data_scope(user).allows_driver(driver):
        raise NotFound("Không tìm thấy tài xế")
    if driver.id == trip.driver_id:
        raise Unprocessable("Chọn tài xế khác tài xế hiện tại")
    shift = open_shift(driver.id)
    if vehicle_id is None:
        vehicle_id = default_equipment(driver.id)[0]
    vehicle = _get(Vehicle, vehicle_id, "xe") if vehicle_id else None
    problems = availability_problems(driver, vehicle, None) + equipment_conflicts(driver.id, vehicle, None, trip.id)
    problems += leave_problems(driver)
    if need_shift() and not shift:
        problems.append(f"Tài xế {driver.driver_code} chưa vào ca")
    if problems:
        raise Conflict("Không đổi được tài xế: " + "; ".join(problems), code="NOT_AVAILABLE",
                       extra={"problems": problems})
    old = trip.driver_id
    for lg in trip.legs:
        if lg.status in (LegStatus.PENDING, LegStatus.ARRIVED):
            lg.driver_id = driver.id
    trip.driver_id = driver.id
    if vehicle:
        trip.vehicle_id = vehicle.id
    trip.version += 1
    _event(trip, "REASSIGN", user.id, note=reason, data={"from": old, "to": driver.id})
    notify_service.notify([driver.user_id, notify_service.driver_user(old)], "trip.reassigned",
                          f"Chuyến {trip.code} đổi tài xế", reason)
    db.session.commit()
    return trip


def cancel_trip(user: User, trip_id: int, reason: str) -> Trip:
    require_perm(user, P.DISPATCH)
    trip = _lock_trip(trip_id)
    if not _scope_ok(user, trip):
        raise NotFound("Không tìm thấy chuyến")
    if trip.status in (TripStatus.COMPLETED, TripStatus.APPROVED, TripStatus.LOCKED, TripStatus.CANCELLED):
        raise Conflict("Không hủy được chuyến đã hoàn thành", code="INVALID_STATE")
    if not (reason or "").strip():
        raise Unprocessable("Nhập lý do hủy", field_errors={"reason": ["Bắt buộc"]})
    if trip.driver_id:
        notify_service.notify([notify_service.driver_user(trip.driver_id)], "trip.cancelled",
                              f"Chuyến {trip.code} đã hủy", reason)
    trip.status = TripStatus.CANCELLED
    trip.version += 1
    _event(trip, "CANCEL", user.id, note=reason)
    refresh_order_status(trip.order)
    db.session.commit()
    return trip


# ------------------------------------------------------------------ approval & pay

def preview_pay(trip: Trip) -> pay_engine.Result:
    return pay_engine.compute(trip)


def _write_pay(trip: Trip, user: User, res: pay_engine.Result):
    for pl in list(trip.pay_lines):
        if pl.kind != "MANUAL":
            trip.pay_lines.remove(pl)
    db.session.flush()
    for ln in res.lines:
        trip.pay_lines.append(TripPayLine(driver_id=ln.driver_id, kind=ln.kind, description=ln.description,
                                          quantity=ln.quantity, unit_price=ln.unit_price, amount=ln.amount,
                                          rate_id=ln.rate_id, surcharge_rule_id=ln.surcharge_rule_id,
                                          leg_id=ln.leg_id, created_by=user.id))
    trip.revenue_amount = res.revenue


def approve_trip(user: User, trip_id: int, version: int | None = None) -> Trip:
    require_perm(user, P.TRIP_APPROVE)
    trip = db.session.get(Trip, trip_id)
    if not trip or not _scope_ok(user, trip):
        raise NotFound("Không tìm thấy chuyến")
    if trip.driver_id and db.session.get(Driver, trip.driver_id).user_id == user.id:
        raise Forbidden("Không được tự duyệt chuyến của mình")
    period = period_service.get_or_create_period_for(pay_engine.pay_day(trip))
    period = period_service.lock_period(period.id, write=True)
    if period.status == PeriodStatus.CLOSED:
        raise Conflict(f"Kỳ {period.code} đã chốt", code="PERIOD_CLOSED")
    trip = _lock_trip(trip_id)
    _check_version(trip, version)
    if trip.status != TripStatus.COMPLETED:
        raise Conflict("Chỉ duyệt chuyến đã hoàn thành", code="INVALID_STATE")
    res = pay_engine.compute(trip)
    if res.missing and cfg.get("pay.require_rate") and trip.pay_override is None and not trip.partner_id:
        raise Unprocessable("Chưa có đơn giá cho: " + ", ".join(res.missing) +
                            ". Thêm bảng giá hoặc đặt tiền chuyến bằng tay.", code="PRICE_NOT_FOUND",
                            extra={"missing": res.missing})
    _write_pay(trip, user, res)
    trip.status = TripStatus.APPROVED
    trip.approved_at, trip.approved_by = utcnow(), user.id
    trip.period_id = period.id
    trip.version += 1
    period_service.mark_dirty(period, f"approve trip {trip.code}")
    _event(trip, "APPROVE", user.id, data={"total": str(res.total), "missing": res.missing})
    audit("trip.approve", "trip", trip.id, after={"total": res.total, "lines": len(res.lines)})
    db.session.commit()
    return trip


def revoke_trip(user: User, trip_id: int, reason: str) -> Trip:
    require_perm(user, P.TRIP_APPROVE)
    trip = db.session.get(Trip, trip_id)
    if not trip or not _scope_ok(user, trip):
        raise NotFound("Không tìm thấy chuyến")
    if not (reason or "").strip():
        raise Unprocessable("Nhập lý do", field_errors={"reason": ["Bắt buộc"]})
    period = period_service.lock_period(trip.period_id, write=True) if trip.period_id else None
    if period and period.status == PeriodStatus.CLOSED:
        raise Conflict("Kỳ đã chốt", code="PERIOD_CLOSED")
    trip = _lock_trip(trip_id)
    if trip.status != TripStatus.APPROVED:
        raise Conflict("Chỉ thu hồi chuyến đã duyệt", code="INVALID_STATE")
    trip.status = TripStatus.COMPLETED
    trip.version += 1
    if period:
        period_service.mark_dirty(period, f"revoke trip {trip.code}")
    _event(trip, "REVOKE", user.id, note=reason)
    db.session.commit()
    return trip


def set_override(user: User, trip_id: int, amount: Decimal | None, reason: str | None,
                 distance_km: float | None = None) -> Trip:
    require_perm(user, P.TRIP_APPROVE)
    trip = _lock_trip(trip_id)
    if trip.status in (TripStatus.APPROVED, TripStatus.LOCKED, TripStatus.CANCELLED):
        raise Conflict("Thu hồi duyệt trước khi sửa tiền chuyến", code="INVALID_STATE")
    if amount is not None and not (reason or "").strip():
        raise Unprocessable("Đặt tiền tay phải có lý do", field_errors={"reason": ["Bắt buộc"]})
    trip.pay_override = amount
    trip.pay_override_reason = reason if amount is not None else None
    if distance_km is not None:
        trip.distance_km = distance_km
    trip.version += 1
    _event(trip, "OVERRIDE", user.id, note=reason, data={"amount": str(amount), "km": distance_km})
    audit("trip.override", "trip", trip.id, after={"amount": amount, "reason": reason, "km": distance_km})
    db.session.commit()
    return trip


def add_manual_line(user: User, trip_id: int, driver_id: int | None, amount: Decimal, description: str) -> Trip:
    require_perm(user, P.TRIP_APPROVE)
    trip = _lock_trip(trip_id)
    if trip.status not in (TripStatus.COMPLETED, TripStatus.APPROVED):
        raise Conflict("Chỉ thêm khoản cho chuyến hoàn thành / đã duyệt", code="INVALID_STATE")
    if not (description or "").strip():
        raise Unprocessable("Nhập nội dung", field_errors={"description": ["Bắt buộc"]})
    driver_id = driver_id or trip.driver_id
    trip.pay_lines.append(TripPayLine(driver_id=driver_id, kind="MANUAL", description=description, amount=amount,
                                      created_by=user.id))
    if trip.status == TripStatus.APPROVED and trip.period_id:
        period_service.mark_dirty(period_service.lock_period(trip.period_id, write=True), "manual pay line")
    trip.version += 1
    _event(trip, "PAY_MANUAL", user.id, note=description, data={"amount": str(amount)})
    db.session.commit()
    return trip


# ------------------------------------------------------------------ queries

def get_trip(user: User, trip_id: int) -> Trip:
    trip = db.session.get(Trip, trip_id)
    if not trip:
        raise NotFound("Không tìm thấy chuyến")
    if has_perm(user, P.ATT_OWN):
        driver = current_driver(user)
        if trip.driver_id != driver.id and not any(lg.driver_id == driver.id for lg in trip.legs):
            raise NotFound("Không tìm thấy chuyến")
        return trip
    if not (has_perm(user, P.DISPATCH) or has_perm(user, P.TRIP_APPROVE) or has_perm(user, P.ATT_VIEW)):
        raise Forbidden("Không có quyền")
    if not _scope_ok(user, trip):
        raise NotFound("Không tìm thấy chuyến")
    return trip


def board_stmt(user: User, status: str | None = None, driver_id: int | None = None, order_id: int | None = None,
               date_from: date | None = None, date_to: date | None = None, q: str | None = None,
               period_id: int | None = None):
    if not (has_perm(user, P.DISPATCH) or has_perm(user, P.TRIP_APPROVE) or has_perm(user, P.ATT_VIEW)):
        raise Forbidden("Không có quyền")
    stmt = select(Trip).order_by(Trip.id.desc())
    scope = data_scope(user)
    if not scope.all:
        sub = scope.apply(select(Driver.id), Driver.id)
        stmt = stmt.where((Trip.driver_id.is_(None)) | (Trip.driver_id.in_(sub)))
    if status:
        stmt = stmt.where(Trip.status.in_(status.split(",")))
    if driver_id:
        stmt = stmt.where(Trip.driver_id == driver_id)
    if order_id:
        stmt = stmt.where(Trip.order_id == order_id)
    if period_id:
        stmt = stmt.where(Trip.period_id == period_id)
    if date_from:
        stmt = stmt.where(Trip.created_at >= datetime.combine(date_from, datetime.min.time()))
    if date_to:
        stmt = stmt.where(Trip.created_at < datetime.combine(date_to + timedelta(days=1), datetime.min.time()))
    if q:
        like = f"%{q.upper()}%"
        stmt = stmt.where(Trip.code.ilike(like) | Trip.order_id.in_(select(Order.id).where(Order.ref_no.ilike(like)))
                          | Trip.id.in_(select(TripContainer.trip_id).join(Container).where(
                              Container.container_no.ilike(like))))
    return stmt


def my_trips_stmt(user: User, active_only: bool = False):
    driver = current_driver(user)
    stmt = select(Trip).where((Trip.driver_id == driver.id) | Trip.id.in_(
        select(TripLeg.trip_id).where(TripLeg.driver_id == driver.id))).order_by(Trip.id.desc())
    if active_only:  # chuyến đã chuyển cho người khác không còn là lệnh đang chạy của mình
        stmt = stmt.where(Trip.status.in_(TripStatus.ACTIVE), Trip.driver_id == driver.id)
    return stmt


def post_message(user: User, trip_id: int, text: str) -> TripEvent:
    """Trao đổi trong chuyến giữa điều độ và tài xế: lưu vào nhật ký chuyến, báo cho bên kia."""
    text = (text or "").strip()
    if not text:
        raise Unprocessable("Nhập nội dung tin nhắn", field_errors={"text": ["Bắt buộc"]})
    trip = get_trip(user, trip_id)
    is_driver = has_perm(user, P.ATT_OWN)
    if not is_driver and not (has_perm(user, P.DISPATCH) or has_perm(user, P.TRIP_APPROVE)):
        raise Forbidden("Không có quyền nhắn tin trong chuyến")
    ev = _event(trip, "MESSAGE", user.id, note=text[:500])
    who = user.full_name or user.username
    if is_driver:
        to = notify_service.team_staff(trip.driver_id, (Role.DISPATCHER, Role.SHIFT_LEAD, Role.MANAGER))
        link = f"/admin/trips/{trip.id}#activity"
    else:
        to = [notify_service.driver_user(trip.driver_id)] if trip.driver_id else []
        link = f"/trips/{trip.id}"
    notify_service.notify([u for u in to if u and u != user.id], "trip.message", f"{who} · chuyến {trip.code}",
                          text[:200], link=link)
    db.session.commit()
    return ev


def events(trip: Trip) -> list[TripEvent]:
    return db.session.scalars(select(TripEvent).where(TripEvent.trip_id == trip.id).order_by(TripEvent.id)).all()
