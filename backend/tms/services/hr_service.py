"""v0.3 – Nghiệp vụ nhân sự: hồ sơ, hợp đồng, bảng công, thưởng/phạt, tính lương nhân viên, báo cáo BH & thuế."""

from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, or_, select, update

from ..common.audit import audit
from ..common.errors import Conflict, Forbidden, NotFound, Unprocessable
from ..common.rbac import P, has_perm, require_perm
from ..common.timeutil import utcnow
from ..extensions import db
from ..models import (
    ContractKind,
    Driver,
    Employee,
    EmployeeAllowance,
    EmployeeContract,
    EmployeeDependant,
    EmpStatus,
    HrPayItem,
    HrPayslip,
    HrPayslipLine,
    Payroll,
    PayrollPeriod,
    PeriodStatus,
    Role,
    Timesheet,
    User,
)
from . import hr_calc, notify_service
from . import settings_service as cfg
from .hr_calc import _vn  # noqa: E402

ZERO = Decimal(0)
ITEM_LABEL = {"BONUS": "Thưởng", "PENALTY": "Phạt", "ADD": "Cộng", "DEDUCT": "Trừ"}
GROUP_LABEL = {"BASE": "Lương theo ngày công", "OT": "Làm thêm giờ", "ALLOWANCE": "Phụ cấp",
               "ITEM": "Thưởng / phạt", "INSURANCE": "Bảo hiểm NLĐ", "TAX": "Thuế TNCN", "ROUND": "Làm tròn",
               "TRIP": "Tiền chuyến", "SURCHARGE": "Phụ phí chuyến", "ADVANCE": "Ứng lương", "LEDGER": "Công nợ",
               "ADJUST": "Điều chỉnh"}


# ------------------------------------------------------------------ hồ sơ

def employee_of_driver(driver_id: int) -> Employee | None:
    return db.session.scalar(select(Employee).where(Employee.driver_id == driver_id))


def employee_of_user(user_id: int) -> Employee | None:
    emp = db.session.scalar(select(Employee).where(Employee.user_id == user_id))
    if emp:
        return emp
    d = db.session.scalar(select(Driver).where(Driver.user_id == user_id))
    return employee_of_driver(d.id) if d else None


def sync_from_driver(d: Driver) -> Employee:
    """Mỗi tài xế có một hồ sơ nhân sự; thông tin cơ bản đồng bộ từ hồ sơ tài xế."""
    emp = employee_of_driver(d.id)
    if emp is None:
        code = d.driver_code
        if db.session.scalar(select(Employee.id).where(Employee.code == code)):
            code = f"TX-{d.driver_code}"
        emp = Employee(code=code, full_name=d.full_name, driver_id=d.id, status=EmpStatus.ACTIVE)
        db.session.add(emp)
    emp.full_name, emp.phone = d.full_name, d.phone or emp.phone
    emp.id_number = d.id_number or emp.id_number
    emp.bank_name, emp.bank_account = d.bank_name or emp.bank_name, d.bank_account or emp.bank_account
    emp.bank_holder = d.bank_holder or emp.bank_holder
    if d.user_id and not db.session.scalar(select(Employee.id).where(Employee.user_id == d.user_id,
                                                                     Employee.id != (emp.id or 0))):
        emp.user_id = d.user_id
    if d.status == "INACTIVE" and emp.status in EmpStatus.WORKING:
        emp.status = EmpStatus.LEAVE
    elif d.status == "ACTIVE" and emp.status == EmpStatus.LEAVE:
        emp.status = EmpStatus.ACTIVE
    db.session.flush()
    return emp


def employee_hook(obj: Employee, is_update: bool, changed: set[str]):
    if obj.termination_date and obj.hire_date and obj.termination_date < obj.hire_date:
        raise Unprocessable("Ngày nghỉ việc phải sau ngày vào làm")
    if obj.termination_date and obj.termination_date <= date.today() and obj.status != EmpStatus.TERMINATED:
        obj.status = EmpStatus.TERMINATED
    if obj.probation_end and obj.hire_date and obj.probation_end < obj.hire_date:
        raise Unprocessable("Ngày hết thử việc phải sau ngày vào làm")
    if obj.user_id and db.session.scalar(select(Employee.id).where(Employee.user_id == obj.user_id,
                                                                   Employee.id != (obj.id or 0))):
        raise Conflict("Tài khoản đã gắn với nhân viên khác", field_errors={"user_id": ["Đã dùng"]})
    if obj.driver_id and db.session.scalar(select(Employee.id).where(Employee.driver_id == obj.driver_id,
                                                                     Employee.id != (obj.id or 0))):
        raise Conflict("Tài xế đã có hồ sơ nhân sự khác", field_errors={"driver_id": ["Đã dùng"]})


def contract_hook(obj: EmployeeContract, is_update: bool, changed: set[str]):
    if obj.end_date and obj.end_date < obj.start_date:
        raise Unprocessable("Ngày kết thúc phải sau ngày bắt đầu", field_errors={"end_date": ["Không hợp lệ"]})
    if obj.kind == ContractKind.INDEFINITE:
        obj.end_date = None
    elif obj.kind in (ContractKind.FIXED, ContractKind.PROBATION) and not obj.end_date:
        raise Unprocessable("Hợp đồng có thời hạn / thử việc cần ngày kết thúc", field_errors={"end_date": ["Bắt buộc"]})
    # Không cho hai hợp đồng chồng thời gian
    far = date(9999, 12, 31)
    clash = db.session.scalar(select(EmployeeContract).where(
        EmployeeContract.employee_id == obj.employee_id, EmployeeContract.id != (obj.id or 0),
        EmployeeContract.start_date <= (obj.end_date or far),
        or_(EmployeeContract.end_date.is_(None), EmployeeContract.end_date >= obj.start_date)))
    if clash:
        raise Conflict(f"Trùng thời gian với hợp đồng {clash.number or '#' + str(clash.id)}; "
                       "hãy cho hợp đồng cũ kết thúc trước ngày bắt đầu hợp đồng mới")
    emp = db.session.get(Employee, obj.employee_id)
    if emp and obj.kind == ContractKind.PROBATION and not emp.probation_end:
        emp.probation_end = obj.end_date
    if emp and not emp.hire_date:
        emp.hire_date = obj.start_date
    if emp and obj.kind in (ContractKind.FIXED, ContractKind.INDEFINITE) and emp.status == EmpStatus.PROBATION \
            and obj.start_date <= date.today():
        emp.status = EmpStatus.ACTIVE


def dependant_hook(obj: EmployeeDependant, is_update: bool, changed: set[str]):
    if obj.valid_to and obj.valid_to < obj.valid_from:
        raise Unprocessable("Ngày kết thúc phải sau ngày bắt đầu")


def contract_on(emp: Employee, day: date) -> EmployeeContract | None:
    return db.session.scalar(select(EmployeeContract).where(
        EmployeeContract.employee_id == emp.id, EmployeeContract.start_date <= day,
        or_(EmployeeContract.end_date.is_(None), EmployeeContract.end_date >= day))
        .order_by(EmployeeContract.start_date.desc()).limit(1))


def contract_in_period(emp: Employee, period: PayrollPeriod) -> EmployeeContract | None:
    """Hợp đồng có hiệu lực muộn nhất trong kỳ."""
    return db.session.scalar(select(EmployeeContract).where(
        EmployeeContract.employee_id == emp.id, EmployeeContract.start_date < period.end_date,
        or_(EmployeeContract.end_date.is_(None), EmployeeContract.end_date >= period.start_date))
        .order_by(EmployeeContract.start_date.desc()).limit(1))


def dependant_count(emp: Employee | None, period: PayrollPeriod) -> int:
    if not emp:
        return 0
    last = period.end_date - timedelta(days=1)
    return db.session.scalar(select(func.count()).where(
        EmployeeDependant.employee_id == emp.id, EmployeeDependant.valid_from <= last,
        or_(EmployeeDependant.valid_to.is_(None), EmployeeDependant.valid_to >= period.start_date))) or 0


def pit_method(emp: Employee | None, period: PayrollPeriod) -> str:
    if emp is None:
        return "PROGRESSIVE"
    if not emp.pit_resident:
        return "NON_RESIDENT"
    c = contract_in_period(emp, period)
    if c is None:
        return "PROGRESSIVE"
    if c.kind in (ContractKind.SERVICE, ContractKind.PROBATION):
        return "FLAT"
    if c.kind == ContractKind.FIXED and c.end_date and (c.end_date - c.start_date).days < 89:
        return "FLAT"
    return "PROGRESSIVE"


# ------------------------------------------------------------------ bảng công

def _period(period_id: int) -> PayrollPeriod:
    p = db.session.get(PayrollPeriod, period_id)
    if not p:
        raise NotFound("Kỳ lương không tồn tại")
    return p


def _open(p: PayrollPeriod):
    if p.status == PeriodStatus.CLOSED:
        raise Conflict("Kỳ đã chốt, không sửa được", code="PERIOD_CLOSED")


def office_employees(period: PayrollPeriod) -> list[Employee]:
    """Nhân viên khối văn phòng tính lương trong kỳ (không gồm tài xế – tài xế tính ở bảng lương chuyến)."""
    return db.session.scalars(select(Employee).where(
        Employee.driver_id.is_(None),
        or_(Employee.hire_date.is_(None), Employee.hire_date < period.end_date),
        or_(Employee.termination_date.is_(None), Employee.termination_date >= period.start_date),
        or_(Employee.status != EmpStatus.TERMINATED, Employee.termination_date >= period.start_date))
        .order_by(Employee.code)).all()


def timesheet_rows(period: PayrollPeriod) -> list[dict]:
    have = {t.employee_id: t for t in db.session.scalars(select(Timesheet).where(Timesheet.period_id == period.id))}
    out = []
    for e in office_employees(period):
        c = contract_in_period(e, period)
        std = Decimal(str(c.standard_days)) if c and c.standard_days else cfg.get_decimal("hr.standard_days")
        out.append({"employee": e, "ts": have.get(e.id), "standard": std, "contract": c})
    return out


TS_FIELDS = ("work_days", "paid_leave_days", "unpaid_leave_days", "ot_normal_hours", "ot_weekend_hours",
             "ot_holiday_hours")


def save_timesheet(user: User, period_id: int, employee_id: int, data: dict) -> Timesheet:
    require_perm(user, P.HR_MANAGE)
    p = _period(period_id)
    _open(p)
    if not db.session.get(Employee, employee_id):
        raise NotFound("Nhân viên không tồn tại")
    ts = db.session.scalar(select(Timesheet).where(Timesheet.period_id == p.id, Timesheet.employee_id == employee_id))
    if ts is None:
        ts = Timesheet(period_id=p.id, employee_id=employee_id)
        db.session.add(ts)
    days_in = (p.end_date - p.start_date).days
    for f in TS_FIELDS:
        if f in data and data[f] not in (None, ""):
            try:
                v = Decimal(str(data[f]).replace(",", "."))
            except Exception as exc:  # noqa: BLE001
                raise Unprocessable(f"{f}: không phải số") from exc
            if v < 0 or (f.endswith("_days") and v > days_in) or (f.endswith("_hours") and v > 300):
                raise Unprocessable(f"{f}: giá trị ngoài phạm vi")
            setattr(ts, f, v)
    if "note" in data:
        ts.note = (data["note"] or "")[:255] or None
    total = Decimal(ts.work_days or 0) + Decimal(ts.paid_leave_days or 0) + Decimal(ts.unpaid_leave_days or 0)
    if total > days_in:
        raise Unprocessable(f"Tổng ngày công + nghỉ ({total.normalize()}) vượt số ngày của kỳ ({days_in})")
    ts.updated_by = user.id
    db.session.flush()
    audit("timesheet.save", "timesheet", ts.id, after={f: str(getattr(ts, f)) for f in TS_FIELDS})
    return ts


# ------------------------------------------------------------------ thưởng / phạt nhân viên

def create_pay_item(user: User, employee_id: int, period_id: int, kind: str, amount, reason: str,
                    taxable: bool = True) -> HrPayItem:
    require_perm(user, P.HR_PAYROLL, P.HR_MANAGE)
    p = _period(period_id)
    _open(p)
    if kind not in ITEM_LABEL:
        raise Unprocessable("Loại khoản không hợp lệ")
    try:
        amount = Decimal(str(amount).replace(",", ""))
    except Exception as exc:  # noqa: BLE001
        raise Unprocessable("Số tiền không hợp lệ") from exc
    if amount <= 0 or not (reason or "").strip():
        raise Unprocessable("Số tiền phải > 0 và có lý do")
    if not db.session.get(Employee, employee_id):
        raise NotFound("Nhân viên không tồn tại")
    it = HrPayItem(employee_id=employee_id, period_id=p.id, kind=kind, amount=amount, reason=reason.strip(),
                   taxable=taxable, created_by=user.id)
    db.session.add(it)
    db.session.flush()
    notify_service.notify(notify_service.role_users(Role.CLOSER), "hr.payitem", "Khoản thưởng/phạt nhân viên chờ duyệt",
                          f"{ITEM_LABEL[kind]} {_vn(amount)}: {reason}", "/admin/hr/pay-items")
    audit("hr_payitem.create", "hr_pay_item", it.id, after={"kind": kind, "amount": str(amount)})
    db.session.commit()
    return it


def decide_pay_item(user: User, item_id: int, approve: bool) -> HrPayItem:
    if not (has_perm(user, P.PAYITEM_APPROVE) or user.role in (Role.ACCOUNTANT, Role.ADMIN)):
        raise Forbidden("Bạn không có quyền duyệt")
    it = db.session.get(HrPayItem, item_id)
    if not it:
        raise NotFound("Không tìm thấy")
    if it.status != "PENDING":
        raise Conflict("Khoản này đã xử lý")
    if it.created_by == user.id:
        raise Forbidden("Không tự duyệt khoản do mình tạo")
    _open(_period(it.period_id))
    it.status = "APPROVED" if approve else "REJECTED"
    it.decided_by, it.decided_at = user.id, utcnow()
    audit("hr_payitem.decide", "hr_pay_item", it.id, after={"status": it.status})
    db.session.commit()
    return it


# ------------------------------------------------------------------ tính lương nhân viên

def _round(v: Decimal) -> Decimal:
    step = Decimal(int(cfg.get("payroll.rounding")) or 1)
    return (v / step).quantize(Decimal(1), rounding=ROUND_HALF_UP) * step


def compute(period: PayrollPeriod, emp: Employee) -> tuple[list[dict], dict, list[str]]:
    lines: list[dict] = []
    warnings: list[str] = []

    def add(group, desc, amount, qty=None, data=None):
        lines.append({"group": group, "description": desc[:255], "amount": Decimal(amount).quantize(Decimal("0.01")),
                      "quantity": qty, "data": data})

    c = contract_in_period(emp, period)
    if c is None:
        return [], {}, ["Không có hợp đồng hiệu lực trong kỳ"]
    std = Decimal(str(c.standard_days)) if c.standard_days else cfg.get_decimal("hr.standard_days")
    ts = db.session.scalar(select(Timesheet).where(Timesheet.period_id == period.id, Timesheet.employee_id == emp.id))
    if ts is None:
        if cfg.get("hr.full_month_without_timesheet"):
            warnings.append("Chưa nhập bảng công: tạm tính đủ công chuẩn")
            work, paid, unpaid, ot = std, ZERO, ZERO, (ZERO, ZERO, ZERO)
        else:
            warnings.append("Chưa nhập bảng công: không tính lương ngày công")
            work, paid, unpaid, ot = ZERO, ZERO, ZERO, (ZERO, ZERO, ZERO)
    else:
        work, paid, unpaid = Decimal(ts.work_days), Decimal(ts.paid_leave_days), Decimal(ts.unpaid_leave_days)
        ot = (Decimal(ts.ot_normal_hours), Decimal(ts.ot_weekend_hours), Decimal(ts.ot_holiday_hours))
    # Hợp đồng bắt đầu / kết thúc giữa kỳ: chỉ cảnh báo, công do HR nhập theo thực tế
    if c.start_date > period.start_date or (c.end_date and c.end_date < period.end_date - timedelta(days=1)):
        warnings.append("Hợp đồng bắt đầu / kết thúc giữa kỳ: kiểm tra ngày công")
    base = Decimal(c.base_salary or 0)
    paid_days = work + paid
    ratio = min(paid_days / std, Decimal(1)) if std else ZERO
    if base:
        add("BASE", f"Lương {ContractKind.LABELS.get(c.kind, c.kind).lower()} {_vn(base)} x "
                    f"{paid_days.normalize()}/{std.normalize()} công", hr_calc._r(base * ratio), paid_days,
            {"work_days": str(work), "paid_leave": str(paid), "unpaid": str(unpaid)})
    else:
        warnings.append("Hợp đồng chưa có lương cơ bản")
    hourly = base / std / cfg.get_decimal("hr.hours_per_day") if base and std else ZERO
    ot_total, ot_exempt, ot_rows = hr_calc.ot_pay(hourly, *ot)
    for desc, hours, amount in ot_rows:
        add("OT", desc, amount, hours)

    exempt = ot_exempt
    last = period.end_date - timedelta(days=1)
    for al in db.session.scalars(select(EmployeeAllowance).where(
            EmployeeAllowance.employee_id == emp.id, EmployeeAllowance.valid_from <= last,
            or_(EmployeeAllowance.valid_to.is_(None), EmployeeAllowance.valid_to > period.start_date))):
        amt = hr_calc._r(Decimal(al.amount) * (ratio if cfg.get("hr.prorate_allowances") else 1))
        add("ALLOWANCE", al.allowance_type.name, amt)
        if not al.allowance_type.taxable:
            exempt += amt

    for it in db.session.scalars(select(HrPayItem).where(HrPayItem.employee_id == emp.id,
                                                         HrPayItem.period_id == period.id,
                                                         HrPayItem.status == "APPROVED")):
        add("ITEM", f"{ITEM_LABEL[it.kind]}: {it.reason}", it.signed_amount)
        if it.kind in ("BONUS", "ADD") and not it.taxable:
            exempt += Decimal(it.amount)
    pending = db.session.scalar(select(func.count()).where(HrPayItem.employee_id == emp.id,
                                                           HrPayItem.period_id == period.id,
                                                           HrPayItem.status == "PENDING"))
    if pending:
        warnings.append(f"Có {pending} khoản thưởng/phạt chờ duyệt chưa được tính")

    gross = sum((ln["amount"] for ln in lines), ZERO)

    ins_on = emp.insurance_enabled and c.kind not in (ContractKind.SERVICE, ContractKind.PROBATION)
    ins = hr_calc.insurance(Decimal(c.insurance_salary or 0) or base, unpaid_days=unpaid, enabled=ins_on)
    warnings.extend(ins.warnings)
    for k, v in ins.emp.items():
        add("INSURANCE", f"{k} người lao động ({_vn(ins.salary_bhtn if k == 'BHTN' else ins.salary)})", -v,
            data={"kind": k})

    deps = dependant_count(emp, period)
    method = pit_method(emp, period)
    tax = hr_calc.pit(income=gross, exempt=exempt, insurance_deduct=ins.emp_insurance_only, dependants=deps,
                      method=method)
    if tax.method == "PROGRESSIVE" and cfg.get_decimal("payroll.pit_personal_deduction") == 0:
        warnings.append("Giảm trừ gia cảnh bản thân đang = 0: kiểm tra Cấu hình > Bảo hiểm & thuế")
    if tax.tax:
        add("TAX", f"Thuế TNCN – {tax.note} (thu nhập tính thuế {_vn(tax.taxable)})", -tax.tax,
            data={"method": tax.method})

    net_raw = sum((ln["amount"] for ln in lines), ZERO)
    net = _round(net_raw)
    if net != net_raw:
        add("ROUND", "Làm tròn", net - net_raw)
    if net < 0:
        warnings.append("Thực nhận âm")
    summary = {"work_days": paid_days, "gross": gross, "insurance_salary": ins.salary,
               "employee_insurance": ins.emp_total, "employer_insurance": ins.co_total,
               "employer_detail": ins.co, "taxable": tax.taxable, "pit": tax.tax, "net": net,
               "pit_method": tax.method, "dependants": deps}
    return lines, summary, warnings


def calculate(user: User, period_id: int) -> dict:
    require_perm(user, P.HR_PAYROLL)
    p = _period(period_id)
    _open(p)
    run = (db.session.scalar(select(func.max(HrPayslip.calc_run)).where(HrPayslip.period_id == p.id)) or 0) + 1
    db.session.execute(update(HrPayslip).where(HrPayslip.period_id == p.id, HrPayslip.is_current.is_(True))
                       .values(is_current=False))
    n, skipped, total = 0, [], ZERO
    for emp in office_employees(p):
        lines, s, warnings = compute(p, emp)
        if not lines:
            skipped.append(f"{emp.code} {emp.full_name}: {'; '.join(warnings)}")
            continue
        ps = HrPayslip(period_id=p.id, employee_id=emp.id, calc_run=run, is_current=True,
                       work_days=s["work_days"], gross=s["gross"], insurance_salary=s["insurance_salary"],
                       employee_insurance=s["employee_insurance"], employer_insurance=s["employer_insurance"],
                       taxable_income=s["taxable"], pit=s["pit"], net=s["net"], warnings=warnings or None,
                       employee_code=emp.code, employee_name=emp.full_name,
                       department_name=emp.department.name if emp.department else None, created_by=user.id)
        for i, ln in enumerate(lines, 1):
            ps.lines.append(HrPayslipLine(seq=i, **ln))
        ps.lines.append(HrPayslipLine(seq=len(lines) + 1, group="EMPLOYER", description="Công ty đóng BH (không trừ lương)",
                                      amount=s["employer_insurance"], data={k: str(v) for k, v in
                                                                            s["employer_detail"].items()}))
        db.session.add(ps)
        n += 1
        total += s["net"]
    audit("hr_payroll.calculate", "payroll_period", p.id, after={"run": run, "count": n, "total": str(total)})
    db.session.commit()
    return {"run": run, "count": n, "total": total, "skipped": skipped}


def payslips(period_id: int) -> list[HrPayslip]:
    return db.session.scalars(select(HrPayslip).where(HrPayslip.period_id == period_id,
                                                      HrPayslip.is_current.is_(True))
                              .order_by(HrPayslip.employee_code)).all()


def get_payslip(user: User, payslip_id: int) -> HrPayslip:
    ps = db.session.get(HrPayslip, payslip_id)
    if not ps:
        raise NotFound("Không tìm thấy phiếu lương")
    if has_perm(user, P.HR_PAYROLL) or has_perm(user, P.HR_VIEW):
        return ps
    emp = employee_of_user(user.id)
    if emp and emp.id == ps.employee_id and ps.is_current:
        return ps
    raise NotFound("Không tìm thấy phiếu lương")


def my_payslips(user: User) -> dict:
    """Phiếu lương của chính người dùng: nhân viên văn phòng (HR) hoặc tài xế (bảng lương chuyến)."""
    emp = employee_of_user(user.id)
    hr = []
    if emp:
        hr = db.session.scalars(select(HrPayslip).where(HrPayslip.employee_id == emp.id,
                                                        HrPayslip.is_current.is_(True))
                                .order_by(HrPayslip.period_id.desc())).all()
    drv = []
    d = db.session.scalar(select(Driver).where(Driver.user_id == user.id))
    if d:
        drv = db.session.scalars(select(Payroll).where(Payroll.driver_id == d.id, Payroll.is_current.is_(True))
                                 .order_by(Payroll.period_id.desc())).all()
    return {"employee": emp, "hr": hr, "driver": drv}


# ------------------------------------------------------------------ báo cáo

def insurance_report(period_id: int) -> list[dict]:
    """Bảo hiểm phải nộp trong kỳ: nhân viên (phiếu lương HR) + tài xế (bảng lương chuyến)."""
    rows = []
    for ps in payslips(period_id):
        emp_parts = {ln.data["kind"]: ln.amount for ln in ps.lines if ln.group == "INSURANCE" and ln.data}
        co = next((ln.data for ln in ps.lines if ln.group == "EMPLOYER"), None) or {}
        rows.append({"code": ps.employee_code, "name": ps.employee_name, "kind": "Nhân viên",
                     "salary": ps.insurance_salary, "emp": {k: -v for k, v in emp_parts.items()},
                     "emp_total": ps.employee_insurance, "co": {k: Decimal(v) for k, v in co.items()},
                     "co_total": ps.employer_insurance})
    for pr in db.session.scalars(select(Payroll).where(Payroll.period_id == period_id, Payroll.is_current.is_(True))
                                 .order_by(Payroll.driver_code)):
        parts = {(ln.data or {}).get("kind", "BH"): -ln.amount for ln in pr.lines if ln.group == "INSURANCE"}
        if not parts and not pr.employer_insurance:
            continue
        rows.append({"code": pr.driver_code, "name": pr.driver_name, "kind": "Tài xế", "salary": None,
                     "emp": parts, "emp_total": sum(parts.values(), ZERO), "co": {},
                     "co_total": pr.employer_insurance or ZERO})
    return rows


def pit_report(period_id: int) -> list[dict]:
    rows = []
    for ps in payslips(period_id):
        emp = ps.employee
        rows.append({"code": ps.employee_code, "name": ps.employee_name, "tax_code": emp.tax_code,
                     "kind": "Nhân viên", "gross": ps.gross, "insurance": ps.employee_insurance,
                     "taxable": ps.taxable_income, "pit": ps.pit})
    for pr in db.session.scalars(select(Payroll).where(Payroll.period_id == period_id, Payroll.is_current.is_(True))
                                 .order_by(Payroll.driver_code)):
        tax = -sum((ln.amount for ln in pr.lines if ln.group == "TAX"), ZERO)
        ins = -sum((ln.amount for ln in pr.lines if ln.group == "INSURANCE"), ZERO)
        emp = employee_of_driver(pr.driver_id)
        rows.append({"code": pr.driver_code, "name": pr.driver_name, "tax_code": emp.tax_code if emp else None,
                     "kind": "Tài xế", "gross": pr.gross_amount or pr.total_amount, "insurance": ins,
                     "taxable": None, "pit": tax})
    return rows


def headcount() -> dict:
    rows = db.session.execute(select(Employee.status, func.count()).group_by(Employee.status)).all()
    return {s: n for s, n in rows}
