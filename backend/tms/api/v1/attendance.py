from datetime import date

from flask import jsonify, request
from pydantic import BaseModel, Field, StrictInt

from ...common.errors import Unprocessable
from ...common.http import paginate, parse_body
from ...common.idempotency import idempotent
from ...common.rbac import P, api_auth, current_user
from ...common.serializers import attendance_out, detail_out
from ...common.wording import field_label
from ...services import approval_service, attendance_service
from . import bp


class CheckInIn(BaseModel):
    vehicle_id: int | None = None
    reason: str | None = Field(default=None, max_length=255)
    note: str | None = Field(default=None, max_length=500)


class VehicleChangeIn(BaseModel):
    vehicle_id: int
    reason: str | None = Field(default=None, max_length=255)
    version: int | None = None


class DetailIn(BaseModel):
    work_type_id: int
    area_id: int
    quantity: StrictInt
    note: str | None = Field(default=None, max_length=255)
    # Không nhận unit_price/amount từ client (BR07)
    model_config = {"extra": "forbid"}


class DetailUpdate(BaseModel):
    work_type_id: int | None = None
    area_id: int | None = None
    quantity: StrictInt | None = None
    note: str | None = Field(default=None, max_length=255)
    model_config = {"extra": "forbid"}


class VersionIn(BaseModel):
    version: int | None = None


class ReasonIn(BaseModel):
    reason: str = Field(default="", max_length=500)
    version: int | None = None


def _int_arg(name):
    v = request.args.get(name)
    if v in (None, ""):
        return None
    try:
        return int(v)
    except ValueError as exc:
        raise Unprocessable(f"{name} không hợp lệ") from exc


def _date_arg(name):
    v = request.args.get(name)
    if not v:
        return None
    try:
        return date.fromisoformat(v)
    except ValueError as exc:
        raise Unprocessable(f"{field_label(name)}: ngày không hợp lệ") from exc


# ---------- Tài xế ----------

@bp.post("/attendances/check-in")
@api_auth(P.ATT_OWN)
@idempotent(required=True)
def check_in():
    b = parse_body(CheckInIn)
    att = attendance_service.check_in(current_user(), b.vehicle_id, b.reason, b.note)
    return jsonify(attendance_out(att)), 201


@bp.get("/attendances/today")
@api_auth(P.ATT_OWN)
def today():
    att = attendance_service.today(current_user())
    return jsonify({"attendance": attendance_out(att, with_history=True) if att else None})


@bp.get("/attendances/history")
@api_auth()
def history():
    user = current_user()
    month = request.args.get("month")  # YYYY-MM
    year = mon = None
    if month:
        try:
            year, mon = (int(x) for x in month.split("-"))
        except ValueError as exc:
            raise Unprocessable("Tháng không hợp lệ") from exc
    stmt = attendance_service.history_stmt(
        user, year=year, month=mon, status=request.args.get("status"), driver_id=_int_arg("driver_id"),
        date_from=_date_arg("date_from"), date_to=_date_arg("date_to"), period_id=_int_arg("period_id"),
    )
    return jsonify(paginate(stmt, lambda a: attendance_out(a, with_details=False)))


@bp.get("/attendances/<int:att_id>")
@api_auth()
def get_attendance(att_id):
    att = attendance_service.get_for_user(att_id, current_user())
    return jsonify(attendance_out(att, with_history=True))


@bp.patch("/attendances/<int:att_id>/vehicle")
@api_auth(P.ATT_OWN)
def change_vehicle(att_id):
    b = parse_body(VehicleChangeIn)
    att = attendance_service.change_vehicle(current_user(), att_id, b.vehicle_id, b.reason, b.version)
    return jsonify(attendance_out(att))


@bp.post("/attendances/<int:att_id>/details")
@api_auth(P.ATT_OWN)
@idempotent(required=False)
def add_detail(att_id):
    b = parse_body(DetailIn)
    d = attendance_service.add_detail(current_user(), att_id, b.work_type_id, b.area_id, b.quantity, b.note)
    out = detail_out(d)
    out["attendance_version"] = d.attendance.version
    out["attendance_total"] = attendance_out(d.attendance, with_details=False)["total_amount"]
    return jsonify(out), 201


@bp.patch("/details/<int:detail_id>")
@api_auth(P.ATT_OWN)
def update_detail(detail_id):
    b = parse_body(DetailUpdate)
    d = attendance_service.update_detail(current_user(), detail_id, **b.model_dump(exclude_unset=True))
    out = detail_out(d)
    out["attendance_version"] = d.attendance.version
    return jsonify(out)


@bp.delete("/details/<int:detail_id>")
@api_auth(P.ATT_OWN)
def delete_detail(detail_id):
    att = attendance_service.delete_detail(current_user(), detail_id)
    return jsonify(attendance_out(att))


@bp.post("/attendances/<int:att_id>/submit")
@api_auth(P.ATT_OWN)
@idempotent(required=False)
def submit(att_id):
    b = parse_body(VersionIn)
    return jsonify(attendance_out(attendance_service.submit(current_user(), att_id, b.version)))


# ---------- Quản lý ----------

@bp.get("/approvals/queue")
@api_auth(P.ATT_REVIEW, P.ATT_VIEW)
def approval_queue():
    stmt = approval_service.queue_stmt(
        current_user(), period_id=_int_arg("period_id"), driver_id=_int_arg("driver_id"),
        status=request.args.get("status", "SUBMITTED"), team_id=_int_arg("team_id"),
    )
    return jsonify(paginate(stmt, attendance_out))


@bp.post("/attendances/<int:att_id>/approve")
@api_auth()
def approve(att_id):
    b = parse_body(VersionIn)
    return jsonify(attendance_out(approval_service.approve(current_user(), att_id, b.version)))


@bp.post("/attendances/<int:att_id>/reject")
@api_auth()
def reject(att_id):
    b = parse_body(ReasonIn)
    return jsonify(attendance_out(approval_service.reject(current_user(), att_id, b.reason, b.version)))


@bp.post("/attendances/<int:att_id>/revoke")
@api_auth()
def revoke(att_id):
    b = parse_body(ReasonIn)
    return jsonify(attendance_out(approval_service.revoke(current_user(), att_id, b.reason)))


@bp.get("/payroll-periods/<int:period_id>/anomalies")
@api_auth(P.ATT_REVIEW, P.ATT_VIEW)
def anomalies(period_id):
    return jsonify(approval_service.anomalies(current_user(), period_id))
