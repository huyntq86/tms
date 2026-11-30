"""M03: loại công, khu vực, bảng giá có hiệu lực theo ngày (BR04, BR05)."""

from datetime import date
from decimal import Decimal

from sqlalchemy import and_, or_, select
from sqlalchemy.exc import IntegrityError

from ..common.audit import audit, snapshot
from ..common.errors import Conflict, NotFound, Unprocessable
from ..extensions import db
from ..models import Attendance, AttendanceDetail, PricingRule, WorkingArea, WorkType

WT_FIELDS = ["code", "name", "unit", "active"]
AREA_FIELDS = ["code", "name", "active"]
PRICE_FIELDS = ["work_type_id", "area_id", "price", "valid_from", "valid_to", "note"]


# ---------- Work types / areas ----------

def _get(model, obj_id, label):
    obj = db.session.get(model, obj_id)
    if not obj:
        raise NotFound(f"Không tìm thấy {label}")
    return obj


def get_work_type(obj_id: int) -> WorkType:
    return _get(WorkType, obj_id, "loại công")


def get_area(obj_id: int) -> WorkingArea:
    return _get(WorkingArea, obj_id, "khu vực")


def create_work_type(code: str, name: str, unit: str = "container", active: bool = True) -> WorkType:
    wt = WorkType(code=code.strip().upper(), name=name.strip(), unit=(unit or "container").strip(), active=active)
    db.session.add(wt)
    try:
        db.session.flush()
    except IntegrityError as exc:
        db.session.rollback()
        raise Conflict("Mã loại công đã tồn tại", field_errors={"code": ["Đã tồn tại"]}) from exc
    audit("work_type.create", "work_type", wt.id, after=snapshot(wt, WT_FIELDS))
    db.session.commit()
    return wt


def update_work_type(obj_id: int, **fields) -> WorkType:
    wt = get_work_type(obj_id)
    before = snapshot(wt, WT_FIELDS)
    for k in ("name", "unit", "active"):  # không đổi mã để giữ lịch sử
        if k in fields and fields[k] is not None:
            setattr(wt, k, fields[k])
    audit("work_type.update", "work_type", wt.id, before=before, after=snapshot(wt, WT_FIELDS))
    db.session.commit()
    return wt


def create_area(code: str, name: str, active: bool = True) -> WorkingArea:
    ar = WorkingArea(code=code.strip().upper(), name=name.strip(), active=active)
    db.session.add(ar)
    try:
        db.session.flush()
    except IntegrityError as exc:
        db.session.rollback()
        raise Conflict("Mã khu vực đã tồn tại", field_errors={"code": ["Đã tồn tại"]}) from exc
    audit("area.create", "working_area", ar.id, after=snapshot(ar, AREA_FIELDS))
    db.session.commit()
    return ar


def update_area(obj_id: int, **fields) -> WorkingArea:
    ar = get_area(obj_id)
    before = snapshot(ar, AREA_FIELDS)
    for k in ("name", "active"):
        if k in fields and fields[k] is not None:
            setattr(ar, k, fields[k])
    audit("area.update", "working_area", ar.id, before=before, after=snapshot(ar, AREA_FIELDS))
    db.session.commit()
    return ar


# ---------- Pricing ----------

def get_rule(rule_id: int) -> PricingRule:
    return _get(PricingRule, rule_id, "đơn giá")


def resolve_price(work_type_id: int, area_id: int, day: date) -> PricingRule | None:
    """Giá hiệu lực tại ngày làm việc: valid_from <= day < valid_to."""
    return db.session.scalar(
        select(PricingRule).where(
            PricingRule.work_type_id == work_type_id,
            PricingRule.area_id == area_id,
            PricingRule.valid_from <= day,
            or_(PricingRule.valid_to.is_(None), PricingRule.valid_to > day),
        )
    )


def _usage_from(rule_id: int, day: date | None = None) -> bool:
    """Giá đã được dùng (cho công có ngày >= day nếu truyền day)?"""
    stmt = select(AttendanceDetail.id).where(AttendanceDetail.pricing_rule_id == rule_id)
    if day is not None:
        stmt = stmt.join(Attendance, Attendance.id == AttendanceDetail.attendance_id).where(Attendance.work_date >= day)
    return db.session.scalar(stmt.limit(1)) is not None


def rule_in_use(rule_id: int) -> bool:
    return _usage_from(rule_id)


def _lock_pricing_key(work_type_id: int):
    # Tuần tự hóa mọi thay đổi giá của cùng loại công
    db.session.execute(select(WorkType.id).where(WorkType.id == work_type_id).with_for_update())


def _check_overlap(work_type_id, area_id, start, end, exclude_id=None):
    conds = [
        PricingRule.work_type_id == work_type_id,
        PricingRule.area_id == area_id,
        or_(PricingRule.valid_to.is_(None), PricingRule.valid_to > start),
    ]
    if end is not None:
        conds.append(PricingRule.valid_from < end)
    if exclude_id:
        conds.append(PricingRule.id != exclude_id)
    clash = db.session.scalar(select(PricingRule).where(and_(*conds)))
    if clash:
        raise Conflict(
            "Khoảng hiệu lực chồng lấn với đơn giá khác",
            code="PRICE_OVERLAP",
            extra={"conflict_id": clash.id, "conflict_from": clash.valid_from.isoformat(),
                   "conflict_to": clash.valid_to.isoformat() if clash.valid_to else None},
        )


def _validate_price(price) -> Decimal:
    try:
        p = Decimal(str(price))
    except Exception as exc:
        raise Unprocessable("Đơn giá không hợp lệ", field_errors={"price": ["Không hợp lệ"]}) from exc
    if p < 0 or p != p.quantize(Decimal("0.01")):
        raise Unprocessable("Đơn giá không hợp lệ", field_errors={"price": ["Phải >= 0, tối đa 2 số lẻ"]})
    return p


def create_rule(work_type_id: int, area_id: int, price, valid_from: date, valid_to: date | None = None,
                note: str | None = None, actor_id: int | None = None, auto_close_previous: bool = True) -> PricingRule:
    get_work_type(work_type_id)
    get_area(area_id)
    p = _validate_price(price)
    if valid_to is not None and valid_to <= valid_from:
        raise Unprocessable("Ngày kết thúc phải sau ngày bắt đầu", field_errors={"valid_to": ["Không hợp lệ"]})
    _lock_pricing_key(work_type_id)

    if auto_close_previous and valid_to is None:
        # Phiên bản giá mới (không có ngày kết thúc): đóng giá đang mở trước đó tại ngày bắt đầu giá mới
        prev = db.session.scalar(
            select(PricingRule).where(
                PricingRule.work_type_id == work_type_id,
                PricingRule.area_id == area_id,
                PricingRule.valid_to.is_(None),
                PricingRule.valid_from < valid_from,
            )
        )
        if prev:
            if _usage_from(prev.id, valid_from):
                raise Conflict(
                    "Giá cũ đã được dùng cho công từ ngày hiệu lực mới; không thể đổi giá hồi tố",
                    code="PRICE_IN_USE",
                )
            before = snapshot(prev, PRICE_FIELDS)
            prev.valid_to = valid_from
            audit("pricing.close", "pricing_rule", prev.id, before=before, after=snapshot(prev, PRICE_FIELDS))

    _check_overlap(work_type_id, area_id, valid_from, valid_to)
    rule = PricingRule(work_type_id=work_type_id, area_id=area_id, price=p, valid_from=valid_from,
                       valid_to=valid_to, note=note, created_by=actor_id)
    db.session.add(rule)
    try:
        db.session.flush()
    except IntegrityError as exc:  # exclusion constraint trên PostgreSQL
        db.session.rollback()
        raise Conflict("Khoảng hiệu lực chồng lấn với đơn giá khác", code="PRICE_OVERLAP") from exc
    audit("pricing.create", "pricing_rule", rule.id, after=snapshot(rule, PRICE_FIELDS))
    db.session.commit()
    return rule


def update_rule(rule_id: int, price=None, valid_from: date | None = None, valid_to: date | None = ...,
                note: str | None = None) -> PricingRule:
    """Giá chưa dùng: sửa tự do. Giá đã dùng: chỉ được kết thúc hiệu lực (valid_to) sau ngày công cuối cùng."""
    rule = get_rule(rule_id)
    _lock_pricing_key(rule.work_type_id)
    before = snapshot(rule, PRICE_FIELDS)
    used = rule_in_use(rule.id)
    new_price = _validate_price(price) if price is not None else rule.price
    new_from = valid_from or rule.valid_from
    new_to = rule.valid_to if valid_to is ... else valid_to

    if used and (new_price != rule.price or new_from != rule.valid_from):
        raise Conflict("Đơn giá đã được sử dụng, không được sửa trực tiếp. Hãy tạo phiên bản giá mới.",
                       code="PRICE_IN_USE")
    if new_to is not None and new_to <= new_from:
        raise Unprocessable("Ngày kết thúc phải sau ngày bắt đầu", field_errors={"valid_to": ["Không hợp lệ"]})
    if used and new_to is not None and _usage_from(rule.id, new_to):
        raise Conflict("Đã có công dùng giá này sau ngày kết thúc mới", code="PRICE_IN_USE")
    _check_overlap(rule.work_type_id, rule.area_id, new_from, new_to, exclude_id=rule.id)
    rule.price, rule.valid_from, rule.valid_to = new_price, new_from, new_to
    if note is not None:
        rule.note = note
    audit("pricing.update", "pricing_rule", rule.id, before=before, after=snapshot(rule, PRICE_FIELDS))
    db.session.commit()
    return rule


def delete_rule(rule_id: int) -> None:
    rule = get_rule(rule_id)
    if rule_in_use(rule.id):
        raise Conflict("Đơn giá đã được sử dụng, không thể xóa", code="PRICE_IN_USE")
    audit("pricing.delete", "pricing_rule", rule.id, before=snapshot(rule, PRICE_FIELDS))
    db.session.delete(rule)
    db.session.commit()
