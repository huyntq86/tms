from decimal import Decimal

from flask import Response, jsonify, request
from pydantic import BaseModel, Field
from sqlalchemy import select

from ...common.http import paginate, parse_body
from ...common.rbac import P, api_auth, current_driver, current_user
from ...common.serializers import adjustment_out, money, payroll_out, period_out
from ...common.timeutil import business_date
from ...extensions import db
from ...models import Payroll, PayrollPeriod
from ...services import payroll_service, period_service, report_service
from . import bp


class PeriodIn(BaseModel):
    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)


class VersionIn(BaseModel):
    version: int | None = None


class AdjustmentIn(BaseModel):
    driver_id: int
    source_period_id: int
    target_period_id: int
    amount: Decimal = Field(max_digits=15, decimal_places=2)
    reason: str = Field(min_length=1, max_length=500)


class DecisionIn(BaseModel):
    note: str | None = Field(default=None, max_length=500)


@bp.get("/payroll-periods")
@api_auth(P.PERIOD_VIEW)
def list_periods():
    stmt = select(PayrollPeriod).order_by(PayrollPeriod.year.desc(), PayrollPeriod.month.desc())
    if request.args.get("status"):
        stmt = stmt.where(PayrollPeriod.status == request.args["status"])
    return jsonify(paginate(stmt, period_out))


@bp.post("/payroll-periods")
@api_auth(P.PERIOD_MANAGE)
def create_period():
    b = parse_body(PeriodIn)
    return jsonify(period_out(period_service.create_period(b.year, b.month))), 201


@bp.get("/payroll-periods/<int:period_id>")
@api_auth(P.PERIOD_VIEW)
def get_period(period_id):
    p = period_service.get_period(period_id)
    out = period_out(p)
    out["pending"] = payroll_service.pending_summary(p.id)
    rows = db.session.scalars(select(Payroll).where(Payroll.period_id == p.id, Payroll.is_current.is_(True))).all()
    out["summary"] = {
        "drivers": len(rows),
        "total_quantity": sum(r.total_quantity for r in rows),
        "total_amount": money(sum((r.total_amount for r in rows), Decimal(0))),
    }
    return jsonify(out)


@bp.post("/payroll-periods/<int:period_id>/calculate")
@api_auth(P.PERIOD_MANAGE)
def calculate(period_id):
    res = payroll_service.calculate(current_user(), period_id)
    res["total_amount"] = money(res["total_amount"])
    res["period"] = period_out(period_service.get_period(period_id))
    return jsonify(res)


@bp.post("/payroll-periods/<int:period_id>/approve")
@api_auth(P.PERIOD_APPROVE)
def approve_period(period_id):
    b = parse_body(VersionIn)
    return jsonify(period_out(payroll_service.approve_period(current_user(), period_id, b.version)))


@bp.post("/payroll-periods/<int:period_id>/close")
@api_auth(P.PERIOD_CLOSE)
def close_period(period_id):
    b = parse_body(VersionIn)
    return jsonify(period_out(payroll_service.close_period(current_user(), period_id, b.version)))


@bp.get("/payroll-periods/<int:period_id>/export")
@api_auth(P.REPORT_EXPORT)
def export_period(period_id):
    data, filename = report_service.export_period_xlsx(current_user(), period_id)
    return Response(
        data,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@bp.get("/payrolls")
@api_auth(P.PAYROLL_VIEW)
def list_payrolls():
    stmt = payroll_service.payroll_stmt(
        current_user(),
        period_id=int(request.args["period_id"]) if request.args.get("period_id") else None,
        driver_id=int(request.args["driver_id"]) if request.args.get("driver_id") else None,
        current_only=request.args.get("all_runs") not in ("1", "true"),
    )
    return jsonify(paginate(stmt, payroll_out))


@bp.get("/payrolls/me")
@api_auth(P.PAYROLL_OWN)
def my_payrolls():
    stmt = payroll_service.payroll_stmt(current_user())
    return jsonify(paginate(stmt, payroll_out))


@bp.get("/payrolls/me/summary")
@api_auth(P.PAYROLL_OWN)
def my_summary():
    """Trang chủ mobile: công tháng tạm tính và đã duyệt. ?month=YYYY-MM (mặc định tháng hiện tại)."""
    user = current_user()
    driver = current_driver(user)
    if request.args.get("month"):
        y, m = (int(x) for x in request.args["month"].split("-"))
    else:
        today = business_date()
        y, m = today.year, today.month
    period = period_service.find_period(y, m)
    out = payroll_service.driver_month_summary(driver.id, period)
    if period:
        p = db.session.scalar(select(Payroll).where(Payroll.period_id == period.id, Payroll.driver_id == driver.id,
                                                    Payroll.is_current.is_(True)))
        out["payroll"] = payroll_out(p) if p else None
    return jsonify(out)


@bp.get("/payrolls/<int:payroll_id>")
@api_auth()
def get_payroll(payroll_id):
    return jsonify(payroll_out(payroll_service.get_payroll(current_user(), payroll_id), with_details=True))


@bp.get("/payroll-adjustments")
@api_auth()
def list_adjustments():
    stmt = payroll_service.adjustments_stmt(
        current_user(),
        period_id=int(request.args["period_id"]) if request.args.get("period_id") else None,
        status=request.args.get("status"),
    )
    return jsonify(paginate(stmt, adjustment_out))


@bp.post("/payroll-adjustments")
@api_auth(P.ADJ_CREATE)
def create_adjustment():
    b = parse_body(AdjustmentIn)
    return jsonify(adjustment_out(payroll_service.create_adjustment(current_user(), **b.model_dump()))), 201


@bp.post("/payroll-adjustments/<int:adj_id>/approve")
@api_auth(P.ADJ_APPROVE)
def approve_adjustment(adj_id):
    b = parse_body(DecisionIn)
    return jsonify(adjustment_out(payroll_service.decide_adjustment(current_user(), adj_id, True, b.note)))


@bp.post("/payroll-adjustments/<int:adj_id>/reject")
@api_auth(P.ADJ_APPROVE)
def reject_adjustment(adj_id):
    b = parse_body(DecisionIn)
    return jsonify(adjustment_out(payroll_service.decide_adjustment(current_user(), adj_id, False, b.note)))
