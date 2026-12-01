"""M06: tổng hợp, phiên bản bảng lương, xác nhận, chốt kỳ, điều chỉnh có kiểm soát."""

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from flask import current_app
from sqlalchemy import func, select, update

from ..common.audit import audit
from ..common.errors import Conflict, Forbidden, NotFound, Unprocessable
from ..common.rbac import P, data_scope, has_perm, require_perm
from ..common.timeutil import utcnow
from ..extensions import db
from ..models import (
    AdjStatus,
    Attendance,
    AttStatus,
    Driver,
    HrPayslip,
    LedgerEntry,
    Payroll,
    PayrollAdjustment,
    PayrollDetail,
    PayrollPeriod,
    PeriodStatus,
    Settlement,
    Trip,
    TripStatus,
    User,
)
from . import payroll_v2, period_service

ZERO = Decimal(0)


def _check_version(period: PayrollPeriod, version: int | None):
    if version is not None and version != period.version:
        raise Conflict("Kỳ lương đã thay đổi, vui lòng tải lại", code="VERSION_CONFLICT",
                       extra={"current_version": period.version})


def _source_totals(period_id: int) -> dict[int, dict]:
    """Tổng hợp từ nguồn: chỉ công APPROVED/LOCKED đúng kỳ + điều chỉnh đã duyệt (BR10)."""
    atts = db.session.scalars(
        select(Attendance)
        .where(Attendance.period_id == period_id, Attendance.status.in_([AttStatus.APPROVED, AttStatus.LOCKED]))
        .order_by(Attendance.driver_id, Attendance.work_date)
    ).all()
    out: dict[int, dict] = defaultdict(lambda: {"days": set(), "qty": 0, "work": ZERO, "adj": ZERO, "atts": []})
    for a in atts:
        bucket = out[a.driver_id]
        bucket["days"].add(a.work_date)
        bucket["atts"].append(a)
        for d in a.details:
            bucket["qty"] += d.quantity
            bucket["work"] += Decimal(d.amount)
    adjs = db.session.execute(
        select(PayrollAdjustment.driver_id, func.sum(PayrollAdjustment.amount))
        .where(PayrollAdjustment.target_period_id == period_id, PayrollAdjustment.status == AdjStatus.APPROVED)
        .group_by(PayrollAdjustment.driver_id)
    ).all()
    for driver_id, amount in adjs:
        out[driver_id]["adj"] += Decimal(amount)
    return out


def calculate(user: User, period_id: int) -> dict:
    require_perm(user, P.PERIOD_MANAGE)
    period = period_service.lock_period(period_id, write=True)
    if period.status == PeriodStatus.CLOSED:
        raise Conflict("Kỳ đã chốt, không thể tính lại", code="PERIOD_CLOSED")

    run = period.calc_run + 1
    # Tính lại thay thế bản nháp cũ, không cộng dồn (T07)
    db.session.execute(
        update(Payroll).where(Payroll.period_id == period.id, Payroll.is_current.is_(True)).values(is_current=False)
    )
    grand = ZERO
    if period.mode == "TRIP":
        totals = {}
        for driver_id in sorted(payroll_v2.candidate_driver_ids(period)):
            p = payroll_v2.build_payroll(period, db.session.get(Driver, driver_id), run, user.id)
            if p is not None:
                db.session.add(p)
                totals[driver_id] = p
                grand += p.total_amount
    else:
        totals = _source_totals(period.id)
    for driver_id, t in (totals.items() if period.mode != "TRIP" else []):
        driver = db.session.get(Driver, driver_id)
        payroll = Payroll(
            period_id=period.id, driver_id=driver_id, calc_run=run, is_current=True,
            working_days=len(t["days"]), total_quantity=t["qty"], work_amount=t["work"],
            adjustment_amount=t["adj"], total_amount=t["work"] + t["adj"],
            driver_code=driver.driver_code, driver_name=driver.full_name, created_by=user.id,
        )
        for a in t["atts"]:
            for d in a.details:
                payroll.details.append(PayrollDetail(
                    source_detail_id=d.id, attendance_id=a.id, work_date=a.work_date, plate=a.actual_plate,
                    work_type_code=d.work_type_code, work_type_name=d.work_type_name, unit=d.unit,
                    area_code=d.area_code, area_name=d.area_name, quantity=d.quantity,
                    unit_price=d.unit_price, amount=d.amount,
                ))
        db.session.add(payroll)
        grand += payroll.total_amount

    period.calc_run = run
    period.needs_recalc = False
    period.last_calculated_at = utcnow()
    if period.status in (PeriodStatus.OPEN, PeriodStatus.APPROVED):
        period.status = PeriodStatus.REVIEWING
        period.approved_at = period.approved_by = None
    period.version += 1
    audit("period.calculate", "payroll_period", period.id,
          after={"calc_run": run, "drivers": len(totals), "total": grand})
    db.session.commit()
    return {"period_id": period.id, "calc_run": run, "drivers": len(totals), "total_amount": grand}


def pending_summary(period_id: int) -> dict:
    rows = db.session.execute(
        select(Attendance.status, func.count())
        .where(Attendance.period_id == period_id, Attendance.status.in_(AttStatus.PENDING))
        .group_by(Attendance.status)
    ).all()
    pending_adj = db.session.scalar(
        select(func.count()).where(PayrollAdjustment.target_period_id == period_id,
                                   PayrollAdjustment.status == AdjStatus.PENDING)
    )
    out = {"attendances": {s: c for s, c in rows}, "adjustments": pending_adj or 0}
    period = db.session.get(PayrollPeriod, period_id)
    if period is not None and period.mode == "TRIP":
        out.update(payroll_v2.pending(period))
    return out


def has_pending(pend: dict) -> bool:
    return bool(pend["attendances"] or pend["adjustments"] or pend.get("trips_unapproved")
                or pend.get("shifts_unreviewed") or pend.get("pay_items_pending"))


def approve_period(user: User, period_id: int, version: int | None) -> PayrollPeriod:
    require_perm(user, P.PERIOD_APPROVE)
    period = period_service.lock_period(period_id, write=True)
    _check_version(period, version)
    if period.status != PeriodStatus.REVIEWING:
        raise Conflict("Chỉ xác nhận kỳ đang đối soát", code="INVALID_STATE")
    if period.needs_recalc or period.calc_run == 0:
        raise Conflict("Dữ liệu công đã thay đổi, cần tổng hợp lại trước khi xác nhận", code="NEEDS_RECALC")
    period.status = PeriodStatus.APPROVED
    period.approved_by, period.approved_at = user.id, utcnow()
    period.version += 1
    audit("period.approve", "payroll_period", period.id, after={"version": period.version})
    db.session.commit()
    return period


def close_period(user: User, period_id: int, version: int | None) -> PayrollPeriod:
    """BR11: chốt trong 1 transaction - khóa kỳ, kiểm tra version, hồ sơ tồn đọng, đối chiếu tổng, khóa công."""
    require_perm(user, P.PERIOD_CLOSE)
    period = period_service.lock_period(period_id, write=True)
    _check_version(period, version)
    if period.status != PeriodStatus.APPROVED:
        raise Conflict("Kỳ phải được xác nhận trước khi chốt", code="INVALID_STATE")
    pend = pending_summary(period.id)
    if has_pending(pend):
        raise Conflict("Còn hồ sơ chưa xử lý, không thể chốt kỳ", code="PENDING_RECORDS", extra={"pending": pend})

    # Đối chiếu tổng nguồn với bảng lương hiện hành
    current = {p.driver_id: p for p in db.session.scalars(
        select(Payroll).where(Payroll.period_id == period.id, Payroll.is_current.is_(True))
    )}
    if period.mode == "TRIP":
        src_net = payroll_v2.source_totals(period)
        mismatch = set(src_net) ^ set(current)
        mismatch |= {d for d, net in src_net.items() if d in current and current[d].total_amount != net}
    else:
        src = _source_totals(period.id)
        mismatch = set(src) ^ set(current)
        for driver_id, t in src.items():
            p = current.get(driver_id)
            if p and (p.total_amount != t["work"] + t["adj"] or p.total_quantity != t["qty"]):
                mismatch.add(driver_id)
    if period.needs_recalc or mismatch:
        raise Conflict("Bảng lương không khớp dữ liệu nguồn, cần tổng hợp lại", code="PAYROLL_MISMATCH",
                       extra={"driver_ids": sorted(mismatch)})

    db.session.execute(
        update(Attendance)
        .where(Attendance.period_id == period.id, Attendance.status == AttStatus.APPROVED)
        .values(status=AttStatus.LOCKED, version=Attendance.version + 1)
    )
    if period.mode == "TRIP":
        db.session.execute(update(Trip).where(Trip.period_id == period.id, Trip.status == TripStatus.APPROVED)
                           .values(status=TripStatus.LOCKED, version=Trip.version + 1))
        # Tạm ứng còn dư được trừ qua lương: ghi sổ công nợ để số dư về đúng
        for st in db.session.scalars(select(Settlement).where(Settlement.payroll_period_id == period.id)):
            if st.balance_after:
                db.session.add(LedgerEntry(driver_id=st.driver_id, entry_date=period.end_date - timedelta(days=1),
                                           kind="PAYROLL", amount=-st.balance_after, ref_type="SETTLEMENT",
                                           ref_id=st.id, created_by=user.id,
                                           description=f"Xử lý qua lương kỳ {period.code} ({st.code})"))
    db.session.execute(
        update(Payroll).where(Payroll.period_id == period.id, Payroll.is_current.is_(True)).values(is_final=True)
    )
    db.session.execute(
        update(HrPayslip).where(HrPayslip.period_id == period.id, HrPayslip.is_current.is_(True)).values(is_final=True)
    )
    total = sum((p.total_amount for p in current.values()), ZERO)
    period.status = PeriodStatus.CLOSED
    period.closed_by, period.closed_at = user.id, utcnow()
    period.version += 1
    audit("period.close", "payroll_period", period.id,
          after={"calc_run": period.calc_run, "drivers": len(current), "total": total})
    db.session.commit()
    return period


# ---------- queries ----------

def payroll_stmt(user: User, period_id: int | None = None, driver_id: int | None = None, current_only: bool = True):
    if not (has_perm(user, P.PAYROLL_VIEW) or has_perm(user, P.PAYROLL_OWN)):
        raise Forbidden("Không có quyền xem bảng lương")
    stmt = select(Payroll).order_by(Payroll.period_id.desc(), Payroll.driver_code)
    stmt = data_scope(user).apply(stmt, Payroll.driver_id)
    if current_only:
        stmt = stmt.where(Payroll.is_current.is_(True))
    if period_id:
        stmt = stmt.where(Payroll.period_id == period_id)
    if driver_id:
        stmt = stmt.where(Payroll.driver_id == driver_id)
    return stmt


def get_payroll(user: User, payroll_id: int) -> Payroll:
    if not (has_perm(user, P.PAYROLL_VIEW) or has_perm(user, P.PAYROLL_OWN)):
        raise Forbidden("Không có quyền xem bảng lương")
    p = db.session.get(Payroll, payroll_id)
    if p is None:
        raise NotFound("Không tìm thấy bảng lương")
    d = db.session.get(Driver, p.driver_id)
    if not data_scope(user).allows_driver(d):
        raise NotFound("Không tìm thấy bảng lương")  # T14
    return p


def driver_month_summary(driver_id: int, period: PayrollPeriod | None) -> dict:
    """Số liệu cá nhân cho mobile: tạm tính (mọi trạng thái) và đã duyệt."""
    if period is None:
        return {"period": None, "working_days": 0, "approved_amount": "0", "provisional_amount": "0",
                "pending_count": 0, "final": False}
    atts = db.session.scalars(
        select(Attendance).where(Attendance.driver_id == driver_id, Attendance.period_id == period.id)
    ).all()
    approved = sum((a.total_amount for a in atts if a.status in (AttStatus.APPROVED, AttStatus.LOCKED)), ZERO)
    provisional = sum((a.total_amount for a in atts), ZERO)
    from ..common.serializers import money, period_out

    return {
        "period": period_out(period),
        "working_days": len({a.work_date for a in atts}),
        "total_quantity": sum(a.total_quantity for a in atts),
        "approved_amount": money(approved),
        "provisional_amount": money(provisional),
        "pending_count": sum(1 for a in atts if a.status in AttStatus.PENDING),
        "returned_count": sum(1 for a in atts if a.status == AttStatus.RETURNED),
        "final": period.status == PeriodStatus.CLOSED,
        "currency": "VND",
    }


# ---------- adjustments (BR12) ----------

def create_adjustment(user: User, driver_id: int, source_period_id: int, target_period_id: int, amount,
                      reason: str) -> PayrollAdjustment:
    require_perm(user, P.ADJ_CREATE)
    if not db.session.get(Driver, driver_id):
        raise NotFound("Không tìm thấy tài xế")
    src = period_service.get_period(source_period_id)
    tgt = period_service.get_period(target_period_id)
    if src.status != PeriodStatus.CLOSED:
        raise Unprocessable("Chỉ điều chỉnh cho kỳ gốc đã chốt; kỳ chưa chốt hãy sửa công trực tiếp",
                            field_errors={"source_period_id": ["Kỳ chưa chốt"]})
    if tgt.status == PeriodStatus.CLOSED:
        raise Conflict("Kỳ áp dụng đã chốt", code="PERIOD_CLOSED")
    try:
        amt = Decimal(str(amount))
    except Exception as exc:
        raise Unprocessable("Số tiền không hợp lệ", field_errors={"amount": ["Không hợp lệ"]}) from exc
    if amt == 0:
        raise Unprocessable("Số tiền phải khác 0", field_errors={"amount": ["Khác 0"]})
    if not (reason or "").strip():
        raise Unprocessable("Bắt buộc nhập lý do", field_errors={"reason": ["Bắt buộc"]})
    adj = PayrollAdjustment(driver_id=driver_id, source_period_id=src.id, target_period_id=tgt.id, amount=amt,
                            reason=reason.strip(), status=AdjStatus.PENDING, created_by=user.id)
    db.session.add(adj)
    db.session.flush()
    audit("adjustment.create", "payroll_adjustment", adj.id,
          after={"driver_id": driver_id, "source": src.code, "target": tgt.code, "amount": amt})
    db.session.commit()
    return adj


def decide_adjustment(user: User, adj_id: int, approve: bool, note: str | None = None) -> PayrollAdjustment:
    require_perm(user, P.ADJ_APPROVE)
    adj = db.session.get(PayrollAdjustment, adj_id)
    if not adj:
        raise NotFound("Không tìm thấy khoản điều chỉnh")
    if current_app.config["REQUIRE_SEPARATE_ADJUSTMENT_APPROVER"] and adj.created_by == user.id:
        raise Forbidden("Người tạo không được tự duyệt khoản điều chỉnh")
    period = period_service.lock_period(adj.target_period_id, write=True)
    if adj.status != AdjStatus.PENDING:
        raise Conflict("Khoản điều chỉnh đã được xử lý", code="INVALID_STATE")
    if approve:
        period_service.mark_dirty(period, f"adjustment {adj.id}")
        if period.calc_run == 0:
            period.needs_recalc = False
    elif period.status == PeriodStatus.CLOSED:
        raise Conflict("Kỳ áp dụng đã chốt", code="PERIOD_CLOSED")
    adj.status = AdjStatus.APPROVED if approve else AdjStatus.REJECTED
    adj.decided_by, adj.decided_at, adj.decision_note = user.id, utcnow(), note
    audit("adjustment.approve" if approve else "adjustment.reject", "payroll_adjustment", adj.id,
          after={"status": adj.status, "note": note})
    db.session.commit()
    return adj


def adjustments_stmt(user: User, period_id: int | None = None, status: str | None = None):
    if not (has_perm(user, P.ADJ_CREATE) or has_perm(user, P.ADJ_APPROVE) or has_perm(user, P.PAYROLL_VIEW)):
        raise Forbidden("Không có quyền")
    stmt = select(PayrollAdjustment).order_by(PayrollAdjustment.id.desc())
    stmt = data_scope(user).apply(stmt, PayrollAdjustment.driver_id)
    if period_id:
        stmt = stmt.where(PayrollAdjustment.target_period_id == period_id)
    if status:
        stmt = stmt.where(PayrollAdjustment.status == status)
    return stmt
