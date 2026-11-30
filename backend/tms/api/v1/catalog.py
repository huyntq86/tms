from datetime import date
from decimal import Decimal

from flask import jsonify, request
from pydantic import BaseModel, Field
from sqlalchemy import select

from ...common.errors import NotFound, Unprocessable
from ...common.http import paginate, parse_body
from ...common.rbac import P, api_auth, current_user
from ...common.serializers import area_out, pricing_out, work_type_out
from ...common.timeutil import business_date
from ...models import PricingRule, WorkingArea, WorkType
from ...services import catalog_service
from . import bp


class WorkTypeIn(BaseModel):
    code: str = Field(min_length=1, max_length=30)
    name: str = Field(min_length=1, max_length=120)
    unit: str = Field(default="container", max_length=20)
    active: bool = True


class WorkTypeUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    unit: str | None = Field(default=None, max_length=20)
    active: bool | None = None


class AreaIn(BaseModel):
    code: str = Field(min_length=1, max_length=30)
    name: str = Field(min_length=1, max_length=120)
    active: bool = True


class AreaUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    active: bool | None = None


class PriceIn(BaseModel):
    work_type_id: int
    area_id: int
    price: Decimal = Field(ge=0, max_digits=15, decimal_places=2)
    valid_from: date
    valid_to: date | None = None
    note: str | None = Field(default=None, max_length=255)


class PriceUpdate(BaseModel):
    price: Decimal | None = Field(default=None, ge=0, max_digits=15, decimal_places=2)
    valid_from: date | None = None
    valid_to: date | None = None
    note: str | None = Field(default=None, max_length=255)


def _active_filter(stmt, model):
    v = request.args.get("active")
    if v is not None:
        stmt = stmt.where(model.active.is_(v.lower() in ("1", "true")))
    return stmt


@bp.get("/work-types")
@api_auth(P.CATALOG_VIEW)
def list_work_types():
    stmt = _active_filter(select(WorkType).order_by(WorkType.code), WorkType)
    return jsonify(paginate(stmt, work_type_out, max_limit=500))


@bp.post("/work-types")
@api_auth(P.CATALOG_MANAGE)
def create_work_type():
    b = parse_body(WorkTypeIn)
    return jsonify(work_type_out(catalog_service.create_work_type(**b.model_dump()))), 201


@bp.patch("/work-types/<int:obj_id>")
@api_auth(P.CATALOG_MANAGE)
def update_work_type(obj_id):
    b = parse_body(WorkTypeUpdate)
    return jsonify(work_type_out(catalog_service.update_work_type(obj_id, **b.model_dump(exclude_unset=True))))


@bp.get("/areas")
@api_auth(P.CATALOG_VIEW)
def list_areas():
    stmt = _active_filter(select(WorkingArea).order_by(WorkingArea.code), WorkingArea)
    return jsonify(paginate(stmt, area_out, max_limit=500))


@bp.post("/areas")
@api_auth(P.CATALOG_MANAGE)
def create_area():
    b = parse_body(AreaIn)
    return jsonify(area_out(catalog_service.create_area(**b.model_dump()))), 201


@bp.patch("/areas/<int:obj_id>")
@api_auth(P.CATALOG_MANAGE)
def update_area(obj_id):
    b = parse_body(AreaUpdate)
    return jsonify(area_out(catalog_service.update_area(obj_id, **b.model_dump(exclude_unset=True))))


@bp.get("/pricing-rules")
@api_auth(P.CATALOG_VIEW)
def list_rules():
    stmt = select(PricingRule).order_by(PricingRule.work_type_id, PricingRule.area_id, PricingRule.valid_from.desc())
    for f in ("work_type_id", "area_id"):
        if request.args.get(f):
            stmt = stmt.where(getattr(PricingRule, f) == int(request.args[f]))
    if request.args.get("on_date"):
        day = date.fromisoformat(request.args["on_date"])
        stmt = stmt.where(PricingRule.valid_from <= day,
                          (PricingRule.valid_to.is_(None)) | (PricingRule.valid_to > day))
    return jsonify(paginate(stmt, pricing_out, max_limit=500))


@bp.get("/pricing-rules/lookup")
@api_auth(P.CATALOG_VIEW)
def lookup_price():
    """Tra cứu giá hiệu lực theo ngày (mặc định hôm nay theo giờ VN) - dùng cho tạm tính ở mobile."""
    try:
        wt = int(request.args["work_type_id"])
        ar = int(request.args["area_id"])
        day = date.fromisoformat(request.args["date"]) if request.args.get("date") else business_date()
    except (KeyError, ValueError) as exc:
        raise Unprocessable("Cần work_type_id, area_id và date hợp lệ") from exc
    rule = catalog_service.resolve_price(wt, ar, day)
    if not rule:
        raise NotFound("Chưa có đơn giá hiệu lực cho ngày này", code="PRICE_NOT_FOUND")
    return jsonify(pricing_out(rule))


@bp.post("/pricing-rules")
@api_auth(P.PRICING_MANAGE)
def create_rule():
    b = parse_body(PriceIn)
    rule = catalog_service.create_rule(**b.model_dump(), actor_id=current_user().id)
    return jsonify(pricing_out(rule)), 201


@bp.patch("/pricing-rules/<int:rule_id>")
@api_auth(P.PRICING_MANAGE)
def update_rule(rule_id):
    b = parse_body(PriceUpdate)
    data = b.model_dump(exclude_unset=True)
    kwargs = {k: data[k] for k in ("price", "valid_from", "note") if k in data}
    if "valid_to" in data:
        kwargs["valid_to"] = data["valid_to"]
    return jsonify(pricing_out(catalog_service.update_rule(rule_id, **kwargs)))


@bp.delete("/pricing-rules/<int:rule_id>")
@api_auth(P.PRICING_MANAGE)
def delete_rule(rule_id):
    catalog_service.delete_rule(rule_id)
    return "", 204
