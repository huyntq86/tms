"""M17-06: bảng lương đầy đủ theo chuyến + ca (kỳ mode = TRIP).

Thực nhận = LCB x công thực tế / công chuẩn + tiền chuyến + phụ phí + phụ cấp + thưởng - phạt
            - BH người lao động - thuế TNCN - ứng lương - tạm ứng chi phí còn dư (giải trừ trừ lương) +/- điều chỉnh
"""

from collections import defaultdict
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import or_, select

from ..extensions import db
from ..models import (
    AdjStatus,
    Advance,
    AdvStatus,
    Driver,
    DriverAllowance,
    DriverShift,
    LeaveRequest,
    PayItem,
    Payroll,
    PayrollAdjustment,
    PayrollLine,
    PayrollPeriod,
    SalaryProfile,
    Settlement,
    ShiftStatus,
    Trip,
    TripLeg,
    TripPayLine,
    TripStatus,
)
from . import settings_service as cfg
from .hr_calc import _vn  # noqa: E402

ZERO = Decimal(0)
Q2 = Decimal("0.01")


def _profile(driver_id: int, day: date) -> SalaryProfile | None:
    return db.session.scalar(select(SalaryProfile).where(SalaryProfile.driver_id == driver_id,
                                                         SalaryProfile.valid_from <= day)
                             .order_by(SalaryProfile.valid_from.desc()).limit(1))


def _pit(taxable: Decimal) -> Decimal:
    from .hr_calc import pit_progressive

    return pit_progressive(taxable)


def _round(v: Decimal) -> Decimal:
    step = Decimal(int(cfg.get("payroll.rounding")) or 1)
    return (v / step).quantize(Decimal(1), rounding=ROUND_HALF_UP) * step


def candidate_driver_ids(period: PayrollPeriod) -> set[int]:
    ids = set(db.session.scalars(select(TripPayLine.driver_id).join(Trip).where(
        Trip.period_id == period.id, Trip.status.in_([TripStatus.APPROVED, TripStatus.LOCKED]))))
    ids |= set(db.session.scalars(select(DriverShift.driver_id).where(
        DriverShift.business_date >= period.start_date, DriverShift.business_date < period.end_date)))
    ids |= set(db.session.scalars(select(SalaryProfile.driver_id).join(Driver).where(
        Driver.status == "ACTIVE", SalaryProfile.valid_from < period.end_date)))
    ids |= set(db.session.scalars(select(PayItem.driver_id).where(PayItem.period_id == period.id,
                                                                  PayItem.status == "APPROVED")))
    ids |= set(db.session.scalars(select(PayrollAdjustment.driver_id).where(
        PayrollAdjustment.target_period_id == period.id, PayrollAdjustment.status == AdjStatus.APPROVED)))
    ids |= set(db.session.scalars(select(Advance.driver_id).where(Advance.deduct_period_id == period.id,
                                                                  Advance.status == AdvStatus.PAID)))
    ids |= set(db.session.scalars(select(Settlement.driver_id).where(Settlement.payroll_period_id == period.id)))
    return ids


def compute(period: PayrollPeriod, driver: Driver) -> tuple[list[dict], dict, list[str]]:
    lines: list[dict] = []
    warnings: list[str] = []

    def add(group, desc, amount, qty=None, ref_type=None, ref_id=None, data=None):
        lines.append({"group": group, "description": desc[:255], "amount": Decimal(amount).quantize(Q2),
                      "quantity": qty, "ref_type": ref_type, "ref_id": ref_id, "data": data})

    last_day = period.end_date - timedelta(days=1)
    prof = _profile(driver.id, last_day)

    # 1. Ngày công từ ca được công nhận + nghỉ có lương
    days = set(db.session.scalars(select(DriverShift.business_date).where(
        DriverShift.driver_id == driver.id, DriverShift.status.in_(ShiftStatus.COUNTED),
        DriverShift.business_date >= period.start_date, DriverShift.business_date < period.end_date)))
    review = db.session.scalar(select(DriverShift.id).where(
        DriverShift.driver_id == driver.id, DriverShift.status.in_([ShiftStatus.NEEDS_REVIEW, ShiftStatus.OPEN]),
        DriverShift.business_date >= period.start_date, DriverShift.business_date < period.end_date).limit(1))
    if review:
        warnings.append("Có ca chưa đóng / chờ duyệt, chưa được tính công")
    from . import dispatch_service

    if dispatch_service.trip_mode():
        # giao theo chuyến: ngày có hoàn thành chặng của chuyến cũng được tính công
        for done in db.session.scalars(select(TripLeg.done_at).join(Trip).where(
                TripLeg.driver_id == driver.id, TripLeg.done_at.isnot(None), Trip.status != TripStatus.CANCELLED,
                TripLeg.done_at >= _dt(period.start_date), TripLeg.done_at < _dt(period.end_date))):
            days.add(done.astimezone(_dt(period.start_date).tzinfo).date())
    leave_days = set()
    if cfg.get("payroll.count_paid_leave"):
        for lr in db.session.scalars(select(LeaveRequest).where(
                LeaveRequest.driver_id == driver.id, LeaveRequest.status == "APPROVED",
                LeaveRequest.leave_type == "PAID", LeaveRequest.date_from < period.end_date,
                LeaveRequest.date_to >= period.start_date)):
            d = max(lr.date_from, period.start_date)
            while d <= min(lr.date_to, last_day):
                if d not in days:
                    leave_days.add(d)
                d += timedelta(days=1)
    worked = len(days) + len(leave_days)

    if prof and prof.base_salary:
        std = Decimal(str(prof.standard_days or 26))
        ratio = Decimal(worked) / std
        if cfg.get("payroll.cap_base_at_standard"):
            ratio = min(ratio, Decimal(1))
        add("BASE", f"Lương cơ bản {_vn(prof.base_salary)} x {worked}/{std.normalize()} công",
            Decimal(prof.base_salary) * ratio, worked, "SALARY_PROFILE", prof.id,
            {"shift_days": len(days), "leave_days": len(leave_days)})
    elif not prof:
        warnings.append("Chưa có hồ sơ lương: không tính lương cơ bản / bảo hiểm")

    # 2. Tiền chuyến đã duyệt trong kỳ
    trip_lines = db.session.scalars(select(TripPayLine).join(Trip).where(
        TripPayLine.driver_id == driver.id, Trip.period_id == period.id,
        Trip.status.in_([TripStatus.APPROVED, TripStatus.LOCKED])).order_by(TripPayLine.trip_id, TripPayLine.id)).all()
    trip_ids = set()
    for pl in trip_lines:
        trip_ids.add(pl.trip_id)
        group = "SURCHARGE" if pl.kind == "SURCHARGE" else "TRIP"
        add(group, f"{pl.trip_id and db.session.get(Trip, pl.trip_id).code}: {pl.description}", pl.amount,
            pl.quantity, "TRIP_PAY_LINE", pl.id)

    # 3. Phụ cấp (tháng)
    non_taxable = ZERO
    for al in db.session.scalars(select(DriverAllowance).where(
            DriverAllowance.driver_id == driver.id, DriverAllowance.valid_from < period.end_date,
            or_(DriverAllowance.valid_to.is_(None), DriverAllowance.valid_to > period.start_date))):
        add("ALLOWANCE", al.allowance_type.name, al.amount, None, "ALLOWANCE", al.id)
        if not al.allowance_type.taxable:
            non_taxable += Decimal(al.amount)

    # 4. Thưởng / phạt đã duyệt
    for it in db.session.scalars(select(PayItem).where(PayItem.driver_id == driver.id, PayItem.period_id == period.id,
                                                       PayItem.status == "APPROVED")):
        add("ITEM", f"{ {'BONUS': 'Thưởng', 'PENALTY': 'Phạt', 'ADD': 'Cộng', 'DEDUCT': 'Trừ'}[it.kind]}: {it.reason}",
            it.signed_amount, None, "PAY_ITEM", it.id)
        if it.kind in ("BONUS", "ADD") and not it.taxable:
            non_taxable += Decimal(it.amount)

    gross = sum((ln["amount"] for ln in lines), ZERO)

    # 5. Bảo hiểm bắt buộc (NLĐ trừ lương; phần công ty đóng ghi nhận để báo cáo)
    from . import hr_calc, hr_service

    emp = hr_service.employee_of_driver(driver.id)
    # Ngày nghỉ không lương / ốm (không hưởng lương) theo đơn nghỉ đã duyệt
    unpaid = ZERO
    for lr in db.session.scalars(select(LeaveRequest).where(
            LeaveRequest.driver_id == driver.id, LeaveRequest.status == "APPROVED",
            LeaveRequest.leave_type.in_(["UNPAID", "SICK"]), LeaveRequest.date_from < period.end_date,
            LeaveRequest.date_to >= period.start_date)):
        unpaid += (min(lr.date_to, last_day) - max(lr.date_from, period.start_date)).days + 1
    ins = hr_calc.insurance(Decimal(prof.insurance_salary or 0) if prof else ZERO, unpaid_days=unpaid,
                            enabled=emp.insurance_enabled if emp else True)
    warnings.extend(ins.warnings)
    for k, v in ins.emp.items():
        add("INSURANCE", f"{k} người lao động ({_vn(ins.salary_bhtn if k == 'BHTN' else ins.salary)})", -v,
            data={"kind": k})
    employer_ins = ins.co_total

    # 6. Thuế TNCN
    if cfg.get("payroll.pit_enabled"):
        deps = max(prof.dependants if prof else 0, hr_service.dependant_count(emp, period) if emp else 0)
        method = hr_service.pit_method(emp, period) if emp else "PROGRESSIVE"
        res = hr_calc.pit(income=gross, exempt=non_taxable, insurance_deduct=ins.emp_insurance_only,
                          dependants=deps, method=method)
        if res.tax:
            add("TAX", f"Thuế TNCN – {res.note} (thu nhập tính thuế {_vn(res.taxable)})", -res.tax)

    # 7. Ứng lương đã chi
    if cfg.get("payroll.salary_advance_deduct"):
        for adv in db.session.scalars(select(Advance).where(Advance.driver_id == driver.id,
                                                            Advance.deduct_period_id == period.id,
                                                            Advance.status == AdvStatus.PAID)):
            add("ADVANCE", f"Ứng lương {adv.code}", -Decimal(adv.amount), None, "ADVANCE", adv.id)

    # 8. Tạm ứng chi phí: giải trừ chọn xử lý qua lương
    for st in db.session.scalars(select(Settlement).where(Settlement.driver_id == driver.id,
                                                          Settlement.payroll_period_id == period.id)):
        if st.balance_after:
            desc = (f"Tạm ứng còn dư sau giải trừ {st.code}" if st.balance_after > 0
                    else f"Công ty hoàn chi phí tài xế ứng trước ({st.code})")
            add("LEDGER", desc, -Decimal(st.balance_after), None, "SETTLEMENT", st.id)

    # 9. Điều chỉnh sau chốt kỳ trước
    for adj in db.session.scalars(select(PayrollAdjustment).where(
            PayrollAdjustment.driver_id == driver.id, PayrollAdjustment.target_period_id == period.id,
            PayrollAdjustment.status == AdjStatus.APPROVED)):
        add("ADJUST", f"Điều chỉnh kỳ {adj.source_period.code}: {adj.reason}", adj.amount, None, "ADJUSTMENT", adj.id)

    net_raw = sum((ln["amount"] for ln in lines), ZERO)
    net = _round(net_raw)
    if net != net_raw:
        add("ROUND", "Làm tròn", net - net_raw)
    if net < 0:
        warnings.append("Thực nhận âm: các khoản trừ lớn hơn thu nhập")
    deductions = -sum((ln["amount"] for ln in lines if ln["amount"] < 0 and ln["group"] not in ("ROUND",)), ZERO)
    summary = {"worked_days": worked, "trip_count": len(trip_ids), "gross": gross,
               "work_amount": sum((ln["amount"] for ln in lines if ln["group"] in ("TRIP", "SURCHARGE")), ZERO),
               "adjustment": sum((ln["amount"] for ln in lines if ln["group"] == "ADJUST"), ZERO),
               "deductions": deductions, "net": net, "employer_insurance": employer_ins}
    return lines, summary, warnings


def build_payroll(period: PayrollPeriod, driver: Driver, run: int, user_id: int) -> Payroll | None:
    lines, s, warnings = compute(period, driver)
    if not lines:
        return None
    p = Payroll(period_id=period.id, driver_id=driver.id, calc_run=run, is_current=True,
                working_days=s["worked_days"], total_quantity=s["trip_count"], trip_count=s["trip_count"],
                work_amount=s["work_amount"], adjustment_amount=s["adjustment"], gross_amount=s["gross"],
                deduction_amount=s["deductions"], total_amount=s["net"], warnings=warnings or None,
                employer_insurance=s["employer_insurance"],
                driver_code=driver.driver_code, driver_name=driver.full_name, created_by=user_id)
    for i, ln in enumerate(lines, 1):
        p.lines.append(PayrollLine(seq=i, **ln))
    return p


def source_totals(period: PayrollPeriod) -> dict[int, Decimal]:
    out = {}
    for did in candidate_driver_ids(period):
        d = db.session.get(Driver, did)
        lines, s, _ = compute(period, d)
        if lines:
            out[did] = s["net"]
    return out


def pending(period: PayrollPeriod) -> dict:
    trips = defaultdict(int)
    for st in db.session.scalars(select(Trip.status).where(
            Trip.status == TripStatus.COMPLETED, Trip.completed_at >= _dt(period.start_date),
            Trip.completed_at < _dt(period.end_date))):
        trips[st] += 1
    shifts = len(db.session.scalars(select(DriverShift.id).where(
        DriverShift.status.in_([ShiftStatus.NEEDS_REVIEW, ShiftStatus.OPEN]),
        DriverShift.business_date >= period.start_date, DriverShift.business_date < period.end_date)).all())
    items = len(db.session.scalars(select(PayItem.id).where(PayItem.period_id == period.id,
                                                             PayItem.status == "PENDING")).all())
    return {"trips_unapproved": trips.get(TripStatus.COMPLETED, 0), "shifts_unreviewed": shifts,
            "pay_items_pending": items}


def _dt(d: date):
    from datetime import datetime

    from ..common.timeutil import BUSINESS_TZ

    return datetime.combine(d, datetime.min.time(), tzinfo=BUSINESS_TZ)
