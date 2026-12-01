"""Web Admin v0.3: Nhân sự (hồ sơ, bảng công, thưởng phạt, lương nhân viên, phiếu lương, BH, thuế TNCN),
Kế hoạch (dòng thời gian các mốc) và Công việc (giao việc, nhắc hạn)."""

import io
from datetime import date, timedelta
from decimal import Decimal

from flask import abort, flash, g, redirect, render_template, request, send_file, url_for
from sqlalchemy import select

from ..common.errors import NotFound
from ..common.rbac import P, has_perm
from ..common.timeutil import BUSINESS_TZ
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
    Payroll,
    PayrollPeriod,
    Task,
    TaskStatus,
)
from ..services import hr_service, plan_service, report_v2
from ..services import settings_service as cfg
from . import bp
from .support import a_int, f_int, f_str, page, paged


@bp.app_context_processor
def _hr_labels():
    return {"EmpStatus": EmpStatus, "ContractKind": ContractKind, "TaskStatus": TaskStatus,
            "HR_GROUPS": hr_service.GROUP_LABEL, "TASK_CAT": plan_service.CATEGORIES,
            "TASK_PRI": plan_service.PRIORITY, "TASK_REPEAT": plan_service.REPEAT}


def _periods():
    return db.session.scalars(select(PayrollPeriod).order_by(PayrollPeriod.start_date.desc())).all()


def _pick_period():
    pid = a_int("period_id") or f_int("period_id")
    periods = _periods()
    if pid:
        p = db.session.get(PayrollPeriod, pid)
    else:
        today = date.today()
        p = next((x for x in periods if x.start_date <= today < x.end_date), periods[0] if periods else None)
    return p, periods


# ================================================================== tổng quan nhân sự

@bp.route("/hr")
@page(P.HR_VIEW)
def hr_home():
    today = date.today()
    soon = today + timedelta(days=45)
    expiring = db.session.scalars(select(EmployeeContract).join(Employee).where(
        EmployeeContract.end_date.is_not(None), EmployeeContract.end_date <= soon,
        EmployeeContract.end_date >= today - timedelta(days=15), Employee.status.in_(EmpStatus.WORKING))
        .order_by(EmployeeContract.end_date)).all()
    probation = db.session.scalars(select(Employee).where(Employee.status == EmpStatus.PROBATION)
                                   .order_by(Employee.probation_end)).all()
    no_contract = [e for e in db.session.scalars(select(Employee).where(Employee.status.in_(EmpStatus.WORKING),
                                                                        Employee.driver_id.is_(None)))
                   if not hr_service.contract_on(e, today)]
    birthdays = [e for e in db.session.scalars(select(Employee).where(Employee.status.in_(EmpStatus.WORKING),
                                                                      Employee.dob.is_not(None)))
                 if e.dob.month == today.month]
    return render_template("admin/hr_home.html", counts=hr_service.headcount(), expiring=expiring,
                           probation=probation, no_contract=no_contract, birthdays=birthdays, today=today)


@bp.route("/hr/employees")
@page(P.HR_VIEW)
def hr_employees():
    return redirect(url_for("admin.res_list", name="employees", **request.args))


@bp.route("/hr/employees/<int:emp_id>")
@page(P.HR_VIEW)
def hr_employee(emp_id):
    e = db.session.get(Employee, emp_id)
    if not e:
        abort(404)
    contracts = db.session.scalars(select(EmployeeContract).where(EmployeeContract.employee_id == e.id)
                                   .order_by(EmployeeContract.start_date.desc())).all()
    deps = db.session.scalars(select(EmployeeDependant).where(EmployeeDependant.employee_id == e.id)).all()
    allws = db.session.scalars(select(EmployeeAllowance).where(EmployeeAllowance.employee_id == e.id)).all()
    slips = db.session.scalars(select(HrPayslip).where(HrPayslip.employee_id == e.id, HrPayslip.is_current.is_(True))
                               .order_by(HrPayslip.period_id.desc()).limit(12)).all()
    dslips = []
    if e.driver_id:
        dslips = db.session.scalars(select(Payroll).where(Payroll.driver_id == e.driver_id,
                                                          Payroll.is_current.is_(True))
                                    .order_by(Payroll.period_id.desc()).limit(12)).all()
    return render_template("admin/hr_employee.html", e=e, contracts=contracts, deps=deps, allws=allws, slips=slips,
                           dslips=dslips, current=hr_service.contract_on(e, date.today()), today=date.today())


# ================================================================== bảng công

@bp.route("/hr/timesheet", methods=["GET", "POST"])
@page(P.HR_VIEW)
def hr_timesheet():
    p, periods = _pick_period()
    if request.method == "POST":
        if not has_perm(g.user, P.HR_MANAGE):
            abort(403)
        n = 0
        for eid in request.form.getlist("employee_id"):
            data = {f: request.form.get(f"{f}_{eid}") for f in hr_service.TS_FIELDS}
            data["note"] = request.form.get(f"note_{eid}")
            if any(v not in (None, "") for k, v in data.items() if k != "note"):
                hr_service.save_timesheet(g.user, p.id, int(eid), data)
                n += 1
        db.session.commit()
        flash(f"Đã lưu bảng công {n} nhân viên", "success")
        return redirect(url_for("admin.hr_timesheet", period_id=p.id))
    rows = hr_service.timesheet_rows(p) if p else []
    return render_template("admin/hr_timesheet.html", p=p, periods=periods, rows=rows,
                           can_edit=has_perm(g.user, P.HR_MANAGE) and p and p.status != "CLOSED")


# ================================================================== thưởng / phạt nhân viên

@bp.route("/hr/pay-items", methods=["GET", "POST"])
@page(P.HR_VIEW, P.HR_PAYROLL, P.PAYITEM_APPROVE)
def hr_pay_items():
    p, periods = _pick_period()
    if request.method == "POST":
        act = request.form.get("action")
        if act == "create":
            hr_service.create_pay_item(g.user, f_int("employee_id", True), f_int("period_id", True),
                                       f_str("kind", True), f_str("amount", True), f_str("reason", True),
                                       request.form.get("taxable") == "on")
            flash("Đã thêm, chờ duyệt", "success")
        else:
            hr_service.decide_pay_item(g.user, f_int("id", True), act == "approve")
            flash("Đã xử lý", "success")
        return redirect(url_for("admin.hr_pay_items", period_id=f_int("period_id") or (p.id if p else None)))
    stmt = select(HrPayItem).order_by(HrPayItem.id.desc())
    if p:
        stmt = stmt.where(HrPayItem.period_id == p.id)
    emps = db.session.scalars(select(Employee).where(Employee.driver_id.is_(None),
                                                     Employee.status != EmpStatus.TERMINATED)
                              .order_by(Employee.code)).all()
    return render_template("admin/hr_pay_items.html", data=paged(stmt, 50), p=p, periods=periods, emps=emps)


# ================================================================== lương nhân viên

@bp.route("/hr/payroll", methods=["GET", "POST"])
@page(P.HR_PAYROLL, P.HR_VIEW)
def hr_payroll():
    p, periods = _pick_period()
    if request.method == "POST":
        res = hr_service.calculate(g.user, p.id)
        flash(f"Đã tính lần {res['run']}: {res['count']} phiếu lương, tổng thực nhận {res['total']:,.0f} đ", "success")
        for s in res["skipped"][:10]:
            flash("Bỏ qua " + s, "error")
        return redirect(url_for("admin.hr_payroll", period_id=p.id))
    slips = hr_service.payslips(p.id) if p else []
    tot = {k: sum((getattr(s, k) for s in slips), Decimal(0)) for k in
           ("gross", "employee_insurance", "employer_insurance", "pit", "net")}
    if p and request.args.get("export") == "xlsx":
        rows = [{"code": s.employee_code, "name": s.employee_name, "dept": s.department_name or "",
                 "days": float(s.work_days), "gross": float(s.gross), "ins": float(s.employee_insurance),
                 "co": float(s.employer_insurance), "taxable": float(s.taxable_income), "pit": float(s.pit),
                 "net": float(s.net), "warn": "; ".join(s.warnings or [])} for s in slips]
        data = report_v2.to_xlsx(rows, [("code", "Mã NV"), ("name", "Họ tên"), ("dept", "Phòng ban"),
                                         ("days", "Công"), ("gross", "Tổng thu nhập"), ("ins", "BH NLĐ"),
                                         ("co", "BH công ty"), ("taxable", "TN tính thuế"), ("pit", "Thuế TNCN"),
                                         ("net", "Thực nhận"), ("warn", "Cảnh báo")], f"Lương NV {p.code}")
        return send_file(io.BytesIO(data), download_name=f"luong-nhan-vien-{p.code}.xlsx", as_attachment=True)
    return render_template("admin/hr_payroll.html", p=p, periods=periods, slips=slips, tot=tot,
                           pit_on=cfg.get_decimal("payroll.pit_personal_deduction"))


@bp.route("/hr/payslips/<int:payslip_id>")
@page()
def hr_payslip(payslip_id):
    ps = hr_service.get_payslip(g.user, payslip_id)
    return render_template("admin/payslip.html", kind="hr", ps=ps, emp=ps.employee, period=ps.period,
                           lines=[ln for ln in ps.lines if ln.group != "EMPLOYER"],
                           employer=next((ln for ln in ps.lines if ln.group == "EMPLOYER"), None),
                           gross=ps.gross, net=ps.net, days=ps.work_days)


@bp.route("/hr/driver-payslips/<int:payroll_id>")
@page()
def hr_driver_payslip(payroll_id):
    pr = db.session.get(Payroll, payroll_id)
    if not pr:
        abort(404)
    from ..common.rbac import data_scope

    d = db.session.get(Driver, pr.driver_id)
    if not ((has_perm(g.user, P.PAYROLL_VIEW) or has_perm(g.user, P.HR_VIEW)) and data_scope(g.user).allows_driver(d)
            or d.user_id == g.user.id):
        abort(404)
    return render_template("admin/payslip.html", kind="driver", ps=pr, emp=hr_service.employee_of_driver(d.id),
                           driver=d, period=pr.period, lines=pr.lines, employer=None,
                           employer_amount=pr.employer_insurance, gross=pr.gross_amount or pr.total_amount,
                           net=pr.total_amount, days=pr.working_days)


@bp.route("/hr/insurance")
@page(P.HR_PAYROLL, P.HR_VIEW)
def hr_insurance():
    p, periods = _pick_period()
    rows = hr_service.insurance_report(p.id) if p else []
    order = ["BHXH", "BHYT", "BHTN", "TNLĐ", "KPCĐ", "CĐ", "BH"]
    keys_e = sorted({k for r in rows for k in r["emp"]}, key=lambda k: order.index(k) if k in order else 99)
    keys_c = sorted({k for r in rows for k in r["co"]}, key=lambda k: order.index(k) if k in order else 99)
    tot_e = sum((r["emp_total"] for r in rows), Decimal(0))
    tot_c = sum((r["co_total"] for r in rows), Decimal(0))
    if p and request.args.get("export") == "xlsx":
        out = [{"code": r["code"], "name": r["name"], "kind": r["kind"],
                "salary": float(r["salary"]) if r["salary"] else "",
                **{f"e_{k}": float(r["emp"].get(k, 0)) for k in keys_e}, "emp_total": float(r["emp_total"]),
                **{f"c_{k}": float(r["co"].get(k, 0)) for k in keys_c}, "co_total": float(r["co_total"])}
               for r in rows]
        cols = [("code", "Mã"), ("name", "Họ tên"), ("kind", "Loại"), ("salary", "Lương đóng BH"),
                *[(f"e_{k}", f"NLĐ {k}") for k in keys_e], ("emp_total", "NLĐ cộng"),
                *[(f"c_{k}", f"Cty {k}") for k in keys_c], ("co_total", "Công ty cộng")]
        return send_file(io.BytesIO(report_v2.to_xlsx(out, cols, f"BH {p.code}")),
                         download_name=f"bao-hiem-{p.code}.xlsx", as_attachment=True)
    return render_template("admin/hr_insurance.html", p=p, periods=periods, rows=rows, keys_e=keys_e,
                           keys_c=keys_c, tot_e=tot_e, tot_c=tot_c)


@bp.route("/hr/pit")
@page(P.HR_PAYROLL, P.HR_VIEW)
def hr_pit():
    p, periods = _pick_period()
    rows = hr_service.pit_report(p.id) if p else []
    tot = {k: sum((r[k] or 0 for r in rows), Decimal(0)) for k in ("gross", "insurance", "pit")}
    if p and request.args.get("export") == "xlsx":
        out = [{k: (float(v) if isinstance(v, Decimal) else (v or "")) for k, v in r.items()} for r in rows]
        cols = [("code", "Mã"), ("name", "Họ tên"), ("tax_code", "MST"), ("kind", "Loại"), ("gross", "Tổng thu nhập"),
                ("insurance", "BH bắt buộc"), ("taxable", "TN tính thuế"), ("pit", "Thuế đã khấu trừ")]
        return send_file(io.BytesIO(report_v2.to_xlsx(out, cols, f"TNCN {p.code}")),
                         download_name=f"thue-tncn-{p.code}.xlsx", as_attachment=True)
    return render_template("admin/hr_pit.html", p=p, periods=periods, rows=rows, tot=tot)


@bp.route("/me/payslips")
@page()
def my_payslips():
    return render_template("admin/my_payslips.html", data=hr_service.my_payslips(g.user))


# ================================================================== công việc & kế hoạch

@bp.route("/tasks", methods=["GET", "POST"])
@page()
def tasks():
    if request.method == "POST":
        act = request.form.get("action")
        tid = f_int("id")
        if act in ("DONE", "IN_PROGRESS", "CANCELLED"):
            plan_service.set_status(g.user, tid, act, f_str("note"))
            flash("Đã cập nhật", "success")
        else:
            data = {k: request.form.get(k) for k in ("title", "description", "category", "priority", "repeat",
                                                     "due_at", "start_at", "remind_minutes", "assignee_id")}
            plan_service.save_task(g.user, data, tid)
            flash("Đã lưu công việc", "success")
        return redirect(url_for("admin.tasks", scope=request.args.get("scope", "mine"),
                                status=request.args.get("status", "active")))
    scope = request.args.get("scope", "mine")
    status = request.args.get("status", "active")
    data = paged(plan_service.list_tasks(g.user, scope, None if status == "all" else status), 50)
    edit = db.session.get(Task, a_int("edit")) if a_int("edit") else None
    from ..common.timeutil import utcnow

    return render_template("admin/tasks.html", data=data, scope=scope, status=status, edit=edit,
                           users=plan_service.assignable_users(), now=utcnow(),
                           can_assign=has_perm(g.user, P.TASK_MANAGE), BUSINESS_TZ=BUSINESS_TZ)


@bp.route("/plan")
@page()
def plan():
    days = a_int("days")
    return render_template("admin/plan.html", t=plan_service.timeline(g.user, days))


_ = NotFound
