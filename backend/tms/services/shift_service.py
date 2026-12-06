"""M15/M16/M17-03: ca tài xế (vào ca/out, GPS, vùng cho phép), vị trí, ca trực điều độ, nghỉ phép."""

import math
from datetime import date, datetime, timedelta

from sqlalchemy import and_, func, or_, select

from ..common.audit import audit
from ..common.errors import Conflict, Forbidden, NotFound, Unprocessable
from ..common.rbac import P, current_driver, data_scope, has_perm, require_perm
from ..common.timeutil import BUSINESS_TZ, business_date, utcnow
from ..extensions import db
from ..models import (
    Driver,
    DriverShift,
    DutyShift,
    LeaveRequest,
    Location,
    LocationPing,
    ShiftStatus,
    Trailer,
    Trip,
    TripStatus,
    User,
    Vehicle,
)
from . import attachment_service, dispatch_service, notify_service
from . import settings_service as cfg


def haversine_m(lat1, lng1, lat2, lng2) -> float:
    r = 6371000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def nearest_checkin_location(lat: float | None, lng: float | None) -> tuple[Location | None, bool]:
    if lat is None or lng is None:
        return None, False
    best, best_d = None, None
    for loc in db.session.scalars(select(Location).where(Location.allow_checkin.is_(True), Location.active.is_(True),
                                                         Location.lat.isnot(None), Location.lng.isnot(None))):
        d = haversine_m(lat, lng, loc.lat, loc.lng)
        if best_d is None or d < best_d:
            best, best_d = loc, d
    if best is None:
        return None, False
    return best, best_d <= (best.radius_m or 300)


def current(user: User) -> DriverShift | None:
    driver = current_driver(user)
    return dispatch_service.open_shift(driver.id)


def check_in(user: User, vehicle_id: int, trailer_id: int | None = None, lat: float | None = None,
             lng: float | None = None, accuracy_m: float | None = None, mock_location: bool = False,
             odo: int | None = None, checklist: dict | None = None, photo_ids: list[int] | None = None,
             consent: bool = False, note: str | None = None) -> DriverShift:
    if not has_perm(user, P.ATT_OWN):
        raise Forbidden("Chỉ tài xế mới vào ca")
    driver = db.session.execute(select(Driver).where(Driver.user_id == user.id).with_for_update()).scalar_one_or_none()
    if not driver:
        raise Forbidden("Tài khoản chưa liên kết hồ sơ tài xế")
    if driver.status != "ACTIVE":
        raise Forbidden("Hồ sơ tài xế đang ngừng hoạt động")
    if dispatch_service.open_shift(driver.id):
        raise Conflict("Bạn đang trong ca, hãy kết thúc ca trước", code="SHIFT_OPEN")
    if lat is not None and driver.location_consent_at is None:
        if not consent:
            raise Unprocessable("Cần đồng ý cho phép thu vị trí trong ca làm việc", code="CONSENT_REQUIRED")
        driver.location_consent_at = utcnow()
    vehicle = db.session.get(Vehicle, vehicle_id)
    if not vehicle:
        raise Unprocessable("Chọn xe", field_errors={"vehicle_id": ["Bắt buộc"]})
    trailer = db.session.get(Trailer, trailer_id) if trailer_id else None
    problems = dispatch_service.availability_problems(driver, vehicle, trailer)
    problems += _equipment_in_use(driver.id, vehicle, trailer)
    if problems:
        raise Conflict("Không vào ca được: " + "; ".join(problems), code="NOT_AVAILABLE",
                       extra={"problems": problems})
    if odo is not None and odo < 0:
        raise Unprocessable("Số km không hợp lệ", field_errors={"odo": ["Không hợp lệ"]})
    loc, in_zone = nearest_checkin_location(lat, lng)
    reasons = []
    if cfg.get("shift.require_zone") and not in_zone:
        reasons.append("Vào ca ngoài điểm cho phép" if lat is not None else "Không có vị trí GPS")
    if accuracy_m is not None and accuracy_m > int(cfg.get("shift.max_accuracy_m")):
        reasons.append(f"GPS sai số lớn ({accuracy_m:.0f} m)")
    if mock_location:
        reasons.append("Phát hiện vị trí giả lập")
    if odo is not None:
        last_odo = db.session.scalar(select(DriverShift.odo_end).where(
            DriverShift.vehicle_id == vehicle.id, DriverShift.odo_end.isnot(None))
            .order_by(DriverShift.checkout_at.desc()).limit(1)) or vehicle.odometer_km
        if last_odo and odo < last_odo:
            reasons.append(f"Km đầu ca {odo:,} nhỏ hơn km xe đã ghi {last_odo:,}")
        elif last_odo and odo - last_odo > int(cfg.get("shift.odo_jump_km")):
            reasons.append(f"Km đầu ca tăng {odo - last_odo:,} km so với lần ghi trước")
    if db.session.scalar(select(LeaveRequest.id).where(
            LeaveRequest.driver_id == driver.id, LeaveRequest.status == "APPROVED",
            LeaveRequest.date_from <= business_date(), LeaveRequest.date_to >= business_date())):
        reasons.append("Đang có đơn nghỉ đã duyệt hôm nay")
    shift = DriverShift(driver_id=driver.id, business_date=business_date(), status=ShiftStatus.OPEN,
                        vehicle_id=vehicle.id, trailer_id=trailer.id if trailer else None, checkin_at=utcnow(),
                        checkin_lat=lat, checkin_lng=lng, checkin_location_id=loc.id if loc and in_zone else None,
                        checkin_in_zone=in_zone, odo_start=odo, mock_location=bool(mock_location),
                        checklist=checklist, review_reason="; ".join(reasons) or None, note=note)
    db.session.add(shift)
    db.session.flush()
    if odo and (vehicle.odometer_km or 0) < odo and not reasons:
        vehicle.odometer_km = odo
    attachment_service.claim(user, photo_ids, "SHIFT", shift.id)
    if lat is not None:
        db.session.add(LocationPing(driver_id=driver.id, shift_id=shift.id, lat=lat, lng=lng, accuracy_m=accuracy_m))
    if reasons:
        notify_service.notify(notify_service.team_staff(driver.id, ("SHIFT_LEAD",)), "shift.review",
                              f"{driver.full_name} vào ca cần xem lại", "; ".join(reasons),
                              link=f"/admin/shifts/{shift.id}")
    audit("shift.checkin", "driver_shift", shift.id, after={"vehicle": vehicle.license_plate, "in_zone": in_zone})
    db.session.commit()
    return shift


def _equipment_in_use(driver_id: int, vehicle: Vehicle | None, trailer: Trailer | None) -> list[str]:
    """Xe / romooc đang nằm trong ca mở của tài xế khác thì không cho dùng trùng."""
    out = []
    if vehicle:
        other = db.session.scalar(select(DriverShift).where(DriverShift.vehicle_id == vehicle.id,
                                                            DriverShift.status == ShiftStatus.OPEN,
                                                            DriverShift.driver_id != driver_id))
        if other:
            out.append(f"Xe {vehicle.license_plate} đang trong ca của {other.driver.full_name}")
    if trailer:
        other = db.session.scalar(select(DriverShift).where(DriverShift.trailer_id == trailer.id,
                                                            DriverShift.status == ShiftStatus.OPEN,
                                                            DriverShift.driver_id != driver_id))
        if other:
            out.append(f"Romooc {trailer.plate} đang trong ca của {other.driver.full_name}")
    return out


def _release_unstarted_trips(driver: Driver, actor: User, why: str) -> list[str]:
    """Lệnh đã giao / đã nhận nhưng chưa chạy được trả về điều độ khi tài xế kết thúc ca."""
    released = []
    for t in db.session.scalars(select(Trip).where(Trip.driver_id == driver.id,
                                                   Trip.status.in_([TripStatus.ASSIGNED, TripStatus.ACCEPTED]))
                                .with_for_update()):
        t.driver_id = t.vehicle_id = t.trailer_id = None
        for lg in t.legs:
            lg.driver_id = None
        t.status = TripStatus.PLANNED
        t.version += 1
        dispatch_service._event(t, "UNASSIGN", actor.id, note=why)
        released.append(t.code)
    if released:
        notify_service.notify(notify_service.team_staff(driver.id, ("DISPATCHER", "SHIFT_LEAD")), "trip.released",
                              f"{driver.full_name} kết thúc ca, trả lại {len(released)} lệnh chưa chạy",
                              ", ".join(released), link="/admin/trips?status=PLANNED")
    return released


def check_out(user: User, lat: float | None = None, lng: float | None = None, odo: int | None = None,
              note: str | None = None, mock_location: bool = False) -> DriverShift:
    driver = current_driver(user)
    shift = db.session.execute(select(DriverShift).where(DriverShift.driver_id == driver.id,
                                                         DriverShift.status == ShiftStatus.OPEN).with_for_update()
                               ).scalar_one_or_none()
    if not shift:
        raise Conflict("Bạn chưa vào ca", code="NO_OPEN_SHIFT")
    running = db.session.scalars(select(Trip.code).where(Trip.driver_id == driver.id,
                                                         Trip.status == TripStatus.IN_PROGRESS)).all()
    if running:
        raise Conflict(f"Còn chuyến đang chạy ({', '.join(running)}). Hoàn thành hoặc báo trưởng ca bàn giao.",
                       code="TRIP_RUNNING")
    if odo is None and shift.vehicle_id:
        raise Unprocessable("Nhập số Km đồng hồ cuối ca trước khi kết thúc ca", code="ODO_REQUIRED",
                            field_errors={"odo": ["Bắt buộc"]})
    if odo is not None and shift.odo_start is not None and odo < shift.odo_start:
        raise Unprocessable(f"Km cuối ca ({odo:,}) nhỏ hơn Km đầu ca ({shift.odo_start:,})".replace(",", "."),
                            field_errors={"odo": ["Không hợp lệ"]})
    _, in_zone = nearest_checkin_location(lat, lng)
    released = _release_unstarted_trips(driver, user, "Tài xế kết thúc ca")
    shift.checkout_at = utcnow()
    shift.checkout_lat, shift.checkout_lng, shift.checkout_in_zone, shift.odo_end = lat, lng, in_zone, odo
    shift.mock_location = shift.mock_location or bool(mock_location)
    if note:
        shift.note = ((shift.note or "") + " | " + note).strip(" |")
    reasons = [shift.review_reason] if shift.review_reason else []
    if shift.hours and shift.hours > int(cfg.get("shift.max_hours")):
        reasons.append(f"Ca dài {shift.hours} giờ")
    if mock_location:
        reasons.append("Phát hiện vị trí giả lập khi kết thúc ca")
    if cfg.get("shift.checkout_require_zone") and not in_zone:
        reasons.append("Kết thúc ca ngoài điểm cho phép" if lat is not None else "Kết thúc ca không có vị trí GPS")
    if released:
        shift.note = ((shift.note or "") + f" | Trả lại lệnh: {', '.join(released)}").strip(" |")
    shift.review_reason = "; ".join(dict.fromkeys(reasons)) or None
    shift.status = ShiftStatus.NEEDS_REVIEW if shift.review_reason else ShiftStatus.CLOSED
    if odo and shift.vehicle and (shift.vehicle.odometer_km or 0) < odo:
        shift.vehicle.odometer_km = odo
    audit("shift.checkout", "driver_shift", shift.id, after={"status": shift.status, "hours": shift.hours})
    db.session.commit()
    return shift


def ping(user: User, points: list[dict]) -> int:
    driver = current_driver(user)
    shift = dispatch_service.open_shift(driver.id)
    active = db.session.scalar(select(Trip.id).where(Trip.driver_id == driver.id,
                                                     Trip.status == TripStatus.IN_PROGRESS))
    if shift:
        since = shift.checkin_at
    elif dispatch_service.trip_mode():
        # giao theo chuyến: chỉ thu vị trí khi tài xế đang có lệnh đã nhận / đang chạy
        trip = db.session.scalar(select(Trip).where(Trip.driver_id == driver.id, Trip.status.in_(
            [TripStatus.ACCEPTED, TripStatus.IN_PROGRESS])).order_by(Trip.accepted_at))
        if not trip:
            return 0
        active = active or trip.id
        since = trip.accepted_at or trip.created_at
    else:
        return 0  # ngoài ca: không thu vị trí
    n = 0
    now = utcnow()
    for p in points[:200]:
        try:
            at = datetime.fromisoformat(p["at"]) if p.get("at") else now
            if at.tzinfo is None:  # giờ máy không kèm múi giờ: coi là giờ Việt Nam
                at = at.replace(tzinfo=BUSINESS_TZ)
            if at > now + timedelta(minutes=2) or at < since - timedelta(minutes=5):
                continue
            db.session.add(LocationPing(driver_id=driver.id, shift_id=shift.id if shift else None, trip_id=active, at=at,
                                        lat=float(p["lat"]), lng=float(p["lng"]), accuracy_m=p.get("accuracy_m"),
                                        speed_kmh=p.get("speed_kmh")))
            n += 1
        except (KeyError, TypeError, ValueError):
            continue
    db.session.commit()
    return n


def review(user: User, shift_id: int, approve: bool, note: str | None = None) -> DriverShift:
    require_perm(user, P.SHIFT_REVIEW)
    shift = db.session.get(DriverShift, shift_id)
    if not shift or not data_scope(user).allows_driver(shift.driver):
        raise NotFound("Không tìm thấy ca")
    if shift.status == ShiftStatus.OPEN:
        # Ca đang chạy có vào ca bất thường: trưởng ca xác nhận ngay, không phải chờ tài xế kết thúc ca
        if not shift.review_reason:
            raise Conflict("Ca đang mở và không có gì cần xác nhận", code="INVALID_STATE")
        if not approve:
            raise Conflict("Ca đang mở: dùng \"Đóng ca\" để kết thúc hộ rồi mới loại ca", code="INVALID_STATE")
        shift.note = ((shift.note or "") + f" | Đã xác nhận vào ca ({shift.review_reason})"
                      + (f": {note}" if note else "")).strip(" |")
        shift.review_reason = None
        shift.reviewed_by, shift.reviewed_at = user.id, utcnow()
        audit("shift.confirm_checkin", "driver_shift", shift.id, after={"note": note})
        db.session.commit()
        return shift
    if shift.status not in (ShiftStatus.NEEDS_REVIEW, ShiftStatus.CLOSED):
        raise Conflict("Ca đã được xử lý", code="INVALID_STATE")
    if not approve and not (note or "").strip():
        raise Unprocessable("Không công nhận ca phải có lý do", field_errors={"note": ["Bắt buộc"]})
    shift.status = ShiftStatus.APPROVED if approve else ShiftStatus.REJECTED
    shift.reviewed_by, shift.reviewed_at = user.id, utcnow()
    if note:
        shift.note = ((shift.note or "") + " | Duyệt: " + note).strip(" |")
    audit("shift.review", "driver_shift", shift.id, after={"status": shift.status, "note": note})
    db.session.commit()
    return shift


def last_activity(shift: DriverShift) -> datetime | None:
    """Thời điểm hoạt động cuối trong ca (vị trí / mốc chuyến) – gợi ý giờ kết thúc khi đóng ca hộ."""
    from ..models import TripEvent

    ping = db.session.scalar(select(func.max(LocationPing.at)).where(LocationPing.shift_id == shift.id))
    ev = db.session.scalar(select(func.max(TripEvent.at)).where(TripEvent.actor_id == shift.driver.user_id,
                                                                TripEvent.at >= shift.checkin_at))
    cands = [x for x in (ping, ev) if x]
    return max(cands) if cands else None


def force_close(user: User, shift_id: int, note: str, at: datetime | None = None) -> DriverShift:
    """Trưởng ca đóng ca hộ khi tài xế quên kết thúc ca. Giờ kết thúc = giờ nhập / hoạt động cuối / hiện tại."""
    require_perm(user, P.SHIFT_REVIEW)
    shift = db.session.get(DriverShift, shift_id)
    if not shift or shift.status != ShiftStatus.OPEN or not data_scope(user).allows_driver(shift.driver):
        raise NotFound("Không tìm thấy ca đang mở")
    if not (note or "").strip():
        raise Unprocessable("Nhập lý do đóng ca", field_errors={"note": ["Bắt buộc"]})
    if db.session.scalar(select(Trip.id).where(Trip.driver_id == shift.driver_id,
                                               Trip.status == TripStatus.IN_PROGRESS)):
        raise Conflict("Tài xế còn chuyến đang chạy: đổi tài xế hoặc báo mốc thay trước", code="TRIP_RUNNING")
    end = at or last_activity(shift) or utcnow()
    if end < shift.checkin_at or end > utcnow():
        raise Unprocessable("Giờ kết thúc phải sau giờ vào ca và không ở tương lai")
    _release_unstarted_trips(shift.driver, user, "Trưởng ca đóng ca hộ")
    shift.checkout_at = end
    shift.status = ShiftStatus.NEEDS_REVIEW
    shift.review_reason = ((shift.review_reason or "") + "; Trưởng ca đóng ca hộ: " + note).strip("; ")
    audit("shift.force_close", "driver_shift", shift.id, after={"note": note})
    db.session.commit()
    return shift


def shifts_stmt(user: User, date_from: date | None = None, date_to: date | None = None, status: str | None = None,
                driver_id: int | None = None):
    stmt = select(DriverShift).order_by(DriverShift.checkin_at.desc())
    stmt = data_scope(user).apply(stmt, DriverShift.driver_id)
    if date_from:
        stmt = stmt.where(DriverShift.business_date >= date_from)
    if date_to:
        stmt = stmt.where(DriverShift.business_date <= date_to)
    if status:
        sts = status.split(",")
        cond = DriverShift.status.in_(sts)
        if ShiftStatus.NEEDS_REVIEW in sts:  # "cần duyệt" gồm cả ca đang mở có vào ca bất thường
            cond = or_(cond, and_(DriverShift.status == ShiftStatus.OPEN, DriverShift.review_reason.isnot(None)))
        stmt = stmt.where(cond)
    if driver_id:
        stmt = stmt.where(DriverShift.driver_id == driver_id)
    return stmt


def live_positions(user: User) -> list[dict]:
    """Vị trí mới nhất của tài xế đang trong ca (bản đồ theo dõi)."""
    require_perm(user, P.TRACK_VIEW)
    stmt = data_scope(user).apply(select(DriverShift).where(DriverShift.status == ShiftStatus.OPEN),
                                  DriverShift.driver_id)
    out = []
    for s in db.session.scalars(stmt):
        p = db.session.scalar(select(LocationPing).where(LocationPing.shift_id == s.id)
                              .order_by(LocationPing.at.desc()).limit(1))
        trip = db.session.scalar(select(Trip).where(Trip.driver_id == s.driver_id,
                                                    Trip.status.in_(TripStatus.ACTIVE)).order_by(Trip.id))
        out.append({
            "driver_id": s.driver_id, "driver": s.driver.full_name, "code": s.driver.driver_code,
            "plate": s.vehicle.license_plate if s.vehicle else None,
            "lat": p.lat if p else s.checkin_lat, "lng": p.lng if p else s.checkin_lng,
            "at": (p.at if p else s.checkin_at).isoformat(),
            "trip": {"id": trip.id, "code": trip.code, "status": trip.status} if trip else None,
        })
    # giao theo chuyến: tài xế không vào ca nhưng đang chạy lệnh
    seen = {x["driver_id"] for x in out}
    stmt = data_scope(user).apply(select(Trip).where(Trip.status.in_([TripStatus.ACCEPTED, TripStatus.IN_PROGRESS]),
                                                     Trip.driver_id.isnot(None)), Trip.driver_id)
    for trip in db.session.scalars(stmt.order_by(Trip.id)):
        if trip.driver_id in seen:
            continue
        seen.add(trip.driver_id)
        p = db.session.scalar(select(LocationPing).where(LocationPing.driver_id == trip.driver_id)
                              .order_by(LocationPing.at.desc()).limit(1))
        if not p or p.at < (trip.accepted_at or trip.created_at) - timedelta(hours=1):
            continue
        out.append({"driver_id": trip.driver_id, "driver": trip.driver.full_name, "code": trip.driver.driver_code,
                    "plate": trip.vehicle.license_plate if trip.vehicle else None, "lat": p.lat, "lng": p.lng,
                    "at": p.at.isoformat(), "trip": {"id": trip.id, "code": trip.code, "status": trip.status}})
    return out


def track(user: User, trip_id: int | None = None, shift_id: int | None = None) -> list[dict]:
    require_perm(user, P.TRACK_VIEW)
    stmt = select(LocationPing).order_by(LocationPing.at)
    if trip_id:
        trip = dispatch_service.get_trip(user, trip_id)
        stmt = stmt.where(LocationPing.trip_id == trip.id)
    elif shift_id:
        s = db.session.get(DriverShift, shift_id)
        if not s or not data_scope(user).allows_driver(s.driver):
            raise NotFound("Không tìm thấy ca")
        stmt = stmt.where(LocationPing.shift_id == s.id)
    else:
        raise Unprocessable("Cần trip_id hoặc shift_id")
    return [{"lat": p.lat, "lng": p.lng, "at": p.at.isoformat()} for p in db.session.scalars(stmt.limit(5000))]


# ------------------------------------------------------------------ ca trực điều độ

def open_duty(user: User, work_date: date, name: str, starts_at: datetime, ends_at: datetime, lead_user_id: int,
              team_id: int | None = None) -> DutyShift:
    require_perm(user, P.DUTY)
    if ends_at <= starts_at:
        raise Unprocessable("Giờ kết thúc phải sau giờ bắt đầu")
    lead = db.session.get(User, lead_user_id)
    if not lead or lead.role not in ("SHIFT_LEAD", "MANAGER"):
        raise Unprocessable("Trưởng ca phải là tài khoản Trưởng ca / Quản lý")
    clash = db.session.scalar(select(DutyShift).where(
        DutyShift.team_id.is_(team_id) if team_id is None else DutyShift.team_id == team_id,
        DutyShift.starts_at < ends_at, DutyShift.ends_at > starts_at))
    if clash:
        raise Conflict("Trùng thời gian với ca trực khác của đội", code="DUTY_OVERLAP")
    d = DutyShift(work_date=work_date, name=name, starts_at=starts_at, ends_at=ends_at, lead_user_id=lead_user_id,
                  team_id=team_id)
    db.session.add(d)
    db.session.flush()
    audit("duty.open", "duty_shift", d.id, after={"name": name, "lead": lead.username})
    db.session.commit()
    return d


def handover(user: User, duty_id: int, note: str, to_user_id: int | None = None) -> DutyShift:
    require_perm(user, P.DUTY)
    d = db.session.get(DutyShift, duty_id)
    if not d or d.status != "OPEN":
        raise NotFound("Không tìm thấy ca trực đang mở")
    if not (note or "").strip():
        raise Unprocessable("Nhập biên bản giao ca", field_errors={"note": ["Bắt buộc"]})
    pending = db.session.scalars(select(Trip.code).where(Trip.status.in_(TripStatus.ACTIVE))).all()
    d.handover_note = note + (f"\nChuyến đang mở khi giao ca: {', '.join(pending)}" if pending else "")
    d.handover_to = to_user_id
    d.status = "CLOSED"
    if to_user_id:
        notify_service.notify([to_user_id], "duty.handover", f"Nhận giao ca: {d.name} {d.work_date:%d/%m}", note)
    audit("duty.handover", "duty_shift", d.id, after={"to": to_user_id})
    db.session.commit()
    return d


# ------------------------------------------------------------------ nghỉ phép

def request_leave(user: User, date_from: date, date_to: date, leave_type: str, reason: str | None,
                  driver_id: int | None = None) -> LeaveRequest:
    if has_perm(user, P.ATT_OWN):
        driver = current_driver(user)
    else:
        require_perm(user, P.LEAVE_APPROVE)
        driver = db.session.get(Driver, driver_id)
        if not driver:
            raise NotFound("Không tìm thấy tài xế")
    if leave_type not in ("PAID", "UNPAID", "SICK"):
        raise Unprocessable("Loại nghỉ không hợp lệ")
    if date_to < date_from or (date_to - date_from).days > 60:
        raise Unprocessable("Khoảng ngày không hợp lệ")
    lr = LeaveRequest(driver_id=driver.id, date_from=date_from, date_to=date_to, leave_type=leave_type,
                      reason=reason)
    db.session.add(lr)
    db.session.flush()
    notify_service.notify(notify_service.team_staff(driver.id, ("SHIFT_LEAD", "MANAGER")), "leave.request",
                          f"{driver.full_name} xin nghỉ {date_from:%d/%m}–{date_to:%d/%m}", reason)
    db.session.commit()
    return lr


def decide_leave(user: User, leave_id: int, approve: bool) -> LeaveRequest:
    require_perm(user, P.LEAVE_APPROVE)
    lr = db.session.get(LeaveRequest, leave_id)
    if not lr or not data_scope(user).allows_driver(lr.driver):
        raise NotFound("Không tìm thấy đơn nghỉ")
    if lr.status != "PENDING":
        raise Conflict("Đơn đã xử lý")
    lr.status = "APPROVED" if approve else "REJECTED"
    lr.decided_by, lr.decided_at = user.id, utcnow()
    notify_service.notify([lr.driver.user_id], "leave.decided",
                          f"Đơn nghỉ {lr.date_from:%d/%m} {'được duyệt' if approve else 'bị từ chối'}")
    audit("leave.decide", "leave_request", lr.id, after={"status": lr.status})
    db.session.commit()
    return lr
