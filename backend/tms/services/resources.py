"""CRUD khai báo cho các danh mục v0.2 – dùng chung cho REST API và Web Admin."""

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError

from ..common.audit import audit, snapshot
from ..common.errors import Conflict, Forbidden, NotFound, Unprocessable
from ..common.rbac import P, has_perm
from ..common.serializers import money
from ..common.wording import parse_money_text
from ..extensions import db
from ..models import (
    AllowanceType,
    Customer,
    DocType,
    Document,
    Driver,
    DriverAllowance,
    ExpenseCategory,
    Location,
    LocKind,
    Maintenance,
    Partner,
    RateBasis,
    RateUnit,
    SalaryProfile,
    ShippingLine,
    SurchargeKind,
    SurchargeRule,
    Trailer,
    TripPayLine,
    TripRate,
    User,
    Vehicle,
    WorkingArea,
)
from ..models.hr import (
    ContractKind,
    Department,
    Employee,
    EmployeeAllowance,
    EmployeeContract,
    EmployeeDependant,
    EmpStatus,
    Position,
)


@dataclass
class F:
    name: str
    label: str
    kind: str = "str"  # str, text, int, float, decimal, money (tiền, nhập có dấu chấm), date, bool, choice, fk, time
    required: bool = False
    choices: dict | None = None
    fk_model: type | None = None
    fk_label: str = "name"
    upper: bool = False
    immutable: bool = False
    list: bool = True
    default: object = None


@dataclass
class Resource:
    name: str
    label: str
    model: type
    fields: list[F]
    view_perm: str
    edit_perm: str
    search: tuple[str, ...] = ()
    order_by: tuple = ()
    deletable: bool = False
    filters: tuple[str, ...] = ()
    hooks: dict = field(default_factory=dict)

    def field(self, name):
        return next(f for f in self.fields if f.name == name)


def _plate(v: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (v or "").upper())


def _time(v: str) -> str:
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v or ""):
        raise ValueError
    return v


YES_NO = {True: "Có", False: "Không"}
SIZE = {"20": "20'", "40": "40'", "45": "45'"}
OWNER = {"VEHICLE": "Xe", "TRAILER": "Romooc", "DRIVER": "Tài xế"}
JOB_TYPES = {"ANY": "Mọi loại", "EXPORT": "Đơn xuất", "IMPORT": "Đơn nhập", "DOMESTIC": "Nội địa",
             "PICKUP_EMPTY": "Chặng lấy rỗng", "STUFFING": "Chặng đóng hàng", "DROP_FULL": "Chặng hạ bãi",
             "PICKUP_FULL": "Chặng lấy hàng", "DELIVERY": "Chặng giao hàng", "RETURN_EMPTY": "Chặng trả rỗng",
             "PICKUP": "Chặng nhận", "DROP": "Chặng giao", "CUSTOM": "Chặng khác"}


def _rate_hook(obj: TripRate, is_update: bool, changed: set[str]):
    if obj.basis == RateBasis.ROUTE and not (obj.from_location_id and obj.to_location_id):
        raise Unprocessable("Giá theo tuyến cần điểm đi và điểm đến", field_errors={"to_location_id": ["Bắt buộc"]})
    if obj.basis == RateBasis.ZONE and not obj.area_id:
        raise Unprocessable("Giá theo vùng cần chọn vùng", field_errors={"area_id": ["Bắt buộc"]})
    if (obj.basis == RateBasis.KM) != (obj.unit == RateUnit.PER_KM):
        raise Unprocessable("Giá theo km phải dùng đơn vị /km và ngược lại", field_errors={"unit": ["Không khớp"]})
    if obj.valid_to and obj.valid_to <= obj.valid_from:
        raise Unprocessable("Ngày kết thúc phải sau ngày bắt đầu")
    for lo, hi, name in ((obj.km_from, obj.km_to, "km_to"), (obj.weight_from_kg, obj.weight_to_kg, "weight_to_kg")):
        if lo is not None and hi is not None and hi <= lo:
            raise Unprocessable("Bậc \"đến\" phải lớn hơn \"từ\"", field_errors={name: ["Không hợp lệ"]})
        if (lo is not None and lo < 0) or (hi is not None and hi < 0):
            raise Unprocessable("Bậc không được âm", field_errors={name: ["Không hợp lệ"]})
    if is_update and obj.id:
        used = db.session.scalar(select(func.count()).where(TripPayLine.rate_id == obj.id))
        if used and changed - {"valid_to", "active", "note"}:
            raise Conflict("Đơn giá đã được dùng, chỉ được kết thúc hiệu lực hoặc ngừng dùng. Hãy tạo giá mới.",
                           code="PRICE_IN_USE")
    # Không cho hai giá cùng khóa chồng thời gian
    stmt = select(TripRate).where(
        TripRate.rate_kind == obj.rate_kind, TripRate.scope == obj.scope, TripRate.job_type == obj.job_type,
        TripRate.basis == obj.basis, TripRate.active.is_(True),
        (TripRate.size_group == obj.size_group) if obj.size_group else TripRate.size_group.is_(None),
        (TripRate.customer_id == obj.customer_id) if obj.customer_id else TripRate.customer_id.is_(None),
        (TripRate.from_location_id == obj.from_location_id) if obj.from_location_id else TripRate.from_location_id.is_(None),
        (TripRate.to_location_id == obj.to_location_id) if obj.to_location_id else TripRate.to_location_id.is_(None),
        (TripRate.area_id == obj.area_id) if obj.area_id else TripRate.area_id.is_(None),
        *[(getattr(TripRate, k) == getattr(obj, k)) if getattr(obj, k) is not None else getattr(TripRate, k).is_(None)
          for k in ("km_from", "km_to", "weight_from_kg", "weight_to_kg")],
        or_(TripRate.valid_to.is_(None), TripRate.valid_to > obj.valid_from),
    )
    if obj.valid_to:
        stmt = stmt.where(TripRate.valid_from < obj.valid_to)
    if obj.id:
        stmt = stmt.where(TripRate.id != obj.id)
    clash = db.session.scalar(stmt)
    if clash and obj.active:
        raise Conflict(f"Trùng khoảng hiệu lực với đơn giá #{clash.id} cùng điều kiện", code="PRICE_OVERLAP")


def _surcharge_hook(obj: SurchargeRule, is_update: bool, changed: set[str]):
    need = {SurchargeKind.WAIT: ("threshold_minutes", "block_minutes"), SurchargeKind.NIGHT: ("start_time", "end_time"),
            SurchargeKind.HEAVY: ("min_weight_kg",)}.get(obj.kind, ())
    missing = [n for n in need if getattr(obj, n) in (None, "")]
    if missing:
        raise Unprocessable("Thiếu tham số cho loại phụ phí", field_errors={m: ["Bắt buộc"] for m in missing})


def _document_hook(obj: Document, is_update: bool, changed: set[str]):
    model = {"VEHICLE": Vehicle, "TRAILER": Trailer, "DRIVER": Driver}.get(obj.owner_type)
    if not model or not db.session.get(model, obj.owner_id):
        raise Unprocessable("Đối tượng sở hữu giấy tờ không tồn tại", field_errors={"owner_id": ["Không tồn tại"]})


def _maint_hook(obj: Maintenance, is_update: bool, changed: set[str]):
    if not obj.vehicle_id and not obj.trailer_id:
        raise Unprocessable("Chọn xe hoặc romooc")
    if obj.status == "DONE":
        if not obj.closed_on:
            obj.closed_on = obj.opened_on
        if obj.vehicle_id and obj.kind == "PLANNED":
            v = db.session.get(Vehicle, obj.vehicle_id)
            v.last_maint_date = obj.closed_on
            if obj.odometer_km:
                v.last_maint_km = obj.odometer_km


def _trailer_hook(obj: Trailer, is_update: bool, changed: set[str]):
    obj.plate = obj.plate.upper()
    obj.plate_normalized = _plate(obj.plate)


DRIVER_FK = dict(fk_model=Driver, fk_label="full_name")


def _hr_hook(name):
    def hook(obj, is_update, changed):
        from . import hr_service

        return getattr(hr_service, name)(obj, is_update, changed)

    return hook
LOC_FK = dict(fk_model=Location)

RESOURCES: dict[str, Resource] = {r.name: r for r in [
    Resource("customers", "Khách hàng", Customer, [
        F("code", "Mã", required=True, upper=True, immutable=True), F("name", "Tên", required=True),
        F("tax_code", "MST"), F("address", "Địa chỉ", list=False), F("contact", "Liên hệ"),
        F("active", "Đang dùng", "bool", default=True),
    ], P.CATALOG_VIEW, P.OPS_CATALOG, search=("code", "name", "tax_code")),
    Resource("partners", "Đối tác / xe vệ tinh", Partner, [
        F("code", "Mã", required=True, upper=True, immutable=True), F("name", "Tên công ty", required=True),
        F("tax_code", "MST"), F("phone", "Điện thoại"), F("active", "Đang dùng", "bool", default=True),
    ], P.CATALOG_VIEW, P.OPS_CATALOG, search=("code", "name", "tax_code")),
    Resource("shipping-lines", "Hãng tàu", ShippingLine, [
        F("code", "Mã", required=True, upper=True, immutable=True), F("name", "Tên", required=True),
        F("active", "Đang dùng", "bool", default=True),
    ], P.CATALOG_VIEW, P.OPS_CATALOG, search=("code", "name")),
    Resource("locations", "Địa điểm (cảng, depot, kho, bãi)", Location, [
        F("code", "Mã", required=True, upper=True, immutable=True), F("name", "Tên", required=True),
        F("kind", "Loại", "choice", required=True, choices=LocKind.LABELS),
        F("area_id", "Vùng tính giá", "fk", fk_model=WorkingArea), F("customer_id", "Khách hàng (kho)", "fk",
                                                                      fk_model=Customer, list=False),
        F("address", "Địa chỉ", list=False), F("lat", "Vĩ độ", "float"), F("lng", "Kinh độ", "float"),
        F("radius_m", "Bán kính (m)", "int", default=300), F("allow_checkin", "Cho phép vào ca tại đây", "bool"),
        F("active", "Đang dùng", "bool", default=True),
    ], P.CATALOG_VIEW, P.OPS_CATALOG, search=("code", "name", "address"), filters=("kind",)),
    Resource("trailers", "Romooc", Trailer, [
        F("plate", "Biển số", required=True), F("trailer_type", "Loại"), F("payload_kg", "Tải trọng (kg)", "int"),
        F("status", "Trạng thái", "choice", choices={"ACTIVE": "Hoạt động", "INACTIVE": "Ngừng"}, default="ACTIVE"),
    ], P.CATALOG_VIEW, P.FLEET_MANAGE, search=("plate",), hooks={"before": _trailer_hook}),
    Resource("documents", "Giấy tờ xe / romooc / tài xế", Document, [
        F("owner_type", "Loại đối tượng", "choice", required=True, choices=OWNER),
        F("owner_id", "ID đối tượng", "int", required=True),
        F("doc_type", "Loại giấy tờ", "choice", required=True, choices=DocType.LABELS),
        F("number", "Số"), F("license_class", "Hạng GPLX"), F("issued_on", "Ngày cấp", "date"),
        F("expires_on", "Hết hạn", "date"), F("note", "Ghi chú", list=False),
    ], P.FLEET_MANAGE, P.FLEET_MANAGE, search=("number",), deletable=True, filters=("owner_type", "doc_type"),
        hooks={"before": _document_hook}),
    Resource("maintenances", "Bảo trì / sửa chữa", Maintenance, [
        F("vehicle_id", "Xe", "fk", fk_model=Vehicle, fk_label="license_plate"),
        F("trailer_id", "Romooc", "fk", fk_model=Trailer, fk_label="plate"),
        F("kind", "Loại", "choice", choices={"PLANNED": "Định kỳ", "REPAIR": "Sửa chữa"}, default="REPAIR"),
        F("opened_on", "Ngày vào", "date", required=True), F("closed_on", "Ngày xong", "date"),
        F("odometer_km", "Km", "int"), F("description", "Nội dung", required=True), F("vendor", "Nơi sửa"),
        F("cost", "Chi phí", "money"),
        F("status", "Trạng thái", "choice", choices={"OPEN": "Đang sửa", "DONE": "Xong"}, default="OPEN"),
    ], P.FLEET_MANAGE, P.FLEET_MANAGE, search=("description", "vendor"), filters=("status",),
        hooks={"before": _maint_hook}),
    Resource("expense-categories", "Loại chi phí", ExpenseCategory, [
        F("code", "Mã", required=True, upper=True, immutable=True), F("name", "Tên", required=True),
        F("requires_invoice", "Bắt buộc hóa đơn", "bool"),
        F("report_group", "Nhóm báo cáo", "choice", choices={
            "LIFT_ON": "Nâng", "LIFT_OFF": "Hạ", "TOLL": "Cầu đường", "FUEL": "Nhiên liệu", "YARD": "Bến bãi",
            "CLEAN": "Vệ sinh cont", "REPAIR": "Sửa xe", "OTHER": "Khác"}),
        F("max_amount", "Tối đa / lần", "money"), F("active", "Đang dùng", "bool", default=True),
    ], P.CATALOG_VIEW, P.PAYRULES, search=("code", "name")),
    Resource("allowance-types", "Loại phụ cấp", AllowanceType, [
        F("code", "Mã", required=True, upper=True, immutable=True), F("name", "Tên", required=True),
        F("taxable", "Chịu thuế TNCN", "bool", default=True), F("active", "Đang dùng", "bool", default=True),
    ], P.PAYRULES, P.PAYRULES, search=("code", "name")),
    Resource("trip-rates", "Bảng giá chuyến", TripRate, [
        F("rate_kind", "Loại giá", "choice", required=True, choices={"PAY": "Trả tài xế", "REVENUE": "Bán cho khách"},
          default="PAY"),
        F("scope", "Phạm vi", "choice", required=True, choices={"TRIP": "Cả chuyến", "LEG": "Từng chặng"},
          default="TRIP"),
        F("job_type", "Loại việc / chặng", "choice", required=True, choices=JOB_TYPES, default="ANY"),
        F("size_group", "Cỡ cont", "choice", choices=SIZE),
        F("basis", "Cách xác định", "choice", required=True, choices=RateBasis.LABELS, default="FLAT"),
        F("from_location_id", "Điểm đi", "fk", **LOC_FK), F("to_location_id", "Điểm đến", "fk", **LOC_FK),
        F("area_id", "Vùng", "fk", fk_model=WorkingArea), F("customer_id", "Khách hàng", "fk", fk_model=Customer),
        F("unit", "Đơn vị", "choice", required=True, choices=RateUnit.LABELS, default="PER_TRIP"),
        F("km_from", "Từ km", "float", list=False), F("km_to", "Đến km (không gồm)", "float", list=False),
        F("weight_from_kg", "Từ tải trọng (kg)", "int", list=False),
        F("weight_to_kg", "Đến tải trọng (kg, không gồm)", "int", list=False),
        F("price", "Đơn giá", "money", required=True), F("valid_from", "Hiệu lực từ", "date", required=True),
        F("valid_to", "Đến (không gồm)", "date"), F("note", "Ghi chú", list=False),
        F("active", "Đang dùng", "bool", default=True),
    ], P.CATALOG_VIEW, P.PAYRULES, filters=("rate_kind", "scope", "job_type", "basis"),
        hooks={"before": _rate_hook}),
    Resource("surcharge-rules", "Quy tắc phụ phí", SurchargeRule, [
        F("code", "Mã", required=True, upper=True, immutable=True), F("name", "Tên", required=True),
        F("kind", "Loại", "choice", required=True, choices=SurchargeKind.LABELS),
        F("amount", "Số tiền", "money", required=True),
        F("threshold_minutes", "Ngưỡng chờ (phút)", "int"), F("block_minutes", "Mỗi block (phút)", "int"),
        F("start_time", "Từ giờ", "time"), F("end_time", "Đến giờ", "time"),
        F("min_weight_kg", "Từ trọng lượng (kg)", "int"),
        F("valid_from", "Hiệu lực từ", "date", required=True), F("valid_to", "Đến", "date"),
        F("active", "Đang dùng", "bool", default=True),
    ], P.CATALOG_VIEW, P.PAYRULES, hooks={"before": _surcharge_hook}),
    Resource("salary-profiles", "Hồ sơ lương", SalaryProfile, [
        F("driver_id", "Tài xế", "fk", required=True, **DRIVER_FK),
        F("valid_from", "Hiệu lực từ", "date", required=True),
        F("base_salary", "Lương cơ bản", "money", required=True), F("standard_days", "Công chuẩn", "float",
                                                                       default=26),
        F("insurance_salary", "Lương đóng BH", "money", default=0),
        F("dependants", "Người phụ thuộc", "int", default=0), F("note", "Ghi chú", list=False),
    ], P.PAYRULES, P.PAYRULES, filters=("driver_id",)),
    Resource("driver-allowances", "Phụ cấp tài xế", DriverAllowance, [
        F("driver_id", "Tài xế", "fk", required=True, **DRIVER_FK),
        F("allowance_type_id", "Loại phụ cấp", "fk", required=True, fk_model=AllowanceType),
        F("amount", "Số tiền / tháng", "money", required=True),
        F("valid_from", "Từ", "date", required=True), F("valid_to", "Đến (không gồm)", "date"),
    ], P.PAYRULES, P.PAYRULES, filters=("driver_id",), deletable=True),
    # ---------------- v0.3 Nhân sự
    Resource("departments", "Phòng ban", Department, [
        F("code", "Mã", required=True, upper=True, immutable=True), F("name", "Tên", required=True),
        F("active", "Đang dùng", "bool", default=True),
    ], P.HR_VIEW, P.HR_MANAGE, search=("code", "name")),
    Resource("positions", "Chức danh", Position, [
        F("code", "Mã", required=True, upper=True, immutable=True), F("name", "Tên", required=True),
        F("active", "Đang dùng", "bool", default=True),
    ], P.HR_VIEW, P.HR_MANAGE, search=("code", "name")),
    Resource("employees", "Hồ sơ nhân viên", Employee, [
        F("code", "Mã NV", required=True, upper=True, immutable=True), F("full_name", "Họ tên", required=True),
        F("department_id", "Phòng ban", "fk", fk_model=Department),
        F("position_id", "Chức danh", "fk", fk_model=Position),
        F("status", "Trạng thái", "choice", required=True, choices=EmpStatus.LABELS, default=EmpStatus.ACTIVE),
        F("gender", "Giới tính", "choice", choices={"M": "Nam", "F": "Nữ"}, list=False),
        F("dob", "Ngày sinh", "date", list=False), F("phone", "Điện thoại"), F("email", "Email", list=False),
        F("id_number", "Số CCCD", list=False), F("id_issued_on", "Ngày cấp CCCD", "date", list=False),
        F("id_issued_by", "Nơi cấp", list=False), F("address", "Địa chỉ", list=False),
        F("emergency_contact", "Liên hệ khẩn cấp", list=False),
        F("tax_code", "MST cá nhân", list=False), F("social_insurance_no", "Số sổ BHXH", list=False),
        F("hire_date", "Ngày vào làm", "date"), F("probation_end", "Hết thử việc", "date", list=False),
        F("termination_date", "Ngày nghỉ việc", "date", list=False),
        F("insurance_enabled", "Đóng BH bắt buộc", "bool", default=True, list=False),
        F("pit_resident", "Cá nhân cư trú (thuế lũy tiến)", "bool", default=True, list=False),
        F("bank_name", "Ngân hàng", list=False), F("bank_account", "Số tài khoản", list=False),
        F("bank_holder", "Chủ tài khoản", list=False),
        F("user_id", "Tài khoản đăng nhập", "fk", fk_model=User, fk_label="full_name", list=False),
        F("driver_id", "Hồ sơ tài xế", "fk", list=False, **DRIVER_FK),
        F("note", "Ghi chú", "text", list=False),
    ], P.HR_VIEW, P.HR_MANAGE, search=("code", "full_name", "phone", "id_number"),
        filters=("status", "department_id"), hooks={"before": _hr_hook("employee_hook")}),
    Resource("employee-contracts", "Hợp đồng lao động", EmployeeContract, [
        F("employee_id", "Nhân viên", "fk", required=True, fk_model=Employee, fk_label="full_name"),
        F("number", "Số HĐ"), F("kind", "Loại", "choice", required=True, choices=ContractKind.LABELS),
        F("signed_on", "Ngày ký", "date", list=False), F("start_date", "Hiệu lực từ", "date", required=True),
        F("end_date", "Đến hết ngày", "date"), F("base_salary", "Lương cơ bản", "money", required=True),
        F("insurance_salary", "Lương đóng BH (0 = theo lương CB)", "money", default=0),
        F("standard_days", "Công chuẩn (trống = cấu hình)", "float", list=False),
        F("note", "Ghi chú", list=False),
    ], P.HR_VIEW, P.HR_MANAGE, filters=("employee_id", "kind"), deletable=True,
        hooks={"before": _hr_hook("contract_hook")}),
    Resource("employee-dependants", "Người phụ thuộc (giảm trừ gia cảnh)", EmployeeDependant, [
        F("employee_id", "Nhân viên", "fk", required=True, fk_model=Employee, fk_label="full_name"),
        F("full_name", "Họ tên NPT", required=True), F("relation", "Quan hệ"), F("dob", "Ngày sinh", "date"),
        F("tax_code", "MST / CCCD NPT"), F("valid_from", "Giảm trừ từ", "date", required=True),
        F("valid_to", "Đến", "date"),
    ], P.HR_VIEW, P.HR_MANAGE, filters=("employee_id",), deletable=True,
        hooks={"before": _hr_hook("dependant_hook")}),
    Resource("employee-allowances", "Phụ cấp nhân viên", EmployeeAllowance, [
        F("employee_id", "Nhân viên", "fk", required=True, fk_model=Employee, fk_label="full_name"),
        F("allowance_type_id", "Loại phụ cấp", "fk", required=True, fk_model=AllowanceType),
        F("amount", "Số tiền / tháng", "money", required=True),
        F("valid_from", "Từ", "date", required=True), F("valid_to", "Đến (không gồm)", "date"),
    ], P.HR_VIEW, P.HR_MANAGE, filters=("employee_id",), deletable=True),
]}


def get_resource(name: str) -> Resource:
    r = RESOURCES.get(name)
    if not r:
        raise NotFound("Danh mục không tồn tại")
    return r


def _convert(f: F, raw):
    if raw is None or (isinstance(raw, str) and raw.strip() == ""):
        if f.kind == "bool":
            return False
        return None
    try:
        if f.kind in ("str", "text"):
            v = str(raw).strip()
            return v.upper() if f.upper else v
        if f.kind == "int":
            return int(raw)
        if f.kind == "float":
            return float(raw)
        if f.kind == "decimal":
            return Decimal(parse_money_text(str(raw)))
        if f.kind == "money":
            return Decimal(parse_money_text(str(raw)))
        if f.kind == "date":
            return raw if isinstance(raw, date) else date.fromisoformat(str(raw)[:10])
        if f.kind == "bool":
            return raw if isinstance(raw, bool) else str(raw).lower() in ("1", "true", "on", "yes")
        if f.kind == "choice":
            v = str(raw)
            if v not in f.choices:
                raise ValueError
            return v
        if f.kind == "fk":
            v = int(raw)
            if not db.session.get(f.fk_model, v):
                raise ValueError
            return v
        if f.kind == "time":
            return _time(str(raw))
    except (ValueError, TypeError, InvalidOperation) as exc:
        raise Unprocessable(f"{f.label}: giá trị không hợp lệ", field_errors={f.name: ["Không hợp lệ"]}) from exc
    return raw


def _apply(r: Resource, obj, data: dict, is_update: bool) -> set[str]:
    changed = set()
    for f in r.fields:
        if f.name not in data:
            if not is_update and f.default is not None and getattr(obj, f.name, None) is None:
                setattr(obj, f.name, f.default)
            continue
        if is_update and f.immutable:
            continue
        val = _convert(f, data[f.name])
        if getattr(obj, f.name) != val:
            changed.add(f.name)
            setattr(obj, f.name, val)
    missing = [f.name for f in r.fields if f.required and getattr(obj, f.name) in (None, "")]
    if missing:
        raise Unprocessable("Thiếu trường bắt buộc", field_errors={m: ["Bắt buộc"] for m in missing})
    return changed


def _check(user: User, perm: str):
    if not has_perm(user, perm):
        raise Forbidden("Không có quyền với danh mục này")


def list_stmt(r: Resource, user: User, q: str | None = None, filters: dict | None = None):
    _check(user, r.view_perm)
    stmt = select(r.model)
    if q and r.search:
        like = f"%{q}%"
        stmt = stmt.where(or_(*[getattr(r.model, c).ilike(like) for c in r.search]))
    for k, v in (filters or {}).items():
        if k in r.filters and v not in (None, ""):
            col = getattr(r.model, k)
            stmt = stmt.where(col == (int(v) if k.endswith("_id") else v))
    return stmt.order_by(*(r.order_by or (r.model.id.desc(),)))


def get(r: Resource, user: User, obj_id: int):
    _check(user, r.view_perm)
    obj = db.session.get(r.model, obj_id)
    if not obj:
        raise NotFound(f"Không tìm thấy {r.label.lower()}")
    return obj


def create(r: Resource, user: User, data: dict):
    _check(user, r.edit_perm)
    obj = r.model()
    changed = _apply(r, obj, data, False)
    if "before" in r.hooks:
        r.hooks["before"](obj, False, changed)
    db.session.add(obj)
    try:
        db.session.flush()
    except IntegrityError as exc:
        db.session.rollback()
        raise Conflict("Dữ liệu trùng (mã / biển số đã tồn tại)") from exc
    audit(f"{r.name}.create", r.name, obj.id, after=snapshot(obj, [f.name for f in r.fields]))
    db.session.commit()
    return obj


def update(r: Resource, user: User, obj_id: int, data: dict):
    _check(user, r.edit_perm)
    obj = get(r, user, obj_id)
    before = snapshot(obj, [f.name for f in r.fields])
    changed = _apply(r, obj, data, True)
    if "before" in r.hooks:
        r.hooks["before"](obj, True, changed)
    try:
        db.session.flush()
    except IntegrityError as exc:
        db.session.rollback()
        raise Conflict("Dữ liệu trùng (mã / biển số đã tồn tại)") from exc
    audit(f"{r.name}.update", r.name, obj.id, before=before, after=snapshot(obj, [f.name for f in r.fields]))
    db.session.commit()
    return obj


def delete(r: Resource, user: User, obj_id: int):
    _check(user, r.edit_perm)
    if not r.deletable:
        raise Conflict("Danh mục này không xóa được; hãy chuyển sang ngừng dùng")
    obj = get(r, user, obj_id)
    audit(f"{r.name}.delete", r.name, obj.id, before=snapshot(obj, [f.name for f in r.fields]))
    db.session.delete(obj)
    db.session.commit()


def to_dict(r: Resource, obj) -> dict:
    out = {"id": obj.id}
    for f in r.fields:
        v = getattr(obj, f.name)
        if isinstance(v, Decimal):
            v = money(v)
        elif isinstance(v, date):
            v = v.isoformat()
        out[f.name] = v
        if f.kind == "fk" and v:
            ref = db.session.get(f.fk_model, v)
            out[f.name.removesuffix("_id") + "_label"] = getattr(ref, f.fk_label, None) if ref else None
        if f.kind == "choice" and v is not None:
            out[f.name + "_label"] = f.choices.get(v, v)
    return out


def options(r: Resource, f: F) -> list[tuple[int, str]]:
    rows = db.session.scalars(select(f.fk_model).order_by(getattr(f.fk_model, f.fk_label))).all()
    return [(x.id, getattr(x, f.fk_label)) for x in rows]
