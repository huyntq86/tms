"""M15/M16/M17-03: ca tài xế (check-in/out, GPS, vùng cho phép), vị trí, ca trực điều độ, nghỉ phép."""

import math
from datetime import date, datetime, timedelta

from sqlalchemy import select

from ..common.audit import audit
from ..common.errors import Conflict, Forbidden, NotFound, Unprocessable
from ..common.rbac import P, current_driver, data_scope, has_perm, require_perm
from ..common.timeutil import business_date, utcnow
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
        raise Forbidden("Chỉ tài xế check-in ca")
    driver = db.session.execute(select(Driver).where(Driver.user_id == user.id).with_for_update()).scalar_one_or_none()
    if not driver:
        raise Forbidden("Tài khoản chưa liên kết hồ sơ tài xế")
    if driver.status != "ACTIVE":
        raise Forbidden("Hồ sơ tài xế đang ngừng hoạt động")
    if dispatch_service.open_shift(driver.id):
        raise Conflict("Bạn đang trong ca, hãy check-out trước", code="SHIFT_OPEN")
    if lat is not None and driver.location_consent_at is None:
        if not consent:
            raise Unprocessable("Cần đồng ý cho phép thu vị trí trong ca làm việc", code="CONSENT_REQUIRED")
        driver.location_consent_at = utcnow()
    vehicle = db.session.get(Vehicle, vehicle_id)
    if not vehicle:
        raise Unprocessable("Chọn xe", field_errors={"vehicle_id": ["Bắt buộc"]})
    trailer = db.session.get(Trailer, trailer_id) if trailer_id else None
    problems = dispatch_service.availability_problems(driver, vehicle, trailer)
    if problems:
        raise Conflict("Không check-in được: " + "; ".join(problems), code="NOT_AVAILABLE",
                       extra={"problems": problems})
    loc, in_zone = nearest_checkin_location(lat, lng)
    reasons = []
    if cfg.get("shift.require_zone") and not in_zone:
        reasons.append("Check-in ngoài điểm cho phép" if lat is not None else "Không có vị trí GPS")
    if mock_location:
        reasons.append("Phát hiện vị trí giả lập")
    shift = DriverShift(driver_id=driver.id, business_date=business_date(), status=ShiftStatus.OPEN,
                        vehicle_id=vehicle.id, trailer_id=trailer.id if trailer else None, checkin_at=utcnow(),
                        checkin_lat=lat, checkin_lng=lng, checkin_location_id=loc.id if loc and in_zone else None,
                        checkin_in_zone=in_zone, odo_start=odo, mock_location=bool(mock_location),
                        checklist=checklist, review_reason="; ".join(reasons) or None, note=note)
    db.session.add(shift)
    db.session.flush()
    if odo and (vehicle.odometer_km or 0) < odo:
        vehicle.odometer_km = odo
    attachment_service.claim(user, photo_ids, "SHIFT", shift.id)
    if lat is not None:
        db.session.add(LocationPing(driver_id=driver.id, shift_id=shift.id, lat=lat, lng=lng, accuracy_m=accuracy_m))
    if reasons:
        notify_service.notify(notify_service.team_staff(driver.id, ("SHIFT_LEAD",)), "shift.review",
                              f"{driver.full_name} check-in cần xem lại", "; ".join(reasons),
                              link=f"/admin/shifts/{shift.id}")
    audit("shift.checkin", "driver_shift", shift.id, after={"vehicle": vehicle.license_plate, "in_zone": in_zone})
    db.session.commit()
    return shift


def check_out(user: User, lat: float | None = None, lng: float | None = None, odo: int | None = None,
              note: str | None = None, mock_location: bool = False) -> DriverShift:
    driver = current_driver(user)
    shift = db.session.execute(select(DriverShift).where(DriverShift.driver_id == driver.id,
                                                         DriverShift.status == ShiftStatus.OPEN).with_for_update()
                               ).scalar_one_or_none()
    if not shift:
        raise Conflict("Bạn chưa check-in ca", code="NO_OPEN_SHIFT")
    running = db.session.scalars(select(Trip.code).where(Trip.driver_id == driver.id,
                                                         Trip.status == TripStatus.IN_PROGRESS)).all()
    if running:
        raise Conflict(f"Còn chuyến đang chạy ({', '.join(running)}). Hoàn thành hoặc báo trưởng ca bàn giao.",
                       code="TRIP_RUNNING")
    if odo is not None and shift.odo_start is not None and odo < shift.odo_start:
        raise Unprocessable("Km cuối ca nhỏ hơn km đầu ca", field_errors={"odo": ["Không hợp lệ"]})
    _, in_zone = nearest_checkin_location(lat, lng)
    shift.checkout_at = utcnow()
    shift.checkout_lat, shift.checkout_lng, shift.checkout_in_zone, shift.odo_end = lat, lng, in_zone, odo
    shift.mock_location = shift.mock_location or bool(mock_location)
    if note:
        shift.note = ((shift.note or "") + " | " + note).strip(" |")
    reasons = [shift.review_reason] if shift.review_reason else []
    if shift.hours and shift.hours > int(cfg.get("shift.max_hours")):
        reasons.append(f"Ca dài {shift.hours} giờ")
    if mock_location:
        reasons.append("Phát hiện vị trí giả lập khi check-out")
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
    if not shift:
        return 0  # ngoài ca: không thu vị trí
    active = db.session.scalar(select(Trip.id).where(Trip.driver_id == driver.id,
                                                     Trip.status == TripStatus.IN_PROGRESS))
    n = 0
    now = utcnow()
    for p in points[:200]:
        try:
            at = datetime.fromisoformat(p["at"]) if p.get("at") else now
            if at.tzinfo is None or at > now + timedelta(minutes=2) or at < shift.checkin_at - timedelta(minutes=5):
                continue
            db.session.add(LocationPing(driver_id=driver.id, shift_id=shift.id, trip_id=active, at=at,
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
    if shift.status not in (ShiftStatus.NEEDS_REVIEW, ShiftStatus.CLOSED):
        raise Conflict("Ca chưa kết thúc hoặc đã xử lý", code="INVALID_STATE")
    if not approve and not (note or "").strip():
        raise Unprocessable("Không công nhận ca phải có lý do", field_errors={"note": ["Bắt buộc"]})
    shift.status = ShiftStatus.APPROVED if approve else ShiftStatus.REJECTED
    shift.reviewed_by, shift.reviewed_at = user.id, utcnow()
    if note:
        shift.note = ((shift.note or "") + " | Duyệt: " + note).strip(" |")
    audit("shift.review", "driver_shift", shift.id, after={"status": shift.status, "note": note})
    db.session.commit()
    return shift


def force_close(user: User, shift_id: int, note: str) -> DriverShift:
    """Trưởng ca đóng ca hộ khi tài xế quên check-out."""
    require_perm(user, P.SHIFT_REVIEW)
    shift = db.session.get(DriverShift, shift_id)
    if not shift or shift.status != ShiftStatus.OPEN or not data_scope(user).allows_driver(shift.driver):
        raise NotFound("Không tìm thấy ca đang mở")
    shift.checkout_at = utcnow()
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
        stmt = stmt.where(DriverShift.status.in_(status.split(",")))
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
