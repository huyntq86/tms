"""v0.3 API: nhân sự, phiếu lương, công việc, kế hoạch."""

from flask import jsonify, request
from sqlalchemy import select

from ...common.errors import NotFound
from ...common.http import paginate
from ...common.rbac import P, api_auth, current_user
from ...common.serializers import money
from ...common.timeutil import to_local_iso
from ...extensions import db
from ...models import Employee, HrPayslip, Task
from ...services import hr_service, plan_service
from . import bp


def employee_out(e: Employee) -> dict:
    return {"id": e.id, "code": e.code, "full_name": e.full_name, "status": e.status,
            "department": e.department.name if e.department else None,
            "position": e.position.name if e.position else None, "phone": e.phone, "email": e.email,
            "hire_date": e.hire_date.isoformat() if e.hire_date else None,
            "probation_end": e.probation_end.isoformat() if e.probation_end else None,
            "termination_date": e.termination_date.isoformat() if e.termination_date else None,
            "driver_id": e.driver_id, "user_id": e.user_id, "tax_code": e.tax_code,
            "social_insurance_no": e.social_insurance_no}


def payslip_out(ps: HrPayslip, lines: bool = False) -> dict:
    out = {"id": ps.id, "kind": "EMPLOYEE", "period_id": ps.period_id, "period_code": ps.period.code,
           "employee_id": ps.employee_id, "employee_code": ps.employee_code, "employee_name": ps.employee_name,
           "work_days": float(ps.work_days), "gross": money(ps.gross), "insurance_salary": money(ps.insurance_salary),
           "employee_insurance": money(ps.employee_insurance), "employer_insurance": money(ps.employer_insurance),
           "taxable_income": money(ps.taxable_income), "pit": money(ps.pit), "net": money(ps.net),
           "is_final": ps.is_final, "calc_run": ps.calc_run, "warnings": ps.warnings or []}
    if lines:
        out["lines"] = [{"seq": ln.seq, "group": ln.group, "group_label": hr_service.GROUP_LABEL.get(ln.group, ln.group),
                         "description": ln.description, "quantity": float(ln.quantity) if ln.quantity is not None
                         else None, "amount": money(ln.amount), "data": ln.data} for ln in ps.lines]
    return out


def task_out(t: Task) -> dict:
    return {"id": t.id, "title": t.title, "description": t.description, "category": t.category,
            "priority": t.priority, "status": t.status, "due_at": to_local_iso(t.due_at),
            "start_at": to_local_iso(t.start_at), "remind_minutes": t.remind_minutes,
            "repeat": t.repeat, "assignee_id": t.assignee_id,
            "assignee_name": t.assignee.full_name if t.assignee else None, "created_by": t.created_by,
            "done_at": to_local_iso(t.done_at), "result_note": t.result_note}


# ------------------------------------------------------------------ nhân sự

@bp.get("/hr/employees")
@api_auth(P.HR_VIEW)
def hr_employees():
    stmt = select(Employee).order_by(Employee.code)
    if request.args.get("status"):
        stmt = stmt.where(Employee.status == request.args["status"])
    if request.args.get("q"):
        stmt = stmt.where(Employee.full_name.ilike(f"%{request.args['q']}%"))
    return jsonify(paginate(stmt, employee_out))


@bp.put("/hr/timesheets/<int:period_id>/<int:employee_id>")
@api_auth(P.HR_MANAGE)
def hr_timesheet(period_id, employee_id):
    ts = hr_service.save_timesheet(current_user(), period_id, employee_id, request.get_json(silent=True) or {})
    db.session.commit()
    return jsonify({"id": ts.id, **{f: float(getattr(ts, f)) for f in hr_service.TS_FIELDS}, "note": ts.note})


@bp.post("/hr/pay-items")
@api_auth(P.HR_PAYROLL, P.HR_MANAGE)
def hr_pay_item_create():
    b = request.get_json(silent=True) or {}
    it = hr_service.create_pay_item(current_user(), int(b.get("employee_id") or 0), int(b.get("period_id") or 0),
                                    b.get("kind", ""), b.get("amount", 0), b.get("reason", ""),
                                    bool(b.get("taxable", True)))
    return jsonify({"id": it.id, "status": it.status}), 201


@bp.post("/hr/pay-items/<int:item_id>/<action>")
@api_auth()
def hr_pay_item_decide(item_id, action):
    if action not in ("approve", "reject"):
        raise NotFound("Không tìm thấy")
    it = hr_service.decide_pay_item(current_user(), item_id, action == "approve")
    return jsonify({"id": it.id, "status": it.status})


@bp.post("/hr/payroll/<int:period_id>/calculate")
@api_auth(P.HR_PAYROLL)
def hr_calculate(period_id):
    r = hr_service.calculate(current_user(), period_id)
    return jsonify({**r, "total": money(r["total"])})


@bp.get("/hr/payroll/<int:period_id>")
@api_auth(P.HR_PAYROLL, P.HR_VIEW)
def hr_payroll(period_id):
    return jsonify({"items": [payslip_out(p) for p in hr_service.payslips(period_id)]})


@bp.get("/hr/payslips/<int:payslip_id>")
@api_auth()
def hr_payslip(payslip_id):
    return jsonify(payslip_out(hr_service.get_payslip(current_user(), payslip_id), lines=True))


@bp.get("/hr/reports/insurance/<int:period_id>")
@api_auth(P.HR_PAYROLL, P.HR_VIEW)
def hr_insurance(period_id):
    rows = hr_service.insurance_report(period_id)
    conv = lambda d: {k: money(v) for k, v in d.items()}  # noqa: E731
    return jsonify({"items": [{**r, "salary": money(r["salary"]), "emp": conv(r["emp"]), "co": conv(r["co"]),
                               "emp_total": money(r["emp_total"]), "co_total": money(r["co_total"])} for r in rows]})


@bp.get("/me/payslips-all")
@api_auth()
def my_payslips_v3():
    d = hr_service.my_payslips(current_user())
    items = [payslip_out(p) for p in d["hr"]]
    items += [{"id": p.id, "kind": "DRIVER", "period_id": p.period_id, "period_code": p.period.code,
               "gross": money(p.gross_amount or p.total_amount), "net": money(p.total_amount),
               "employer_insurance": money(p.employer_insurance), "is_final": p.is_final} for p in d["driver"]]
    return jsonify({"items": items})


# ------------------------------------------------------------------ công việc & kế hoạch

@bp.get("/tasks")
@api_auth()
def tasks_list():
    return jsonify(paginate(plan_service.list_tasks(current_user(), request.args.get("scope", "mine"),
                                                    request.args.get("status", "active")), task_out))


@bp.post("/tasks")
@api_auth()
def tasks_create():
    return jsonify(task_out(plan_service.save_task(current_user(), request.get_json(silent=True) or {}))), 201


@bp.patch("/tasks/<int:task_id>")
@api_auth()
def tasks_update(task_id):
    return jsonify(task_out(plan_service.save_task(current_user(), request.get_json(silent=True) or {}, task_id)))


@bp.post("/tasks/<int:task_id>/status")
@api_auth()
def tasks_status(task_id):
    b = request.get_json(silent=True) or {}
    return jsonify(task_out(plan_service.set_status(current_user(), task_id, b.get("status", ""), b.get("note"))))


@bp.get("/plan")
@api_auth()
def plan_timeline():
    t = plan_service.timeline(current_user(), int(request.args["days"]) if request.args.get("days") else None)

    def item(i):
        return {"day": i["day"].isoformat(), "time": i["time"], "kind": i["kind"], "title": i["title"],
                "link": i["link"], "overdue": i["overdue"], "who": i["who"]}

    return jsonify({"horizon_days": t["horizon"], "overdue": [item(i) for i in t["overdue"]],
                    "days": [{"day": d.isoformat(), "items": [item(i) for i in xs]} for d, xs in t["days"]]})

