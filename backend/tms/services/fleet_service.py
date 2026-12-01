"""M02: tài xế, xe, phân bổ xe mặc định theo thời gian."""

import re
from datetime import date

from sqlalchemy import and_, or_, select
from sqlalchemy.exc import IntegrityError

from ..common.audit import audit, snapshot
from ..common.errors import Conflict, NotFound, Unprocessable
from ..extensions import db
from ..models import Attendance, Driver, DriverStatus, Role, Team, User, Vehicle, VehicleAssignment

DRIVER_FIELDS = ["driver_code", "full_name", "phone", "team_id", "status", "user_id"]
VEHICLE_FIELDS = ["license_plate", "plate_normalized", "vehicle_type", "status"]


def normalize_plate(raw: str) -> str:
    """'51C-123.45' / '51c 12345' -> '51C12345'"""
    return re.sub(r"[^A-Z0-9]", "", (raw or "").upper())


# ---------- Driver ----------

def get_driver(driver_id: int) -> Driver:
    d = db.session.get(Driver, driver_id)
    if not d:
        raise NotFound("Không tìm thấy tài xế")
    return d


def _validate_driver_refs(team_id, user_id, driver_id=None):
    if team_id is not None and not db.session.get(Team, team_id):
        raise Unprocessable("Đội không tồn tại", field_errors={"team_id": ["Không tồn tại"]})
    if user_id is not None:
        u = db.session.get(User, user_id)
        if not u or u.role != Role.DRIVER:
            raise Unprocessable("Tài khoản liên kết phải có vai trò Tài xế", field_errors={"user_id": ["Không hợp lệ"]})
        other = db.session.scalar(select(Driver).where(Driver.user_id == user_id, Driver.id != (driver_id or 0)))
        if other:
            raise Conflict("Tài khoản đã liên kết với tài xế khác", field_errors={"user_id": ["Đã liên kết"]})


EXTRA_FIELDS = ("id_number", "bank_name", "bank_account", "bank_holder")


def create_driver(driver_code: str, full_name: str, phone: str | None = None, team_id: int | None = None,
                  user_id: int | None = None, **extra) -> Driver:
    _validate_driver_refs(team_id, user_id)
    d = Driver(driver_code=driver_code.strip().upper(), full_name=full_name.strip(), phone=phone,
               team_id=team_id, user_id=user_id, status=DriverStatus.ACTIVE,
               **{k: extra[k] for k in EXTRA_FIELDS if k in extra})
    db.session.add(d)
    try:
        db.session.flush()
    except IntegrityError as exc:
        db.session.rollback()
        raise Conflict("Mã tài xế đã tồn tại", field_errors={"driver_code": ["Đã tồn tại"]}) from exc
    from . import hr_service

    hr_service.sync_from_driver(d)
    audit("driver.create", "driver", d.id, after=snapshot(d, DRIVER_FIELDS))
    db.session.commit()
    return d


def update_driver(driver_id: int, **fields) -> Driver:
    d = get_driver(driver_id)
    before = snapshot(d, DRIVER_FIELDS)
    if "team_id" in fields or "user_id" in fields:
        _validate_driver_refs(fields.get("team_id", d.team_id), fields.get("user_id", d.user_id), d.id)
    if "status" in fields and fields["status"] not in (DriverStatus.ACTIVE, DriverStatus.INACTIVE):
        raise Unprocessable("Trạng thái không hợp lệ")
    for k in ("full_name", "phone", "team_id", "user_id", "status", *EXTRA_FIELDS):
        if k in fields:
            setattr(d, k, fields[k])
    # driver_code không cho đổi để giữ truy vết lịch sử
    from . import hr_service

    db.session.flush()
    hr_service.sync_from_driver(d)
    audit("driver.update", "driver", d.id, before=before, after=snapshot(d, DRIVER_FIELDS))
    db.session.commit()
    return d


# ---------- Vehicle ----------

def get_vehicle(vehicle_id: int) -> Vehicle:
    v = db.session.get(Vehicle, vehicle_id)
    if not v:
        raise NotFound("Không tìm thấy xe")
    return v


def create_vehicle(license_plate: str, vehicle_type: str | None = None) -> Vehicle:
    norm = normalize_plate(license_plate)
    if len(norm) < 5:
        raise Unprocessable("Biển số không hợp lệ", field_errors={"license_plate": ["Không hợp lệ"]})
    v = Vehicle(license_plate=license_plate.strip().upper(), plate_normalized=norm, vehicle_type=vehicle_type)
    db.session.add(v)
    try:
        db.session.flush()
    except IntegrityError as exc:
        db.session.rollback()
        raise Conflict("Biển số đã tồn tại", field_errors={"license_plate": ["Trùng biển số chuẩn hóa"]}) from exc
    audit("vehicle.create", "vehicle", v.id, after=snapshot(v, VEHICLE_FIELDS))
    db.session.commit()
    return v


def update_vehicle(vehicle_id: int, **fields) -> Vehicle:
    v = get_vehicle(vehicle_id)
    before = snapshot(v, VEHICLE_FIELDS)
    if "license_plate" in fields and fields["license_plate"]:
        v.license_plate = fields["license_plate"].strip().upper()
        v.plate_normalized = normalize_plate(v.license_plate)
    for k in ("vehicle_type", "status"):
        if k in fields:
            setattr(v, k, fields[k])
    try:
        db.session.flush()
    except IntegrityError as exc:
        db.session.rollback()
        raise Conflict("Biển số đã tồn tại", field_errors={"license_plate": ["Trùng biển số chuẩn hóa"]}) from exc
    audit("vehicle.update", "vehicle", v.id, before=before, after=snapshot(v, VEHICLE_FIELDS))
    db.session.commit()
    return v


def find_vehicle_by_plate(plate: str) -> Vehicle | None:
    return db.session.scalar(select(Vehicle).where(Vehicle.plate_normalized == normalize_plate(plate)))


# ---------- Assignment ----------

def _overlap_clause(model, start: date, end: date | None):
    """[start,end) giao với [model.valid_from, model.valid_to)."""
    conds = [or_(model.valid_to.is_(None), model.valid_to > start)]
    if end is not None:
        conds.append(model.valid_from < end)
    return and_(*conds)


def create_assignment(driver_id: int, vehicle_id: int, valid_from: date, valid_to: date | None = None,
                      note: str | None = None) -> VehicleAssignment:
    # Khóa tài xế để tuần tự hóa thay đổi phân bổ
    driver = db.session.execute(
        select(Driver).where(Driver.id == driver_id).with_for_update()
    ).scalar_one_or_none()
    if not driver:
        raise NotFound("Không tìm thấy tài xế")
    get_vehicle(vehicle_id)
    if valid_to is not None and valid_to <= valid_from:
        raise Unprocessable("Ngày kết thúc phải sau ngày bắt đầu", field_errors={"valid_to": ["Không hợp lệ"]})

    # Tự đóng phân bổ đang mở (không có ngày kết thúc) bắt đầu trước ngày mới
    open_prev = db.session.scalar(
        select(VehicleAssignment).where(
            VehicleAssignment.driver_id == driver_id,
            VehicleAssignment.valid_to.is_(None),
            VehicleAssignment.valid_from < valid_from,
        )
    )
    if open_prev:
        open_prev.valid_to = valid_from
        audit("assignment.auto_close", "vehicle_assignment", open_prev.id, after={"valid_to": valid_from})

    clash = db.session.scalar(
        select(VehicleAssignment).where(
            VehicleAssignment.driver_id == driver_id, _overlap_clause(VehicleAssignment, valid_from, valid_to)
        )
    )
    if clash:
        raise Conflict("Khoảng thời gian trùng với phân bổ xe mặc định khác của tài xế",
                       code="ASSIGNMENT_OVERLAP", extra={"conflict_id": clash.id})
    a = VehicleAssignment(driver_id=driver_id, vehicle_id=vehicle_id, valid_from=valid_from, valid_to=valid_to,
                          note=note)
    db.session.add(a)
    try:
        db.session.flush()
    except IntegrityError as exc:  # exclusion constraint PostgreSQL
        db.session.rollback()
        raise Conflict("Khoảng thời gian trùng với phân bổ khác", code="ASSIGNMENT_OVERLAP") from exc
    audit("assignment.create", "vehicle_assignment", a.id,
          after=snapshot(a, ["driver_id", "vehicle_id", "valid_from", "valid_to"]))
    db.session.commit()
    return a


def end_assignment(assignment_id: int, valid_to: date) -> VehicleAssignment:
    a = db.session.get(VehicleAssignment, assignment_id)
    if not a:
        raise NotFound("Không tìm thấy phân bổ")
    if valid_to <= a.valid_from:
        raise Unprocessable("Ngày kết thúc phải sau ngày bắt đầu")
    before = snapshot(a, ["valid_to"])
    a.valid_to = valid_to
    audit("assignment.end", "vehicle_assignment", a.id, before=before, after=snapshot(a, ["valid_to"]))
    db.session.commit()
    return a


def default_vehicle(driver_id: int, day: date) -> Vehicle | None:
    a = db.session.scalar(
        select(VehicleAssignment).where(
            VehicleAssignment.driver_id == driver_id,
            VehicleAssignment.valid_from <= day,
            or_(VehicleAssignment.valid_to.is_(None), VehicleAssignment.valid_to > day),
        )
    )
    return a.vehicle if a else None


def driver_has_history(driver_id: int) -> bool:
    return db.session.scalar(select(Attendance.id).where(Attendance.driver_id == driver_id).limit(1)) is not None
