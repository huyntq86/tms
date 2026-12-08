"""API v0.2 cho điều độ / quản lý: danh mục khai báo, đơn hàng, chuyến, ca, theo dõi, cấu hình."""

from datetime import date, datetime
from decimal import Decimal

from flask import Response, jsonify, request
from pydantic import BaseModel, Field

from ...common.errors import Unprocessable
from ...common.http import paginate, parse_body
from ...common.rbac import P, api_auth, current_driver, current_user, has_perm, require_perm
from ...common.serializers_v2 import attachment_out, event_out, order_out, shift_out, trip_out
from ...extensions import db
from ...models import Order
from ...services import (
    attachment_service,
    dispatch_service,
    report_v2,
    resources,
    settings_service,
    shift_service,
)
from . import bp


def _arg_int(name):
    v = request.args.get(name)
    return int(v) if v not in (None, "") else None


def _arg_date(name):
    v = request.args.get(name)
    return date.fromisoformat(v) if v else None


# ------------------------------------------------------------------ danh mục khai báo

@bp.get("/res/<name>")
@api_auth()
def res_list(name):
    r = resources.get_resource(name)
    filters = {k: request.args.get(k) for k in r.filters}
    stmt = resources.list_stmt(r, current_user(), request.args.get("q"), filters)
    return jsonify(paginate(stmt, lambda o: resources.to_dict(r, o), max_limit=500))


@bp.get("/res")
@api_auth()
def res_index():
    """Các danh mục người dùng được xem (giống trang "Danh mục vận hành & giá" trên web)."""
    from ...common.rbac import has_perm

    user = current_user()
    return jsonify({"items": [{"name": r.name, "label": r.label, "can_edit": has_perm(user, r.edit_perm)}
                              for r in resources.RESOURCES.values() if has_perm(user, r.view_perm)]})


@bp.get("/res/<name>/meta")
@api_auth()
def res_meta(name):
    from ...common.rbac import has_perm

    r = resources.get_resource(name)
    user = current_user()
    resources.list_stmt(r, user)  # kiểm tra quyền xem
    fields = []
    for f in r.fields:
        d = {"name": f.name, "label": f.label, "kind": f.kind, "required": f.required, "choices": f.choices,
             "immutable": f.immutable, "list": f.list,
             "default": f.default if isinstance(f.default, str | int | float | bool) or f.default is None
             else str(f.default)}
        if f.kind == "fk":
            d["options"] = [{"id": i, "label": lbl} for i, lbl in resources.options(r, f)]
        fields.append(d)
    return jsonify({"name": r.name, "label": r.label, "deletable": r.deletable, "can_edit": has_perm(user, r.edit_perm),
                    "searchable": bool(r.search), "filters": list(r.filters), "fields": fields})


@bp.post("/res/<name>")
@api_auth()
def res_create(name):
    r = resources.get_resource(name)
    return jsonify(resources.to_dict(r, resources.create(r, current_user(), request.get_json(silent=True) or {}))), 201


@bp.patch("/res/<name>/<int:obj_id>")
@api_auth()
def res_update(name, obj_id):
    r = resources.get_resource(name)
    return jsonify(resources.to_dict(r, resources.update(r, current_user(), obj_id, request.get_json(silent=True) or {})))


@bp.delete("/res/<name>/<int:obj_id>")
@api_auth()
def res_delete(name, obj_id):
    r = resources.get_resource(name)
    resources.delete(r, current_user(), obj_id)
    return "", 204


# ------------------------------------------------------------------ đơn hàng

class OrderIn(BaseModel):
    kind: str
    ref_no: str = Field(min_length=1, max_length=60)
    customer_id: int
    shipping_line_id: int | None = None
    vessel: str | None = None
    cutoff_si: datetime | None = None
    cutoff_cy: datetime | None = None
    storage_deadline: date | None = None
    empty_return_deadline: date | None = None
    note: str | None = None


class ContainerIn(BaseModel):
    size_type: str
    container_no: str | None = None
    seal_no: str | None = None
    weight_kg: int | None = None
    loc_a_id: int | None = None
    loc_b_id: int | None = None
    loc_c_id: int | None = None
    note: str | None = None


@bp.get("/orders")
@api_auth(P.DISPATCH, P.REPORT_VIEW)
def list_orders():
    from sqlalchemy import select

    stmt = select(Order).order_by(Order.id.desc())
    for k in ("status", "kind"):
        if request.args.get(k):
            stmt = stmt.where(getattr(Order, k) == request.args[k])
    if request.args.get("customer_id"):
        stmt = stmt.where(Order.customer_id == int(request.args["customer_id"]))
    if request.args.get("q"):
        stmt = stmt.where(Order.ref_no.ilike(f"%{request.args['q']}%"))
    return jsonify(paginate(stmt, order_out))


@bp.post("/orders")
@api_auth(P.DISPATCH)
def create_order():
    b = parse_body(OrderIn)
    return jsonify(order_out(dispatch_service.create_order(current_user(), **b.model_dump()))), 201


class QuickContainerIn(BaseModel):
    size_type: str
    qty: int = Field(default=1, ge=1, le=50)
    container_no: str | None = None
    seal_no: str | None = None
    weight_kg: int | None = Field(default=None, ge=0)


class QuickDispatchIn(BaseModel):
    kind: str
    ref_no: str = Field(min_length=1, max_length=60)
    customer_id: int
    containers: list[QuickContainerIn] = []
    shipping_line_id: int | None = None
    vessel: str | None = None
    cutoff_cy: datetime | None = None
    empty_return_deadline: date | None = None
    storage_deadline: date | None = None
    loc_a_id: int | None = None
    loc_b_id: int | None = None
    loc_c_id: int | None = None
    planned_start: datetime | None = None
    per_container: bool = True
    driver_id: int | None = None
    vehicle_id: int | None = None
    trailer_id: int | None = None
    force: bool = False
    distance_km: float | None = Field(default=None, ge=0)
    note: str | None = None


@bp.post("/dispatch/quick")
@api_auth(P.DISPATCH)
def quick_dispatch():
    """Lệnh điều độ một bước: tạo booking / bill, container, chuyến và giao tài xế."""
    b = parse_body(QuickDispatchIn)
    data = b.model_dump()
    r = dispatch_service.quick_dispatch(current_user(), **data)
    return jsonify({"order": order_out(r["order"]), "trips": [trip_out(t) for t in r["trips"]],
                    "assigned": r["assigned"], "problems": r["problems"]}), 201


@bp.get("/orders/<int:order_id>")
@api_auth(P.DISPATCH, P.REPORT_VIEW)
def get_order(order_id):
    o = db.session.get(Order, order_id)
    if not o:
        raise Unprocessable("Không tìm thấy đơn")
    return jsonify(order_out(o, with_containers=True))


@bp.patch("/orders/<int:order_id>")
@api_auth(P.DISPATCH)
def update_order(order_id):
    data = request.get_json(silent=True) or {}
    for k in ("cutoff_si", "cutoff_cy", "do_received_at"):
        if data.get(k):
            data[k] = datetime.fromisoformat(data[k])
    for k in ("storage_deadline", "empty_return_deadline"):
        if data.get(k):
            data[k] = date.fromisoformat(data[k])
    return jsonify(order_out(dispatch_service.update_order(current_user(), order_id, **data)))


@bp.post("/orders/<int:order_id>/cancel")
@api_auth(P.DISPATCH)
def cancel_order(order_id):
    reason = (request.get_json(silent=True) or {}).get("reason", "")
    return jsonify(order_out(dispatch_service.cancel_order(current_user(), order_id, reason)))


@bp.post("/orders/<int:order_id>/containers")
@api_auth(P.DISPATCH)
def add_container(order_id):
    b = parse_body(ContainerIn)
    from ...common.serializers_v2 import container_out

    return jsonify(container_out(dispatch_service.add_container(current_user(), order_id, **b.model_dump()))), 201


@bp.patch("/containers/<int:container_id>")
@api_auth(P.DISPATCH)
def update_container(container_id):
    from ...common.serializers_v2 import container_out

    return jsonify(container_out(dispatch_service.update_container(current_user(), container_id,
                                                                   **(request.get_json(silent=True) or {}))))


@bp.post("/orders/<int:order_id>/trips")
@api_auth(P.DISPATCH)
def create_trips_for_order(order_id):
    data = request.get_json(silent=True) or {}
    trips = dispatch_service.create_trips_for_order(current_user(), order_id, data.get("per_container", True),
                                                    data.get("leg_types"))
    return jsonify({"items": [trip_out(t) for t in trips]}), 201


@bp.post("/orders/import")
@api_auth(P.DISPATCH)
def import_orders():
    f = request.files.get("file")
    if f is None:
        raise Unprocessable("Thiếu file")
    return jsonify(report_v2.import_orders(current_user(), f.read(), request.args.get("commit") in ("1", "true")))


# ------------------------------------------------------------------ chuyến

class TripIn(BaseModel):
    order_id: int
    container_ids: list[int] = []
    legs: list[dict] | None = None
    leg_types: list[str] | None = None
    planned_start: datetime | None = None
    distance_km: float | None = None
    note: str | None = None


@bp.get("/trips")
@api_auth()
def board():
    stmt = dispatch_service.board_stmt(current_user(), request.args.get("status"), _arg_int("driver_id"),
                                       _arg_int("order_id"), _arg_date("date_from"), _arg_date("date_to"),
                                       request.args.get("q"), _arg_int("period_id"))
    return jsonify(paginate(stmt, trip_out))


@bp.post("/trips")
@api_auth(P.DISPATCH)
def create_trip():
    b = parse_body(TripIn)
    return jsonify(trip_out(dispatch_service.create_trip(current_user(), **b.model_dump()), full=True)), 201


@bp.get("/trips/<int:trip_id>")
@api_auth()
def get_trip(trip_id):
    user = current_user()
    t = dispatch_service.get_trip(user, trip_id)
    out = trip_out(t, full=user.role != "DRIVER")
    if user.role == "DRIVER":  # chuyến đã chuyển cho tài xế khác: tài xế cũ chỉ xem, không thao tác
        out["handed_over"] = t.driver_id != current_driver(user).id
    out["events"] = [event_out(e, attachment_service.list_for("TRIP_EVENT", e.id))
                     for e in dispatch_service.events(t)]
    return jsonify(out)


@bp.patch("/trips/<int:trip_id>")
@api_auth(P.DISPATCH)
def update_trip(trip_id):
    data = request.get_json(silent=True) or {}
    if data.get("planned_start"):
        data["planned_start"] = datetime.fromisoformat(data["planned_start"])
    return jsonify(trip_out(dispatch_service.update_trip(current_user(), trip_id, **data), full=True))


@bp.post("/trips/<int:trip_id>/<action>")
@api_auth()
def trip_action(trip_id, action):
    user, b = current_user(), request.get_json(silent=True) or {}
    s = dispatch_service
    if action == "assign":
        t = s.assign(user, trip_id, b.get("driver_id"), b.get("vehicle_id"), b.get("trailer_id"), b.get("version"),
                     bool(b.get("force")))
    elif action == "unassign":
        t = s.unassign(user, trip_id, b.get("reason"))
    elif action == "outsource":
        t = s.outsource(user, trip_id, b.get("partner_id"),
                        Decimal(str(b["partner_cost"])) if b.get("partner_cost") is not None else None, b.get("note"))
    elif action == "accept":
        t = s.respond(user, trip_id, True)
    elif action == "reject":
        t = s.respond(user, trip_id, False, b.get("reason"))
    elif action == "skip-leg":
        t = s.skip_leg(user, trip_id, b.get("leg_id"), b.get("reason", ""))
    elif action == "reassign":
        t = s.reassign_remaining(user, trip_id, b.get("driver_id"), b.get("vehicle_id"), b.get("reason", ""))
    elif action == "cancel":
        t = s.cancel_trip(user, trip_id, b.get("reason", ""))
    elif action == "approve":
        t = s.approve_trip(user, trip_id, b.get("version"))
    elif action == "revoke":
        t = s.revoke_trip(user, trip_id, b.get("reason", ""))
    elif action == "override":
        amt = b.get("amount")
        t = s.set_override(user, trip_id, Decimal(str(amt)) if amt not in (None, "") else None, b.get("reason"),
                           b.get("distance_km"))
    elif action == "pay-line":
        t = s.add_manual_line(user, trip_id, b.get("driver_id"), Decimal(str(b.get("amount", 0))),
                              b.get("description", ""))
    else:
        raise Unprocessable("Thao tác không hợp lệ")
    return jsonify(trip_out(t, full=True))


@bp.get("/trips/<int:trip_id>/pay-preview")
@api_auth(P.TRIP_APPROVE)
def pay_preview(trip_id):
    t = dispatch_service.get_trip(current_user(), trip_id)
    res = dispatch_service.preview_pay(t)
    return jsonify({"total": str(res.total), "missing": res.missing, "revenue": str(res.revenue) if res.revenue else None,
                    "lines": [{"driver_id": x.driver_id, "kind": x.kind, "description": x.description,
                               "amount": str(x.amount)} for x in res.lines]})


@bp.get("/dispatch/options")
@api_auth(P.DISPATCH)
def dispatch_options():
    """Danh sách lựa chọn cho form lệnh điều độ trên app: khách, hãng tàu, địa điểm, xe, romooc, loại cont."""
    from sqlalchemy import select

    from ...models import Customer, Location, ShippingLine

    def rows(stmt, fn):
        return [fn(x) for x in db.session.scalars(stmt)]

    return jsonify({
        "customers": rows(select(Customer).where(Customer.active.is_(True)).order_by(Customer.name),
                          lambda c: {"id": c.id, "label": c.name}),
        "shipping_lines": rows(select(ShippingLine).order_by(ShippingLine.code),
                               lambda x: {"id": x.id, "label": f"{x.code} · {x.name}"}),
        "locations": rows(select(Location).where(Location.active.is_(True)).order_by(Location.kind, Location.name),
                          lambda x: {"id": x.id, "label": x.name, "kind": x.kind, "address": x.address}),
        # xe / romooc: rảnh trước, ghi chú đang trong lệnh nào chưa xong / ca của ai / bảo trì
        **dispatch_service.equipment_board(),
        "sizes": ["20DC", "40DC", "40HC", "45HC", "20RF", "40RF", "20OT", "40OT", "20FR", "40FR"],
        "can_force": has_perm(current_user(), P.TRIP_APPROVE),
    })


@bp.get("/availability")
@api_auth(P.DISPATCH)
def availability():
    """Tài xế khả dụng cho bảng điều độ: theo chuyến (rảnh trước) hoặc theo ca (đang trong ca trước)."""
    from sqlalchemy import select

    from ...common.rbac import data_scope
    from ...models import Driver, DriverShift, ShiftStatus, Trailer, Trip, TripStatus, Vehicle

    user = current_user()
    trip_mode = dispatch_service.trip_mode()
    out = []
    for d in db.session.scalars(data_scope(user).apply(select(Driver).where(Driver.status == "ACTIVE")
                                                       .order_by(Driver.driver_code), Driver.id)):
        sh = db.session.scalar(select(DriverShift).where(DriverShift.driver_id == d.id,
                                                         DriverShift.status == ShiftStatus.OPEN))
        active = db.session.scalars(select(Trip.code).where(Trip.driver_id == d.id,
                                                            Trip.status.in_(TripStatus.ACTIVE))).all()
        vid, tid = dispatch_service.default_equipment(d.id)
        veh = db.session.get(Vehicle, vid) if vid else None
        trl = db.session.get(Trailer, tid) if tid else None
        problems = dispatch_service.availability_problems(d, veh, trl) + dispatch_service.leave_problems(d)
        if dispatch_service.need_shift() and not sh:
            problems.append("Chưa vào ca")
        out.append({"driver_id": d.id, "code": d.driver_code, "name": d.full_name, "on_shift": bool(sh),
                    "free": not active, "vehicle_id": vid, "plate": veh.license_plate if veh else None,
                    "trailer_id": tid, "trailer": trl.plate if trl else None, "active_trips": active,
                    "problems": problems})
    if trip_mode:
        out.sort(key=lambda x: (bool(x["problems"]), len(x["active_trips"]), x["code"]))
    else:
        out.sort(key=lambda x: (not x["on_shift"], len(x["active_trips"]), x["code"]))
    return jsonify({"items": out, "mode": "TRIP" if trip_mode else "SHIFT"})


# ------------------------------------------------------------------ ca, theo dõi

@bp.get("/shifts")
@api_auth(P.SHIFT_REVIEW, P.TRACK_VIEW, P.ATT_VIEW)
def list_shifts():
    stmt = shift_service.shifts_stmt(current_user(), _arg_date("date_from"), _arg_date("date_to"),
                                     request.args.get("status"), _arg_int("driver_id"))
    return jsonify(paginate(stmt, shift_out))


@bp.post("/shifts/<int:shift_id>/review")
@api_auth(P.SHIFT_REVIEW)
def review_shift(shift_id):
    b = request.get_json(silent=True) or {}
    return jsonify(shift_out(shift_service.review(current_user(), shift_id, bool(b.get("approve")), b.get("note"))))


@bp.post("/shifts/<int:shift_id>/force-close")
@api_auth(P.SHIFT_REVIEW)
def force_close(shift_id):
    b = request.get_json(silent=True) or {}
    at = datetime.fromisoformat(b["at"]) if b.get("at") else None
    return jsonify(shift_out(shift_service.force_close(current_user(), shift_id, b.get("note", ""), at)))


@bp.get("/tracking/live")
@api_auth(P.TRACK_VIEW)
def tracking_live():
    return jsonify({"items": shift_service.live_positions(current_user())})


@bp.get("/tracking/path")
@api_auth(P.TRACK_VIEW)
def tracking_path():
    return jsonify({"points": shift_service.track(current_user(), _arg_int("trip_id"), _arg_int("shift_id"))})


@bp.get("/dashboard/dispatch")
@api_auth()
def dispatch_dashboard():
    return jsonify(report_v2.dispatch_dashboard(current_user()))


# ------------------------------------------------------------------ cấu hình

@bp.get("/settings")
@api_auth(P.SETTINGS, P.PAYRULES)
def get_settings():
    return jsonify({"items": settings_service.all_settings()})


@bp.patch("/settings")
@api_auth(P.SETTINGS)
def put_settings():
    user = current_user()
    for k, v in (request.get_json(silent=True) or {}).items():
        settings_service.set_value(k, v, user.id)
    db.session.commit()
    return jsonify({"items": settings_service.all_settings()})


# ------------------------------------------------------------------ file

@bp.post("/attachments")
@api_auth()
def upload():
    f = request.files.get("file")
    if f is None:
        raise Unprocessable("Thiếu file (multipart field 'file')")
    return jsonify(attachment_out(attachment_service.save(current_user(), f.read(), f.filename))), 201


@bp.post("/doc-read")
@api_auth()
def doc_read():
    """Đọc hóa đơn / booking từ ảnh, PDF, XML hóa đơn điện tử, mã QR hoặc chữ app đã nhận dạng -> điền sẵn form."""
    from ...services import doc_reader

    f = request.files.get("file")
    return jsonify(doc_reader.read(request.form.get("kind") or "invoice", f.read() if f else None,
                                   f.filename if f else None, f.mimetype if f else None,
                                   qr=request.form.get("qr"), text=request.form.get("text")))


@bp.get("/attachments/<int:att_id>")
@api_auth()
def download(att_id):
    att, path = attachment_service.open_for(current_user(), att_id)
    with open(path, "rb") as fh:
        data = fh.read()
    return Response(data, mimetype=att.mime, headers={"Cache-Control": "private, max-age=3600",
                                                      "Content-Disposition": f'inline; filename="{att.filename}"'})


_unused = require_perm
