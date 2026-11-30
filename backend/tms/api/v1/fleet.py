from datetime import date

from flask import jsonify, request
from pydantic import BaseModel, Field
from sqlalchemy import select

from ...common.errors import NotFound
from ...common.http import paginate, parse_body
from ...common.rbac import P, api_auth, current_user, data_scope, require_perm
from ...common.serializers import assignment_out, driver_out, vehicle_out
from ...models import Driver, Vehicle, VehicleAssignment
from ...services import fleet_service
from . import bp


class DriverCreate(BaseModel):
    driver_code: str = Field(min_length=1, max_length=30)
    full_name: str = Field(min_length=1, max_length=120)
    phone: str | None = Field(default=None, max_length=20)
    team_id: int | None = None
    user_id: int | None = None


class DriverUpdate(BaseModel):
    full_name: str | None = Field(default=None, max_length=120)
    phone: str | None = Field(default=None, max_length=20)
    team_id: int | None = None
    user_id: int | None = None
    status: str | None = None


class VehicleCreate(BaseModel):
    license_plate: str = Field(min_length=5, max_length=20)
    vehicle_type: str | None = Field(default=None, max_length=50)


class VehicleUpdate(BaseModel):
    license_plate: str | None = Field(default=None, max_length=20)
    vehicle_type: str | None = None
    status: str | None = None


class AssignmentCreate(BaseModel):
    driver_id: int
    vehicle_id: int
    valid_from: date
    valid_to: date | None = None
    note: str | None = Field(default=None, max_length=255)


class AssignmentEnd(BaseModel):
    valid_to: date


@bp.get("/drivers")
@api_auth()
def list_drivers():
    user = current_user()
    require_perm(user, P.MASTER_MANAGE, P.ATT_REVIEW, P.ATT_VIEW, P.PAYROLL_VIEW)
    stmt = data_scope(user).apply(select(Driver).order_by(Driver.driver_code), Driver.id)
    if request.args.get("q"):
        like = f"%{request.args['q']}%"
        stmt = stmt.where(Driver.driver_code.ilike(like) | Driver.full_name.ilike(like))
    if request.args.get("status"):
        stmt = stmt.where(Driver.status == request.args["status"])
    return jsonify(paginate(stmt, driver_out))


@bp.post("/drivers")
@api_auth(P.MASTER_MANAGE)
def create_driver():
    b = parse_body(DriverCreate)
    return jsonify(driver_out(fleet_service.create_driver(**b.model_dump()))), 201


@bp.get("/drivers/<int:driver_id>")
@api_auth()
def get_driver(driver_id):
    user = current_user()
    d = fleet_service.get_driver(driver_id)
    if not data_scope(user).allows_driver(d):
        raise NotFound("Không tìm thấy tài xế")
    return jsonify(driver_out(d))


@bp.patch("/drivers/<int:driver_id>")
@api_auth(P.MASTER_MANAGE)
def update_driver(driver_id):
    b = parse_body(DriverUpdate)
    return jsonify(driver_out(fleet_service.update_driver(driver_id, **b.model_dump(exclude_unset=True))))


@bp.get("/vehicles")
@api_auth()
def list_vehicles():
    stmt = select(Vehicle).order_by(Vehicle.license_plate)
    if request.args.get("q"):
        stmt = stmt.where(Vehicle.plate_normalized.ilike(f"%{fleet_service.normalize_plate(request.args['q'])}%"))
    if request.args.get("status"):
        stmt = stmt.where(Vehicle.status == request.args["status"])
    return jsonify(paginate(stmt, vehicle_out))


@bp.post("/vehicles")
@api_auth(P.MASTER_MANAGE)
def create_vehicle():
    b = parse_body(VehicleCreate)
    return jsonify(vehicle_out(fleet_service.create_vehicle(b.license_plate, b.vehicle_type))), 201


@bp.patch("/vehicles/<int:vehicle_id>")
@api_auth(P.MASTER_MANAGE)
def update_vehicle(vehicle_id):
    b = parse_body(VehicleUpdate)
    return jsonify(vehicle_out(fleet_service.update_vehicle(vehicle_id, **b.model_dump(exclude_unset=True))))


@bp.get("/assignments")
@api_auth(P.MASTER_MANAGE)
def list_assignments():
    stmt = select(VehicleAssignment).order_by(VehicleAssignment.driver_id, VehicleAssignment.valid_from.desc())
    if request.args.get("driver_id"):
        stmt = stmt.where(VehicleAssignment.driver_id == int(request.args["driver_id"]))
    return jsonify(paginate(stmt, assignment_out))


@bp.post("/assignments")
@api_auth(P.MASTER_MANAGE)
def create_assignment():
    b = parse_body(AssignmentCreate)
    return jsonify(assignment_out(fleet_service.create_assignment(**b.model_dump()))), 201


@bp.patch("/assignments/<int:assignment_id>")
@api_auth(P.MASTER_MANAGE)
def end_assignment(assignment_id):
    b = parse_body(AssignmentEnd)
    return jsonify(assignment_out(fleet_service.end_assignment(assignment_id, b.valid_to)))
