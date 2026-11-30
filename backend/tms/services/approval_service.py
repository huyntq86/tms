"""M05: hàng đợi duyệt, duyệt / trả lại / thu hồi duyệt, kiểm tra bất thường."""

from collections import Counter

from sqlalchemy import select

from ..common.audit import audit
from ..common.errors import Conflict, Forbidden, NotFound, Unprocessable
from ..common.rbac import P, data_scope, has_perm, require_perm
from ..common.timeutil import utcnow
from ..extensions import db
from ..models import Attendance, AttendanceApproval, AttendanceDetail, AttStatus, Driver, User
from . import period_service

LARGE_QTY_THRESHOLD = 20


def queue_stmt(user: User, period_id: int | None = None, driver_id: int | None = None,
               status: str = AttStatus.SUBMITTED, team_id: int | None = None):
    require_perm(user, P.ATT_REVIEW, P.ATT_VIEW)
    stmt = select(Attendance).order_by(Attendance.work_date, Attendance.id)
    stmt = data_scope(user).apply(stmt, Attendance.driver_id)
    if status:
        stmt = stmt.where(Attendance.status.in_(status.split(",")))
    if period_id:
        stmt = stmt.where(Attendance.period_id == period_id)
    if driver_id:
        stmt = stmt.where(Attendance.driver_id == driver_id)
    if team_id:
        stmt = stmt.where(Attendance.driver_id.in_(select(Driver.id).where(Driver.team_id == team_id)))
    return stmt


def _load_for_review(user: User, att_id: int, period_write: bool):
    """Khóa theo thứ tự kỳ -> công. Trả về (attendance, period)."""
    att = db.session.get(Attendance, att_id)
    if att is None or not data_scope(user).allows_driver(att.driver):
        raise NotFound("Không tìm thấy bản chấm công")
    # Không tự duyệt công của chính mình
    if att.driver.user_id == user.id:
        raise Forbidden("Không được tự duyệt công của mình")
    period = period_service.lock_period(att.period_id, write=period_write)
    if period.status == "CLOSED":
        raise Conflict(f"Kỳ {period.code} đã chốt", code="PERIOD_CLOSED")
    att = db.session.execute(
        select(Attendance).where(Attendance.id == att_id).with_for_update().execution_options(populate_existing=True)
    ).scalar_one()
    return att, period


def _record(att: Attendance, user: User, action: str, from_status: str, reason: str | None = None):
    db.session.add(AttendanceApproval(attendance_id=att.id, actor_id=user.id, action=action,
                                      from_status=from_status, to_status=att.status, reason=reason))
    audit(f"attendance.{action.lower()}", "attendance", att.id,
          before={"status": from_status}, after={"status": att.status, "reason": reason})


def approve(user: User, att_id: int, version: int | None = None) -> Attendance:
    require_perm(user, P.ATT_REVIEW)  # T05: tài xế tự duyệt -> 403
    att, period = _load_for_review(user, att_id, period_write=True)
    if att.status != AttStatus.SUBMITTED:
        raise Conflict("Chỉ duyệt được bản đang chờ duyệt", code="INVALID_STATE")
    if version is not None and version != att.version:
        raise Conflict("Dữ liệu đã thay đổi, vui lòng tải lại", code="VERSION_CONFLICT")
    if any(d.pricing_rule_id is None for d in att.details):
        raise Unprocessable("Còn dòng thiếu đơn giá", code="PRICE_NOT_FOUND")
    period_service.mark_dirty(period, f"approve attendance {att.id}")
    prev = att.status
    att.status = AttStatus.APPROVED
    att.decided_at, att.decided_by = utcnow(), user.id
    att.version += 1
    _record(att, user, "APPROVE", prev)
    db.session.commit()
    return att


def reject(user: User, att_id: int, reason: str, version: int | None = None) -> Attendance:
    require_perm(user, P.ATT_REVIEW)
    reason = (reason or "").strip()
    if not reason:
        raise Unprocessable("Trả lại bắt buộc nhập lý do", code="REASON_REQUIRED",
                            field_errors={"reason": ["Bắt buộc"]})
    att, _ = _load_for_review(user, att_id, period_write=False)
    if att.status != AttStatus.SUBMITTED:
        raise Conflict("Chỉ trả lại được bản đang chờ duyệt", code="INVALID_STATE")
    if version is not None and version != att.version:
        raise Conflict("Dữ liệu đã thay đổi, vui lòng tải lại", code="VERSION_CONFLICT")
    prev = att.status
    att.status = AttStatus.RETURNED
    att.decided_at, att.decided_by = utcnow(), user.id
    att.last_return_reason = reason
    att.version += 1
    _record(att, user, "RETURN", prev, reason)
    db.session.commit()
    return att


def revoke(user: User, att_id: int, reason: str) -> Attendance:
    """Thu hồi duyệt (chưa chốt kỳ): chuyển về Trả lại để sửa, buộc tính lại bảng lương nháp."""
    require_perm(user, P.ATT_REVOKE)
    reason = (reason or "").strip()
    if not reason:
        raise Unprocessable("Thu hồi duyệt bắt buộc nhập lý do", code="REASON_REQUIRED",
                            field_errors={"reason": ["Bắt buộc"]})
    att, period = _load_for_review(user, att_id, period_write=True)
    if att.status != AttStatus.APPROVED:
        raise Conflict("Chỉ thu hồi được bản đã duyệt và chưa khóa", code="INVALID_STATE")
    period_service.mark_dirty(period, f"revoke attendance {att.id}")
    prev = att.status
    att.status = AttStatus.RETURNED
    att.last_return_reason = reason
    att.decided_at, att.decided_by = utcnow(), user.id
    att.version += 1
    _record(att, user, "REVOKE", prev, reason)
    db.session.commit()
    return att


def anomalies(user: User, period_id: int) -> dict:
    """M05-04: thiếu giá, trùng nghi vấn, chưa duyệt, đổi xe, sản lượng lớn."""
    if not (has_perm(user, P.ATT_REVIEW) or has_perm(user, P.ATT_VIEW)):
        raise Forbidden("Không có quyền")
    period_service.get_period(period_id)
    stmt = data_scope(user).apply(
        select(Attendance).where(Attendance.period_id == period_id), Attendance.driver_id
    )
    atts = db.session.scalars(stmt).all()

    def ref(a: Attendance, **kw):
        return {"attendance_id": a.id, "driver_code": a.driver.driver_code, "driver_name": a.driver.full_name,
                "work_date": a.work_date.isoformat(), "status": a.status, **kw}

    missing_price, duplicates, pending, vehicle_changes, large_qty = [], [], [], [], []
    for a in atts:
        miss = [d.id for d in a.details if d.pricing_rule_id is None]
        if miss:
            missing_price.append(ref(a, detail_ids=miss))
        keys = Counter((d.work_type_id, d.area_id) for d in a.details)
        dup = [f"{d.work_type_code}/{d.area_code}" for d in a.details if keys[(d.work_type_id, d.area_id)] > 1]
        if dup:
            duplicates.append(ref(a, lines=sorted(set(dup))))
        if a.status in AttStatus.PENDING:
            pending.append(ref(a))
        if a.vehicle_changed:
            vehicle_changes.append(ref(a, default_plate=a.default_plate, actual_plate=a.actual_plate,
                                       reason=a.vehicle_change_reason))
        big = [d.id for d in a.details if d.quantity > LARGE_QTY_THRESHOLD]
        if big:
            large_qty.append(ref(a, detail_ids=big))

    # Cùng một xe thực tế được nhiều tài xế khai trong cùng ngày
    by_vehicle: dict[tuple, list[Attendance]] = {}
    for a in atts:
        by_vehicle.setdefault((a.work_date, a.actual_vehicle_id), []).append(a)
    shared = [
        {"work_date": k[0].isoformat(), "plate": v[0].actual_plate, "attendance_ids": [x.id for x in v]}
        for k, v in by_vehicle.items() if len(v) > 1
    ]
    return {
        "period_id": period_id,
        "missing_price": missing_price,
        "suspected_duplicates": duplicates,
        "shared_vehicle_same_day": shared,
        "not_approved": pending,
        "vehicle_changes": vehicle_changes,
        "large_quantity": large_qty,
        "counts": {
            "missing_price": len(missing_price), "suspected_duplicates": len(duplicates) + len(shared),
            "not_approved": len(pending), "vehicle_changes": len(vehicle_changes), "large_quantity": len(large_qty),
        },
    }


def details_for(att_ids: list[int]):
    return db.session.scalars(select(AttendanceDetail).where(AttendanceDetail.attendance_id.in_(att_ids))).all()
