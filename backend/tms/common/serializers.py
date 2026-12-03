from decimal import Decimal

from ..models import (
    Attendance,
    AttendanceApproval,
    AttendanceDetail,
    AttStatus,
    Driver,
    Payroll,
    PayrollAdjustment,
    PayrollDetail,
    PayrollPeriod,
    PeriodStatus,
    PricingRule,
    User,
    Vehicle,
    VehicleAssignment,
    WorkingArea,
    WorkType,
)
from .timeutil import to_local_iso


def money(v: Decimal | None):
    """Tiền trả về dạng chuỗi số nguyên VND để tránh lỗi float ở client."""
    if v is None:
        return None
    q = Decimal(v).quantize(Decimal("1")) if Decimal(v) == Decimal(v).to_integral() else Decimal(v)
    return str(q)


def d(v):
    return v.isoformat() if v else None


def user_out(u: User) -> dict:
    return {
        "id": u.id, "username": u.username, "full_name": u.full_name, "role": u.role,
        "status": u.status, "must_change_password": u.must_change_password,
        "team_ids": [s.team_id for s in u.scopes],
        "role_label": _role_label(u.role),
        "permissions": sorted(ROLE_PERMS_OF(u.role)),
        "tenant": _tenant(),
        "modules_off": sorted(_modules_off()),
        "dispatch_mode": _dispatch_mode(),
    }


def _dispatch_mode() -> str:
    from ..services import dispatch_service

    try:
        return "TRIP" if dispatch_service.trip_mode() else "SHIFT"
    except Exception:  # noqa: BLE001
        return "TRIP"


def _modules_off():
    from ..modules import disabled

    return disabled()


def _role_label(role: str) -> str:
    from ..models import Role

    return Role.LABELS.get(role, role)


def ROLE_PERMS_OF(role: str) -> set:  # noqa: N802
    from .rbac import role_perms

    return role_perms(role)


def _tenant() -> dict | None:
    from flask import current_app, has_app_context

    if not has_app_context() or not current_app.config.get("TENANT_CODE"):
        return None
    return {"tax_code": current_app.config["TENANT_CODE"], "name": current_app.config.get("TENANT_NAME")}


def driver_out(x: Driver) -> dict:
    return {
        "id": x.id, "driver_code": x.driver_code, "full_name": x.full_name, "phone": x.phone,
        "team_id": x.team_id, "status": x.status, "user_id": x.user_id,
    }


def vehicle_out(v: Vehicle) -> dict:
    return {"id": v.id, "license_plate": v.license_plate, "vehicle_type": v.vehicle_type, "status": v.status}


def assignment_out(a: VehicleAssignment) -> dict:
    return {
        "id": a.id, "driver_id": a.driver_id, "vehicle_id": a.vehicle_id,
        "license_plate": a.vehicle.license_plate if a.vehicle else None,
        "valid_from": d(a.valid_from), "valid_to": d(a.valid_to), "note": a.note,
    }


def work_type_out(w: WorkType) -> dict:
    return {"id": w.id, "code": w.code, "name": w.name, "unit": w.unit, "active": w.active}


def area_out(a: WorkingArea) -> dict:
    return {"id": a.id, "code": a.code, "name": a.name, "active": a.active}


def pricing_out(p: PricingRule) -> dict:
    return {
        "id": p.id, "work_type_id": p.work_type_id, "area_id": p.area_id, "price": money(p.price),
        "work_type_code": p.work_type.code if p.work_type else None,
        "area_code": p.area.code if p.area else None,
        "valid_from": d(p.valid_from), "valid_to": d(p.valid_to), "note": p.note, "currency": "VND",
    }


def detail_out(x: AttendanceDetail) -> dict:
    return {
        "id": x.id, "attendance_id": x.attendance_id, "work_type_id": x.work_type_id, "area_id": x.area_id,
        "work_type_code": x.work_type_code, "work_type_name": x.work_type_name, "unit": x.unit,
        "area_code": x.area_code, "area_name": x.area_name, "quantity": x.quantity,
        "pricing_rule_id": x.pricing_rule_id, "unit_price": money(x.unit_price), "amount": money(x.amount),
        "price_missing": x.price_missing, "currency": "VND", "note": x.note,
    }


def approval_out(a: AttendanceApproval) -> dict:
    return {
        "action": a.action, "from_status": a.from_status, "to_status": a.to_status, "reason": a.reason,
        "actor": a.actor.full_name if a.actor else None, "created_at": to_local_iso(a.created_at),
    }


def attendance_out(a: Attendance, with_details: bool = True, with_history: bool = False) -> dict:
    out = {
        "id": a.id, "driver_id": a.driver_id,
        "driver_code": a.driver.driver_code if a.driver else None,
        "driver_name": a.driver.full_name if a.driver else None,
        "period_id": a.period_id, "work_date": d(a.work_date), "checkin_at": to_local_iso(a.checkin_at),
        "status": a.status, "status_label": AttStatus.LABELS.get(a.status), "version": a.version,
        "default_plate": a.default_plate, "actual_plate": a.actual_plate,
        "actual_vehicle_id": a.actual_vehicle_id, "vehicle_changed": a.vehicle_changed,
        "vehicle_change_reason": a.vehicle_change_reason, "note": a.note,
        "submitted_at": to_local_iso(a.submitted_at), "decided_at": to_local_iso(a.decided_at),
        "return_reason": a.last_return_reason,
        "total_quantity": a.total_quantity, "total_amount": money(a.total_amount), "currency": "VND",
        "has_missing_price": any(x.price_missing for x in a.details),
    }
    if with_details:
        out["details"] = [detail_out(x) for x in a.details]
    if with_history:
        out["history"] = [approval_out(x) for x in a.approvals]
    return out


def period_out(p: PayrollPeriod) -> dict:
    return {
        "id": p.id, "code": p.code, "year": p.year, "month": p.month,
        "start_date": d(p.start_date), "end_date": d(p.end_date),
        "status": p.status, "status_label": PeriodStatus.LABELS.get(p.status), "version": p.version,
        "calc_run": p.calc_run, "needs_recalc": p.needs_recalc,
        "last_calculated_at": to_local_iso(p.last_calculated_at),
        "approved_at": to_local_iso(p.approved_at), "closed_at": to_local_iso(p.closed_at),
    }


def payroll_detail_out(x: PayrollDetail) -> dict:
    return {
        "source_detail_id": x.source_detail_id, "attendance_id": x.attendance_id, "work_date": d(x.work_date),
        "plate": x.plate, "work_type_code": x.work_type_code, "work_type_name": x.work_type_name,
        "unit": x.unit, "area_code": x.area_code, "area_name": x.area_name, "quantity": x.quantity,
        "unit_price": money(x.unit_price), "amount": money(x.amount),
    }


def payroll_out(p: Payroll, with_details: bool = False) -> dict:
    out = {
        "id": p.id, "period_id": p.period_id, "period_code": p.period.code if p.period else None,
        "driver_id": p.driver_id, "driver_code": p.driver_code, "driver_name": p.driver_name,
        "calc_run": p.calc_run, "is_current": p.is_current, "is_final": p.is_final,
        "working_days": p.working_days, "total_quantity": p.total_quantity,
        "work_amount": money(p.work_amount), "adjustment_amount": money(p.adjustment_amount),
        "total_amount": money(p.total_amount), "currency": "VND", "created_at": to_local_iso(p.created_at),
    }
    if with_details:
        out["details"] = [payroll_detail_out(x) for x in p.details]
    return out


def adjustment_out(a: PayrollAdjustment) -> dict:
    return {
        "id": a.id, "driver_id": a.driver_id, "driver_name": a.driver.full_name if a.driver else None,
        "source_period_id": a.source_period_id, "target_period_id": a.target_period_id,
        "source_period": a.source_period.code if a.source_period else None,
        "target_period": a.target_period.code if a.target_period else None,
        "amount": money(a.amount), "reason": a.reason, "status": a.status,
        "created_by": a.created_by, "decided_by": a.decided_by, "decided_at": to_local_iso(a.decided_at),
        "decision_note": a.decision_note,
    }
