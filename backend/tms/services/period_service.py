"""Kỳ lương: tạo, khóa dòng, đánh dấu cần tính lại (M06-01, BR10, BR11)."""

from datetime import date

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..common.audit import audit
from ..common.errors import Conflict, NotFound, Unprocessable
from ..common.timeutil import month_bounds
from ..extensions import db
from ..models import PayrollPeriod, PeriodStatus


def get_period(period_id: int) -> PayrollPeriod:
    p = db.session.get(PayrollPeriod, period_id)
    if not p:
        raise NotFound("Không tìm thấy kỳ lương")
    return p


def find_period(year: int, month: int) -> PayrollPeriod | None:
    return db.session.scalar(select(PayrollPeriod).where(PayrollPeriod.year == year, PayrollPeriod.month == month))


def create_period(year: int, month: int, commit: bool = True) -> PayrollPeriod:
    if not (1 <= month <= 12) or not (2000 <= year <= 2100):
        raise Unprocessable("Năm/tháng không hợp lệ")
    if find_period(year, month):
        raise Conflict(f"Kỳ {year:04d}-{month:02d} đã tồn tại", code="PERIOD_EXISTS")
    start, end = month_bounds(year, month)
    p = PayrollPeriod(year=year, month=month, start_date=start, end_date=end, status=PeriodStatus.OPEN,
                      mode=_default_mode())
    db.session.add(p)
    db.session.flush()
    audit("period.create", "payroll_period", p.id, after={"code": p.code})
    if commit:
        db.session.commit()
    return p


def get_or_create_period_for(day: date) -> PayrollPeriod:
    p = find_period(day.year, day.month)
    if p:
        return p
    try:
        with db.session.begin_nested():
            start, end = month_bounds(day.year, day.month)
            p = PayrollPeriod(year=day.year, month=day.month, start_date=start, end_date=end, mode=_default_mode())
            db.session.add(p)
        return p
    except IntegrityError:
        # Tiến trình khác vừa tạo kỳ này
        return find_period(day.year, day.month)


def _default_mode() -> str:
    from . import settings_service

    return settings_service.get("payroll.default_mode")


def set_mode(period_id: int, mode: str) -> PayrollPeriod:
    p = lock_period(period_id, write=True)
    if mode not in ("QTY", "TRIP"):
        raise Unprocessable("Cách tính lương không hợp lệ")
    if p.status == PeriodStatus.CLOSED or p.calc_run:
        raise Conflict("Chỉ đổi cách tính khi kỳ chưa tổng hợp", code="INVALID_STATE")
    p.mode = mode
    audit("period.mode", "payroll_period", p.id, after={"mode": mode})
    db.session.commit()
    return p


def lock_period(period_id: int, write: bool = False) -> PayrollPeriod:
    """write=False: FOR SHARE (ghi công), write=True: FOR UPDATE (tổng hợp/chốt)."""
    stmt = (
        select(PayrollPeriod)
        .where(PayrollPeriod.id == period_id)
        .with_for_update(read=not write)
        .execution_options(populate_existing=True)
    )
    p = db.session.execute(stmt).scalar_one_or_none()
    if not p:
        raise NotFound("Không tìm thấy kỳ lương")
    return p


def lock_open_period_for_attendance(period_id: int) -> PayrollPeriod:
    p = lock_period(period_id, write=False)
    if p.status == PeriodStatus.CLOSED:
        raise Conflict(f"Kỳ {p.code} đã chốt, không thể ghi/sửa công", code="PERIOD_CLOSED")
    return p


def mark_dirty(period: PayrollPeriod, reason: str) -> None:
    """Công đã duyệt thay đổi: bảng lương nháp cần tính lại; hủy xác nhận nếu có (quay lại REVIEWING)."""
    if period.status == PeriodStatus.CLOSED:
        raise Conflict(f"Kỳ {period.code} đã chốt", code="PERIOD_CLOSED")
    changed = False
    if period.calc_run > 0 and not period.needs_recalc:
        period.needs_recalc = True
        changed = True
    if period.status == PeriodStatus.APPROVED:
        period.status = PeriodStatus.REVIEWING
        period.approved_at = None
        period.approved_by = None
        changed = True
        audit("period.unapprove", "payroll_period", period.id, after={"reason": reason})
    if changed:
        period.version += 1
