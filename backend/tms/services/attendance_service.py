"""M04: check-in, dòng sản lượng, tính tiền + snapshot, gửi duyệt, lịch sử."""

from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..common.audit import audit
from ..common.errors import Conflict, Forbidden, NotFound, Unprocessable
from ..common.rbac import P, current_driver, data_scope, has_perm
from ..common.timeutil import business_date, month_bounds, utcnow
from ..extensions import db
from ..models import (
    Attendance,
    AttendanceApproval,
    AttendanceDetail,
    AttStatus,
    DriverStatus,
    User,
    Vehicle,
    VehicleChangeLog,
)
from . import catalog_service, fleet_service, period_service

# ---------- helpers ----------

def _load(att_id: int, user: User, lock: bool = False) -> Attendance:
    stmt = select(Attendance).where(Attendance.id == att_id)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    att = db.session.execute(stmt).scalar_one_or_none()
    # Ngoài phạm vi -> 404 để không lộ dữ liệu người khác (M01-03, T14)
    if att is None or not data_scope(user).allows_driver(att.driver):
        raise NotFound("Không tìm thấy bản chấm công")
    return att


def get_for_user(att_id: int, user: User) -> Attendance:
    if not (has_perm(user, P.ATT_OWN) or has_perm(user, P.ATT_VIEW) or has_perm(user, P.ATT_REVIEW)):
        raise Forbidden("Không có quyền xem chấm công")
    return _load(att_id, user)


def _load_own_editable(att_id: int, user: User) -> Attendance:
    if not has_perm(user, P.ATT_OWN):
        raise Forbidden("Chỉ tài xế được nhập sản lượng của mình")
    att = _load(att_id, user)
    # Thứ tự khóa thống nhất: kỳ -> công (tránh deadlock với tổng hợp/chốt kỳ)
    period_service.lock_open_period_for_attendance(att.period_id)
    att = _load(att_id, user, lock=True)
    if att.status not in AttStatus.EDITABLE:
        raise Conflict(f"Bản chấm công ở trạng thái {AttStatus.LABELS[att.status]}, không được sửa",
                       code="INVALID_STATE")
    return att


def _touch(att: Attendance) -> None:
    """Mọi thay đổi nội dung tăng version; sửa bản trả lại đưa về Nháp (RETURNED -> DRAFT)."""
    att.version += 1
    if att.status == AttStatus.RETURNED:
        att.status = AttStatus.DRAFT


def _check_version(att: Attendance, version: int | None) -> None:
    if version is not None and version != att.version:
        raise Conflict("Dữ liệu đã thay đổi ở nơi khác, vui lòng tải lại", code="VERSION_CONFLICT",
                       extra={"current_version": att.version})


def _active_vehicle(vehicle_id: int) -> Vehicle:
    v = db.session.get(Vehicle, vehicle_id)
    if not v or v.status != "ACTIVE":
        raise Unprocessable("Xe không tồn tại hoặc ngừng hoạt động", field_errors={"vehicle_id": ["Không hợp lệ"]})
    return v


def _apply_price(detail: AttendanceDetail, work_date: date) -> None:
    rule = catalog_service.resolve_price(detail.work_type_id, detail.area_id, work_date)
    if rule is None:
        detail.pricing_rule_id = None
        detail.unit_price = None
        detail.amount = None
    else:
        detail.pricing_rule_id = rule.id
        detail.unit_price = rule.price
        # Backend tính tiền (BR07): amount = qty x price, NUMERIC
        detail.amount = (Decimal(detail.quantity) * Decimal(rule.price)).quantize(Decimal("0.01"))


def _snapshot_catalog(detail: AttendanceDetail, require_active: bool = True) -> None:
    wt = catalog_service.get_work_type(detail.work_type_id)
    ar = catalog_service.get_area(detail.area_id)
    if require_active and not wt.active:
        raise Unprocessable("Loại công đã ngừng sử dụng", field_errors={"work_type_id": ["Ngừng sử dụng"]})
    if require_active and not ar.active:
        raise Unprocessable("Khu vực đã ngừng hoạt động", field_errors={"area_id": ["Ngừng hoạt động"]})
    detail.work_type_code, detail.work_type_name, detail.unit = wt.code, wt.name, wt.unit
    detail.area_code, detail.area_name = ar.code, ar.name


def _validate_qty(qty) -> int:
    if isinstance(qty, bool) or not isinstance(qty, int) or qty <= 0:
        raise Unprocessable("Số lượng phải là số nguyên dương", field_errors={"quantity": ["Số nguyên > 0"]})
    if qty > 1000:
        raise Unprocessable("Số lượng vượt giới hạn cho phép", field_errors={"quantity": ["Tối đa 1000"]})
    return qty


# ---------- check-in ----------

def check_in(user: User, vehicle_id: int | None = None, reason: str | None = None,
             note: str | None = None) -> Attendance:
    if not has_perm(user, P.ATT_OWN):
        raise Forbidden("Chỉ tài xế được chấm công")
    driver = current_driver(user)
    if driver.status != DriverStatus.ACTIVE:
        raise Forbidden("Hồ sơ tài xế đang ngừng hoạt động")

    # Ngày nghiệp vụ do server xác định theo giờ Việt Nam (BR03), không tin ngày client
    work_date = business_date()
    existing = db.session.scalar(
        select(Attendance).where(Attendance.driver_id == driver.id, Attendance.work_date == work_date)
    )
    if existing:
        raise Conflict("Hôm nay bạn đã check-in", code="ALREADY_CHECKED_IN", extra={"attendance_id": existing.id})

    default = fleet_service.default_vehicle(driver.id, work_date)
    actual = _active_vehicle(vehicle_id) if vehicle_id else default
    if actual is None:
        raise Unprocessable("Chưa có xe mặc định, vui lòng chọn xe", field_errors={"vehicle_id": ["Bắt buộc"]})
    changed = default is not None and actual.id != default.id
    reason = (reason or "").strip() or None
    if changed and not reason:
        # T01: đổi xe thiếu lý do -> 422, không lưu
        raise Unprocessable("Phải nhập lý do khi dùng xe khác xe mặc định", code="REASON_REQUIRED",
                            field_errors={"reason": ["Bắt buộc khi đổi xe"]})

    period = period_service.get_or_create_period_for(work_date)
    period_service.lock_open_period_for_attendance(period.id)

    att = Attendance(
        driver_id=driver.id, period_id=period.id, work_date=work_date, checkin_at=utcnow(),
        status=AttStatus.DRAFT, version=1,
        default_vehicle_id=default.id if default else None, default_plate=default.license_plate if default else None,
        actual_vehicle_id=actual.id, actual_plate=actual.license_plate,
        vehicle_change_reason=reason if changed else None, note=note,
    )
    db.session.add(att)
    try:
        db.session.flush()
    except IntegrityError as exc:
        db.session.rollback()
        raise Conflict("Hôm nay bạn đã check-in", code="ALREADY_CHECKED_IN") from exc
    if changed:
        db.session.add(VehicleChangeLog(attendance_id=att.id, default_plate=att.default_plate,
                                        actual_plate=att.actual_plate, reason=reason, actor_id=user.id))
    audit("attendance.checkin", "attendance", att.id,
          after={"work_date": work_date, "plate": att.actual_plate, "vehicle_changed": changed})
    db.session.commit()
    return att


def change_vehicle(user: User, att_id: int, vehicle_id: int, reason: str | None, version: int | None) -> Attendance:
    att = _load_own_editable(att_id, user)
    _check_version(att, version)
    v = _active_vehicle(vehicle_id)
    reason = (reason or "").strip() or None
    changed = att.default_vehicle_id is not None and v.id != att.default_vehicle_id
    if changed and not reason:
        raise Unprocessable("Phải nhập lý do khi dùng xe khác xe mặc định", code="REASON_REQUIRED",
                            field_errors={"reason": ["Bắt buộc khi đổi xe"]})
    if v.id == att.actual_vehicle_id:
        return att
    att.actual_vehicle_id, att.actual_plate = v.id, v.license_plate
    att.vehicle_change_reason = reason if changed else None
    if changed:
        db.session.add(VehicleChangeLog(attendance_id=att.id, default_plate=att.default_plate,
                                        actual_plate=v.license_plate, reason=reason, actor_id=user.id))
    _touch(att)
    audit("attendance.change_vehicle", "attendance", att.id, after={"plate": v.license_plate, "reason": reason})
    db.session.commit()
    return att


# ---------- details ----------

def add_detail(user: User, att_id: int, work_type_id: int, area_id: int, quantity: int,
               note: str | None = None) -> AttendanceDetail:
    att = _load_own_editable(att_id, user)
    detail = AttendanceDetail(attendance_id=att.id, work_type_id=work_type_id, area_id=area_id,
                              quantity=_validate_qty(quantity), note=note)
    _snapshot_catalog(detail)
    _apply_price(detail, att.work_date)
    att.details.append(detail)
    _touch(att)
    db.session.flush()
    audit("attendance.detail_add", "attendance_detail", detail.id,
          after={"attendance_id": att.id, "type": detail.work_type_code, "area": detail.area_code,
                 "qty": detail.quantity, "price": detail.unit_price, "amount": detail.amount})
    db.session.commit()
    return detail


def _load_detail(detail_id: int, user: User) -> tuple[AttendanceDetail, Attendance]:
    detail = db.session.get(AttendanceDetail, detail_id)
    if not detail:
        raise NotFound("Không tìm thấy dòng sản lượng")
    att = _load_own_editable(detail.attendance_id, user)
    return detail, att


def update_detail(user: User, detail_id: int, work_type_id: int | None = None, area_id: int | None = None,
                  quantity: int | None = None, note: str | None = None) -> AttendanceDetail:
    detail, att = _load_detail(detail_id, user)
    before = {"type": detail.work_type_code, "area": detail.area_code, "qty": detail.quantity,
              "amount": detail.amount}
    reprice = False
    if work_type_id is not None and work_type_id != detail.work_type_id:
        detail.work_type_id, reprice = work_type_id, True
    if area_id is not None and area_id != detail.area_id:
        detail.area_id, reprice = area_id, True
    if quantity is not None:
        detail.quantity = _validate_qty(quantity)
    if note is not None:
        detail.note = note
    if reprice:
        _snapshot_catalog(detail)
    if reprice or detail.pricing_rule_id is None:
        _apply_price(detail, att.work_date)
    elif detail.unit_price is not None:
        # Giữ snapshot đơn giá, chỉ tính lại thành tiền theo số lượng mới
        detail.amount = (Decimal(detail.quantity) * Decimal(detail.unit_price)).quantize(Decimal("0.01"))
    _touch(att)
    audit("attendance.detail_update", "attendance_detail", detail.id, before=before,
          after={"type": detail.work_type_code, "area": detail.area_code, "qty": detail.quantity,
                 "amount": detail.amount})
    db.session.commit()
    return detail


def delete_detail(user: User, detail_id: int) -> Attendance:
    detail, att = _load_detail(detail_id, user)
    audit("attendance.detail_delete", "attendance_detail", detail.id,
          before={"attendance_id": att.id, "type": detail.work_type_code, "qty": detail.quantity})
    att.details.remove(detail)
    _touch(att)
    db.session.commit()
    return att


# ---------- submit ----------

def submit(user: User, att_id: int, version: int | None) -> Attendance:
    att = _load_own_editable(att_id, user)
    _check_version(att, version)
    if not att.details:
        raise Unprocessable("Chưa có dòng sản lượng nào", code="NO_DETAILS")
    # Thử tra lại giá cho các dòng còn thiếu (giá có thể vừa được bổ sung)
    for x in att.details:
        if x.pricing_rule_id is None:
            _apply_price(x, att.work_date)
    missing = [x for x in att.details if x.pricing_rule_id is None]
    if missing:
        db.session.commit()  # lưu kết quả tra giá lại (nếu có)
        raise Unprocessable(
            "Chưa có đơn giá cho một số dòng, không thể gửi duyệt",
            code="PRICE_NOT_FOUND",
            extra={"detail_ids": [x.id for x in missing]},
        )
    prev = att.status
    att.status = AttStatus.SUBMITTED
    att.submitted_at = utcnow()
    att.version += 1
    db.session.add(AttendanceApproval(attendance_id=att.id, actor_id=user.id, action="SUBMIT",
                                      from_status=prev, to_status=att.status))
    audit("attendance.submit", "attendance", att.id, after={"total": att.total_amount})
    db.session.commit()
    return att


# ---------- queries ----------

def today(user: User) -> Attendance | None:
    driver = current_driver(user)
    return db.session.scalar(
        select(Attendance).where(Attendance.driver_id == driver.id, Attendance.work_date == business_date())
    )


def history_stmt(user: User, year: int | None = None, month: int | None = None, status: str | None = None,
                 driver_id: int | None = None, date_from: date | None = None, date_to: date | None = None,
                 period_id: int | None = None):
    stmt = select(Attendance).order_by(Attendance.work_date.desc(), Attendance.id.desc())
    stmt = data_scope(user).apply(stmt, Attendance.driver_id)
    if year and month:
        # M04-05: lọc đúng tháng, không lẫn tháng khác
        start, end = month_bounds(year, month)
        stmt = stmt.where(Attendance.work_date >= start, Attendance.work_date < end)
    if period_id:
        stmt = stmt.where(Attendance.period_id == period_id)
    if date_from:
        stmt = stmt.where(Attendance.work_date >= date_from)
    if date_to:
        stmt = stmt.where(Attendance.work_date <= date_to)
    if status:
        stmt = stmt.where(Attendance.status.in_(status.split(",")))
    if driver_id:
        stmt = stmt.where(Attendance.driver_id == driver_id)
    return stmt
