"""Web Admin v0.2: danh mục khai báo, đơn hàng, bảng điều độ, chuyến, ca, bản đồ, tạm ứng, chi phí, giải trừ,
thưởng phạt, nghỉ phép, ca trực, cấu hình, thông báo, báo cáo v2."""

from datetime import date, datetime, timedelta
from decimal import Decimal

from flask import Response, abort, flash, g, jsonify, redirect, render_template, request, send_file, url_for
from sqlalchemy import func, select, update

from ..common.audit import audit
from ..common.errors import AppError
from ..common.rbac import P, data_scope, has_perm
from ..common.timeutil import BUSINESS_TZ, business_date, utcnow
from ..extensions import db
from ..models import (
    AdvStatus,
    Customer,
    Driver,
    DriverShift,
    DutyShift,
    ExpenseCategory,
    ExpStatus,
    LeaveRequest,
    LegType,
    Location,
    MgrStatus,
    Notification,
    Order,
    OrderKind,
    OrderStatus,
    Partner,
    PayItem,
    PayrollPeriod,
    ReqStatus,
    ShiftStatus,
    ShippingLine,
    Trip,
    TripStatus,
    User,
)
from ..services import (
    attachment_service,
    cash_service,
    dispatch_service,
    report_v2,
    resources,
    settings_service,
    shift_service,
)
from . import bp
from .support import a_int, f_date, f_decimal, f_int, f_str, page, paged

EVENT_LABELS = {
    "CREATE": "Tạo chuyến", "ASSIGN": "Giao lệnh", "UNASSIGN": "Rút lệnh", "ACCEPT": "Tài xế nhận lệnh",
    "REJECT": "Tài xế từ chối", "ARRIVE": "Đến nơi", "DONE": "Hoàn thành chặng", "SKIP": "Bỏ chặng",
    "INCIDENT": "Sự cố", "CONTAINER": "Cập nhật số cont", "QUICK": "Lệnh điều độ nhanh", "LEG_ORDER": "Cập nhật lệnh hãng tàu", "REASSIGN": "Đổi tài xế", "OUTSOURCE": "Thuê xe ngoài", "CANCEL": "Hủy chuyến",
    "COMPLETE": "Hoàn thành chuyến", "APPROVE": "Duyệt chuyến", "REVOKE": "Thu hồi duyệt", "OVERRIDE": "Đặt tiền tay",
    "PAY_MANUAL": "Thêm khoản tiền", "UPDATE": "Sửa chuyến", "LOCK": "Khóa theo kỳ lương", "MESSAGE": "Tin nhắn",
}
# Nhóm hiển thị nhật ký: (biểu tượng, màu)
EVENT_KIND = {
    "MESSAGE": ("chat", "info"), "ARRIVE": ("pin", "info"), "DONE": ("tick", "ok"), "COMPLETE": ("tick", "ok"),
    "APPROVE": ("filecheck", "ok"), "ACCEPT": ("tick", "ok"), "ASSIGN": ("user", "brand"), "REASSIGN": ("user", "brand"),
    "UNASSIGN": ("user", "gray"), "OUTSOURCE": ("truck", "brand"), "CREATE": ("plus", "gray"), "QUICK": ("plus", "gray"),
    "LEG_ORDER": ("doc", "brand"), "CONTAINER": ("box", "gray"), "UPDATE": ("sliders", "gray"),
    "REJECT": ("warning", "err"), "INCIDENT": ("warning", "err"), "CANCEL": ("warning", "err"), "SKIP": ("warning", "warn"),
    "REVOKE": ("history", "warn"), "OVERRIDE": ("coins", "warn"), "PAY_MANUAL": ("coins", "warn"), "LOCK": ("lock", "gray"),
}


STATUS_VI = {"OPEN": "Đang mở", "CLOSED": "Đã đóng", "NEW": "Mới", "IN_PROGRESS": "Đang chạy", "DONE": "Xong",
             "CANCELLED": "Đã hủy", "PENDING": "Chờ duyệt", "APPROVED": "Đã duyệt", "REJECTED": "Từ chối"}


@bp.app_context_processor
def _v2_labels():
    from ..models import LegStatus

    return {"LegType": LegType, "LegStatus": LegStatus, "ExpStatus": ExpStatus, "EVENT_LABELS": EVENT_LABELS,
            "ST": STATUS_VI}


@bp.app_template_filter("dtl")
def dtl(v):
    """Giá trị cho <input type=datetime-local> theo giờ VN."""
    return v.astimezone(BUSINESS_TZ).strftime("%Y-%m-%dT%H:%M") if v else ""


def _back(default_ep="admin.dashboard", **kw):
    return redirect(request.referrer or url_for(default_ep, **kw))


def _dt(name):
    v = f_str(name)
    if not v:
        return None
    try:
        return datetime.fromisoformat(v).replace(tzinfo=BUSINESS_TZ)
    except ValueError as exc:
        raise AppError(f"{name}: ngày giờ không hợp lệ", status=422) from exc


def _drivers():
    return db.session.scalars(data_scope(g.user).apply(select(Driver).where(Driver.status == "ACTIVE")
                                                       .order_by(Driver.driver_code), Driver.id)).all()


def _a_date(name, default=None):
    v = request.args.get(name)
    try:
        return date.fromisoformat(v) if v else default
    except ValueError:
        return default


# ================================================================== danh mục khai báo

RES_GROUPS = [
    ("Vận hành", ["customers", "partners", "shipping-lines", "locations"]),
    ("Đội xe", ["trailers", "documents", "maintenances"]),
    ("Tiền & lương", ["trip-rates", "surcharge-rules", "expense-categories", "salary-profiles", "allowance-types",
                      "driver-allowances"]),
]


@bp.route("/r")
@page()
def res_index():
    groups = [(g_, [resources.RESOURCES[n] for n in names if has_perm(g.user, resources.RESOURCES[n].view_perm)])
              for g_, names in RES_GROUPS]
    return render_template("admin/res_index.html", groups=[x for x in groups if x[1]])


@bp.route("/r/<name>", methods=["GET", "POST"])
@page()
def res_list(name):
    r = resources.get_resource(name)
    if not has_perm(g.user, r.view_perm):
        abort(403)
    if request.method == "POST":
        if request.form.get("action") == "delete":
            resources.delete(r, g.user, f_int("id", True))
            flash("Đã xóa", "success")
            return redirect(url_for("admin.res_list", name=name))
        if request.form.get("action") == "vn_seed" and name in ("locations", "shipping-lines"):
            if not has_perm(g.user, r.edit_perm):
                abort(403)
            from ..services import vn_catalog

            n_sl, n_loc = vn_catalog.seed(db.session.connection())
            db.session.commit()
            audit("catalog.vn_seed", "catalog", None, after={"shipping_lines": n_sl, "locations": n_loc})
            db.session.commit()
            flash(f"Đã thêm {n_sl} hãng tàu, {n_loc} cảng / depot (mục đã có được giữ nguyên)", "success")
            return redirect(url_for("admin.res_list", name=name))
        if request.form.get("action") == "geocode" and name == "locations":
            if not has_perm(g.user, r.edit_perm):
                abort(403)
            from ..services import quote_service

            found, tried = quote_service.geocode_missing(limit=12)
            flash(f"Tìm được tọa độ cho {found}/{tried} địa điểm (mỗi lần tối đa 12 điểm; kiểm tra lại trên bản đồ "
                  "và chỉnh bán kính cho đúng cổng bãi)", "success" if found else "error")
            return redirect(url_for("admin.res_list", name=name, **{k: v for k, v in request.args.items()}))
        data = {}
        for f in r.fields:
            if f.kind == "bool":
                data[f.name] = request.form.get(f.name) == "on"
            elif f.name in request.form:
                data[f.name] = request.form.get(f.name)
        obj_id = f_int("id")
        if obj_id:
            resources.update(r, g.user, obj_id, data)
        else:
            resources.create(r, g.user, data)
        flash("Đã lưu", "success")
        return redirect(url_for("admin.res_list", name=name, **{k: v for k, v in request.args.items() if k != "edit"}))
    filters = {k: request.args.get(k) for k in r.filters}
    data = paged(resources.list_stmt(r, g.user, request.args.get("q"), filters), per_page=50)
    rows = [resources.to_dict(r, o) for o in data["items"]]
    edit = resources.to_dict(r, resources.get(r, g.user, a_int("edit"))) if a_int("edit") else None
    opts = {f.name: resources.options(r, f) for f in r.fields if f.kind == "fk"}
    return render_template("admin/res_list.html", r=r, rows=rows, data=data, edit=edit, opts=opts,
                           can_edit=has_perm(g.user, r.edit_perm), filters=filters)


# ================================================================== đơn hàng

@bp.route("/orders", methods=["GET", "POST"])
@page(P.DISPATCH, P.REPORT_VIEW)
def orders():
    if request.method == "POST":
        if request.form.get("action") == "import":
            f = request.files.get("file")
            if not f:
                raise AppError("Chọn file", status=422)
            res = report_v2.import_orders(g.user, f.read(), request.form.get("commit") == "1")
            if res.get("committed"):
                flash(f"Đã nhập {res['total']} dòng, {res['orders']} đơn", "success")
                return redirect(url_for("admin.orders"))
            return render_template("admin/order_import.html", res=res)
        o = dispatch_service.create_order(
            g.user, f_str("kind", True), f_str("ref_no", True), f_int("customer_id", True),
            shipping_line_id=f_int("shipping_line_id"), vessel=f_str("vessel"), cutoff_si=_dt("cutoff_si"),
            cutoff_cy=_dt("cutoff_cy"), storage_deadline=f_date("storage_deadline"),
            empty_return_deadline=f_date("empty_return_deadline"), note=f_str("note"))
        flash(f"Đã tạo đơn {o.ref_no}", "success")
        return redirect(url_for("admin.order_detail", order_id=o.id))
    stmt = select(Order).order_by(Order.id.desc())
    for k in ("status", "kind"):
        if request.args.get(k):
            stmt = stmt.where(getattr(Order, k) == request.args[k])
    if request.args.get("q"):
        stmt = stmt.where(Order.ref_no.ilike(f"%{request.args['q']}%"))
    return render_template("admin/orders.html", data=paged(stmt), OrderKind=OrderKind, OrderStatus=OrderStatus,
                           customers=db.session.scalars(select(Customer).where(Customer.active.is_(True))
                                                        .order_by(Customer.name)).all(),
                           lines=db.session.scalars(select(ShippingLine).order_by(ShippingLine.code)).all())


@bp.route("/dispatch/new", methods=["GET", "POST"])
@page(P.DISPATCH)
def dispatch_new():
    """Lệnh điều độ một bước: booking xuất / bill nhập + container + điểm + giao tài xế."""
    if request.method == "POST":
        conts = []
        sizes = request.form.getlist("c_size")
        for i, size in enumerate(sizes):
            if not size:
                continue
            def pick(name, i=i):
                vals = request.form.getlist(name)
                return (vals[i].strip() if i < len(vals) else "") or None
            qty, no, w = pick("c_qty"), pick("c_no"), pick("c_weight")
            conts.append({"size_type": size, "qty": int(qty) if qty else 1, "container_no": no,
                          "weight_kg": int(w) if w else None})
        km = f_str("distance_km")

        def leg_order(prefix):
            info = {"no": f_str(prefix + "_no"), "pin": f_str(prefix + "_pin"), "expires_at": _dt(prefix + "_exp")}
            return info if any(info.values()) else None

        def files(name):
            return [attachment_service.save(g.user, f.read(), f.filename).id
                    for f in request.files.getlist(name) if f and f.filename]

        r = dispatch_service.quick_dispatch(
            g.user, f_str("kind", True), f_str("ref_no", True), f_int("customer_id", True), conts,
            shipping_line_id=f_int("shipping_line_id"), vessel=f_str("vessel"), cutoff_cy=_dt("cutoff_cy"),
            empty_return_deadline=f_date("empty_return_deadline"), storage_deadline=f_date("storage_deadline"),
            loc_a_id=f_int("loc_a_id"), loc_b_id=f_int("loc_b_id"), loc_c_id=f_int("loc_c_id"),
            planned_start=_dt("planned_start"), per_container=request.form.get("per_container") != "0",
            driver_id=f_int("driver_id"), vehicle_id=f_int("vehicle_id"), trailer_id=f_int("trailer_id"),
            force=request.form.get("force") == "1", distance_km=float(km) if km else None, note=f_str("note"),
            pickup_order=leg_order("po"), drop_order=leg_order("do"), pickup_files=files("po_file"),
            drop_files=files("do_file"))
        o = r["order"]
        if qid := f_int("quote_id"):  # lệnh tạo từ báo giá khách đã đồng ý
            from ..services import quote_service

            quote_service.mark_ordered(g.user, qid, o.id)
            db.session.commit()
        msg = f"Đã tạo lệnh {o.ref_no}: {len(r['trips'])} chuyến"
        if r["assigned"]:
            msg += f", đã giao {len(r['assigned'])} chuyến cho tài xế (tài xế nhận thông báo trên app)"
        flash(msg, "success")
        for p_ in r["problems"]:
            flash("Chưa giao được " + p_, "error")
        return redirect(url_for("admin.order_detail", order_id=o.id))
    on_shift = {sh.driver_id: sh for sh in db.session.scalars(select(DriverShift).where(
        DriverShift.status == ShiftStatus.OPEN))}
    busy = dict(db.session.execute(select(Trip.driver_id, func.count()).where(
        Trip.driver_id.isnot(None), Trip.status.in_(TripStatus.ACTIVE)).group_by(Trip.driver_id)).all())
    return render_template(
        "admin/dispatch_new.html", OrderKind=OrderKind, pre=_prefill_from_quote(a_int("quote")), drivers=_drivers(), on_shift=on_shift, busy=busy,
        on_leave=dispatch_service.on_leave_ids(),
        trip_mode=dispatch_service.trip_mode(),
        customers=db.session.scalars(select(Customer).where(Customer.active.is_(True)).order_by(Customer.name)).all(),
        lines=db.session.scalars(select(ShippingLine).order_by(ShippingLine.code)).all(),
        locations=db.session.scalars(select(Location).where(Location.active.is_(True))
                                     .order_by(Location.kind, Location.name)).all(),
        equip=dispatch_service.equipment_board(),
        sizes=["20DC", "40DC", "40HC", "45HC", "20RF", "40RF", "20OT", "40OT", "20FR", "40FR"])


def _prefill_from_quote(qid: int | None) -> dict | None:
    """Điền sẵn lệnh điều độ từ báo giá khách đã đồng ý: khách, loại, điểm đi / đến, container, km, ghi chú."""
    from ..models import QuoteRequest, QuoteStatus

    q = db.session.get(QuoteRequest, qid) if qid else None
    if not q or q.status != QuoteStatus.ACCEPTED:
        return None
    o, d = q.origin_location_id, q.dest_location_id
    locs = {"loc_b_id": o, "loc_c_id": d} if q.kind == OrderKind.EXPORT else {"loc_a_id": o, "loc_b_id": d}
    return {"quote_id": q.id, "code": q.code, "kind": q.kind, "customer_id": q.customer_id,
            "containers": q.containers or [], "distance_km": q.km_for_price or q.route_km,
            "locs": {k: v for k, v in locs.items() if v},
            "missing": [x for x, v in (("khách hàng", q.customer_id), ("điểm lấy hàng", o), ("điểm giao hàng", d)) if not v],
            "note": f"Theo báo giá {q.code}: {q.origin_text} → {q.dest_text}"[:255]}


@bp.route("/orders/<int:order_id>", methods=["GET", "POST"])
@page(P.DISPATCH, P.REPORT_VIEW)
def order_detail(order_id):
    o = db.session.get(Order, order_id) or abort(404)
    if request.method == "POST":
        act = request.form.get("action")
        if act == "container":
            for _ in range(max(f_int("count") or 1, 1)):
                dispatch_service.add_container(g.user, o.id, f_str("size_type", True), f_str("container_no"),
                                               f_str("seal_no"), f_int("weight_kg"), f_int("loc_a_id"),
                                               f_int("loc_b_id"), f_int("loc_c_id"), note=f_str("note"))
            flash("Đã thêm container", "success")
        elif act == "update_container":
            dispatch_service.update_container(g.user, f_int("container_id", True), container_no=f_str("container_no"),
                                              seal_no=f_str("seal_no"), weight_kg=f_int("weight_kg"))
            flash("Đã cập nhật", "success")
        elif act == "trips":
            lts = request.form.getlist("leg_types") or None
            ts = dispatch_service.create_trips_for_order(g.user, o.id, request.form.get("per_container") == "1", lts)
            flash(f"Đã tạo {len(ts)} chuyến", "success")
        elif act == "update":
            dispatch_service.update_order(g.user, o.id, cutoff_cy=_dt("cutoff_cy"), cutoff_si=_dt("cutoff_si"),
                                          vessel=f_str("vessel"), note=f_str("note"))
            flash("Đã lưu", "success")
        elif act == "cancel":
            dispatch_service.cancel_order(g.user, o.id, f_str("reason", True))
            flash("Đã hủy đơn", "success")
        return redirect(url_for("admin.order_detail", order_id=o.id))
    trips = db.session.scalars(dispatch_service.board_stmt(g.user, order_id=o.id)).all()
    return render_template("admin/order_detail.html", o=o, trips=trips, OrderKind=OrderKind, LegType=LegType,
                           OrderStatus=OrderStatus, TripStatus=TripStatus,
                           locations=db.session.scalars(select(Location).where(Location.active.is_(True))
                                                        .order_by(Location.name)).all())


# ================================================================== điều độ / chuyến

@bp.route("/trips")
@page(P.DISPATCH, P.TRIP_APPROVE, P.TRACK_VIEW, P.ATT_VIEW)
def trips():
    stmt = dispatch_service.board_stmt(g.user, request.args.get("status"), a_int("driver_id"), a_int("order_id"),
                                       _a_date("date_from"), _a_date("date_to"), request.args.get("q"))
    avail = []
    if has_perm(g.user, P.DISPATCH):
        for d in _drivers():
            sh = dispatch_service.open_shift(d.id)
            n = db.session.scalar(select(func.count()).where(dispatch_service.Trip.driver_id == d.id,
                                                             dispatch_service.Trip.status.in_(TripStatus.ACTIVE)))
            avail.append({"d": d, "shift": sh, "active": n})
    return render_template("admin/trips.html", data=paged(stmt, 40), TripStatus=TripStatus, avail=avail,
                           drivers=_drivers(),
                           dash=report_v2.dispatch_dashboard(g.user) if any(
                               has_perm(g.user, p) for p in (P.DISPATCH, P.TRACK_VIEW, P.TRIP_APPROVE)) else None)


@bp.route("/trips/<int:trip_id>", methods=["GET", "POST"])
@page(P.DISPATCH, P.TRIP_APPROVE, P.TRACK_VIEW, P.ATT_VIEW)
def trip_detail(trip_id):
    t = dispatch_service.get_trip(g.user, trip_id)
    if request.method == "POST":
        act, s = request.form.get("action"), dispatch_service
        ver = f_int("version")
        if act == "assign":
            s.assign(g.user, t.id, f_int("driver_id", True), f_int("vehicle_id"), f_int("trailer_id"), ver,
                     request.form.get("force") == "1")
        elif act == "unassign":
            s.unassign(g.user, t.id, f_str("reason"))
        elif act == "outsource":
            s.outsource(g.user, t.id, f_int("partner_id", True), f_decimal("partner_cost"), f_str("note"))
        elif act == "milestone":
            s.milestone(g.user, t.id, f_int("leg_id", True), f_str("kind", True).upper(), note=f_str("note"),
                        client_at=_dt("at"))
        elif act == "skip":
            s.skip_leg(g.user, t.id, f_int("leg_id", True), f_str("reason", True))
        elif act == "leg_order":
            ids = [attachment_service.save(g.user, f.read(), f.filename).id
                   for f in request.files.getlist("files") if f and f.filename]
            s.set_leg_order(g.user, t.id, f_int("leg_id", True),
                            {"no": f_str("order_no"), "pin": f_str("order_pin"), "expires_at": _dt("order_exp"),
                             "note": f_str("order_note")}, location_id=f_int("location_id"), attachment_ids=ids)
        elif act == "reassign":
            s.reassign_remaining(g.user, t.id, f_int("driver_id", True), f_int("vehicle_id"), f_str("reason", True))
        elif act == "cancel":
            s.cancel_trip(g.user, t.id, f_str("reason", True))
        elif act == "approve":
            s.approve_trip(g.user, t.id, ver)
        elif act == "revoke":
            s.revoke_trip(g.user, t.id, f_str("reason", True))
        elif act == "override":
            km = f_str("distance_km")
            s.set_override(g.user, t.id, f_decimal("amount"), f_str("reason"), float(km) if km else None)
        elif act == "pay_line":
            s.add_manual_line(g.user, t.id, f_int("driver_id"), f_decimal("amount", True), f_str("description", True))
        elif act == "note":
            s.update_trip(g.user, t.id, version=ver, dispatch_note=f_str("note"))
        elif act == "message":
            s.post_message(g.user, t.id, request.form.get("text", ""))
            flash("Đã gửi tin nhắn cho tài xế" if t.driver_id else "Đã ghi vào nhật ký chuyến", "success")
            return redirect(url_for("admin.trip_detail", trip_id=t.id) + "#activity")
        else:
            abort(400)
        flash("Đã lưu lệnh – tài xế đã nhận thông báo" if act == "leg_order" and t.driver_id else "Đã cập nhật chuyến",
              "success")
        return redirect(url_for("admin.trip_detail", trip_id=t.id))
    evs = [(e, attachment_service.list_for("TRIP_EVENT", e.id)) for e in dispatch_service.events(t)]
    feed: list[tuple[str, list]] = []  # nhật ký mới nhất trước, nhóm theo ngày
    for e, photos in reversed(evs):
        day = e.at.astimezone(BUSINESS_TZ).date()
        label = "Hôm nay" if day == business_date() else (
            "Hôm qua" if day == business_date() - timedelta(days=1) else day.strftime("%d/%m/%Y"))
        if not feed or feed[-1][0] != label:
            feed.append((label, []))
        feed[-1][1].append((e, photos, EVENT_KIND.get(e.event_type, ("info", "gray"))))
    preview = dispatch_service.preview_pay(t) if t.status == TripStatus.COMPLETED else None
    exps = db.session.scalars(select(cash_service.Expense).where(cash_service.Expense.trip_id == t.id)
                              .order_by(cash_service.Expense.id)).all()
    exp_files = {e.id: attachment_service.list_for("EXPENSE", e.id) for e in exps}
    exp_total = sum((e.total for e in exps if e.status != ExpStatus.REJECTED), Decimal(0))
    leg_files = {lg.id: attachment_service.list_for("LEG_ORDER", lg.id) for lg in t.legs
                 if lg.leg_type in LegType.ORDER_LABELS}
    return render_template("admin/trip_detail.html", t=t, evs=evs, feed=feed, preview=preview, exps=exps, exp_files=exp_files,
                           leg_files=leg_files, locations=db.session.scalars(
                               select(Location).where(Location.active.is_(True)).order_by(Location.name)).all(),
                           exp_total=exp_total, TripStatus=TripStatus,
                           LegType=LegType, drivers=_drivers(),
                           equip=dispatch_service.equipment_board(exclude_trip_id=t.id),
                           partners=db.session.scalars(select(Partner).where(Partner.active.is_(True))).all(),
                           problems={d.id: dispatch_service.availability_problems(d, None, None)
                                     + dispatch_service.leave_problems(d) for d in _drivers()},
                           on_leave=dispatch_service.on_leave_ids())


@bp.route("/attachments/<int:att_id>")
@page()
def attachment(att_id):
    att, path = attachment_service.open_for(g.user, att_id)
    return send_file(path, mimetype=att.mime, download_name=att.filename, max_age=3600)


# ================================================================== ca làm việc, theo dõi

@bp.route("/shifts", methods=["GET", "POST"])
@bp.route("/shifts/<int:shift_id>", methods=["GET", "POST"])
@page(P.SHIFT_REVIEW, P.TRACK_VIEW, P.ATT_VIEW)
def shifts(shift_id=None):
    if request.method == "POST":
        sid, act = f_int("shift_id", True), request.form.get("action")
        if act == "close":
            shift_service.force_close(g.user, sid, f_str("note", True), _dt("at"))
        else:
            shift_service.review(g.user, sid, act == "approve", f_str("note"))
        flash("Đã xử lý ca", "success")
        return _back("admin.shifts")
    stmt = shift_service.shifts_stmt(g.user, _a_date("date_from"), _a_date("date_to"), request.args.get("status"),
                                     a_int("driver_id"))
    if shift_id:  # mở từ thông báo: chỉ ca đó (vẫn theo phạm vi người xem)
        stmt = stmt.where(DriverShift.id == shift_id)
    data = paged(stmt, 40)
    last = {s.id: shift_service.last_activity(s) for s in data["items"] if s.status == ShiftStatus.OPEN}
    return render_template("admin/shifts.html", data=data, ShiftStatus=ShiftStatus, drivers=_drivers(), last=last)


@bp.route("/tracking")
@page(P.TRACK_VIEW)
def tracking():
    return render_template("admin/tracking.html")


@bp.route("/tracking.json")
@page(P.TRACK_VIEW)
def tracking_json():
    if a_int("trip_id") or a_int("shift_id"):
        return jsonify({"points": shift_service.track(g.user, a_int("trip_id"), a_int("shift_id"))})
    return jsonify({"items": shift_service.live_positions(g.user)})


@bp.route("/duty", methods=["GET", "POST"])
@page(P.DUTY)
def duty():
    if not settings_service.get("dispatch.duty_enabled"):  # công ty không dùng ca trực điều độ
        return render_template("admin/duty_off.html")
    if request.method == "POST":
        if request.form.get("action") == "handover":
            shift_service.handover(g.user, f_int("duty_id", True), f_str("note", True), f_int("to_user_id"))
            flash("Đã giao ca", "success")
        else:
            shift_service.open_duty(g.user, f_date("work_date", True), f_str("name", True), _dt("starts_at"),
                                    _dt("ends_at"), f_int("lead_user_id", True), f_int("team_id"))
            flash("Đã mở ca trực", "success")
        return redirect(url_for("admin.duty"))
    rows = db.session.scalars(select(DutyShift).order_by(DutyShift.starts_at.desc()).limit(60)).all()
    leads = db.session.scalars(select(User).where(User.role.in_(["SHIFT_LEAD", "MANAGER", "DISPATCHER"]),
                                                  User.status == "ACTIVE").order_by(User.full_name)).all()
    return render_template("admin/duty.html", rows=rows, leads=leads, users={u.id: u for u in leads},
                           today=business_date())


# ================================================================== tạm ứng / chi phí / giải trừ

@bp.route("/advances", methods=["GET", "POST"])
@bp.route("/advances/<int:adv_id>", methods=["GET", "POST"])
@page(P.ADV_APPROVE, P.CASH, P.SETTLEMENT, P.EXPENSE_VIEW)
def advances(adv_id=None):
    if request.method == "POST":
        act = request.form.get("action")
        if act == "create":
            cash_service.request_advance(g.user, f_decimal("amount", True), f_str("purpose", True), f_str("reason"),
                                         driver_id=f_int("driver_id", True))
        elif act in ("approve", "reject"):
            cash_service.decide_advance(g.user, f_int("id", True), act == "approve", f_str("note"))
        elif act == "pay":
            cash_service.pay_advance(g.user, f_int("id", True), f_str("method") or "CASH", f_str("ref"))
        flash("Đã cập nhật tạm ứng", "success")
        return _back("admin.advances")
    stmt = cash_service.advances_stmt(g.user, request.args.get("status"), a_int("driver_id"))
    if adv_id:  # mở từ thông báo
        from ..models import Advance

        stmt = stmt.where(Advance.id == adv_id)
    return render_template("admin/advances.html", data=paged(stmt, 40), AdvStatus=AdvStatus, drivers=_drivers())


@bp.route("/expenses", methods=["GET", "POST"])
@page(P.EXPENSE_VIEW, P.EXPENSE_REVIEW, P.EXPENSE_MGR)
def expenses():
    if request.method == "POST":
        act = request.form.get("action")
        if act in ("mgr_approve", "mgr_reject"):
            cash_service.mgr_decide_expense(g.user, f_int("id", True), act == "mgr_approve", f_str("note"))
            flash("Đã ghi nhận ý kiến quản lý", "success")
            return _back("admin.expenses")
        if act == "create":
            cash_service.create_expense(
                g.user, f_int("category_id", True), f_date("spent_on", True), total=f_decimal("total", True),
                vat_rate=f_decimal("vat_rate") or Decimal(0), trip_id=f_int("trip_id"),
                invoice_no=f_str("invoice_no"), invoice_date=f_date("invoice_date"),
                supplier_name=f_str("supplier_name"), supplier_tax_code=f_str("supplier_tax_code"),
                payment_source=f_str("payment_source") or "COMPANY", note=f_str("note"), driver_id=f_int("driver_id"))
        else:
            cash_service.review_expense(g.user, f_int("id", True), act == "approve", f_str("note"),
                                        invoice_no=f_str("invoice_no"), supplier_tax_code=f_str("supplier_tax_code"))
        flash("Đã lưu chi phí", "success")
        return _back("admin.expenses")
    stmt = cash_service.expenses_stmt(g.user, request.args.get("status"), a_int("driver_id"), a_int("trip_id"),
                                      _a_date("date_from"), _a_date("date_to"))
    if request.args.get("mgr"):
        stmt = stmt.where(cash_service.Expense.mgr_status == request.args["mgr"])
    if request.args.get("doc") in ("invoice", "no_invoice"):
        stmt = stmt.where(cash_service.Expense.has_invoice.is_(request.args["doc"] == "invoice"))
    data = paged(stmt, 40)
    photos = {e.id: attachment_service.list_for("EXPENSE", e.id) for e in data["items"]}
    return render_template("admin/expenses.html", data=data, photos=photos, ExpStatus=ExpStatus, drivers=_drivers(),
                           MgrStatus=MgrStatus,
                           cats=db.session.scalars(select(ExpenseCategory).where(ExpenseCategory.active.is_(True))
                                                   .order_by(ExpenseCategory.name)).all(), today=business_date())


@bp.route("/settlement-requests")
@page(P.SETTLEMENT, P.EXPENSE_VIEW, P.EXPENSE_MGR)
def settlement_requests():
    stmt = cash_service.requests_stmt(g.user, request.args.get("status", ReqStatus.SUBMITTED if
                                                                has_perm(g.user, P.SETTLEMENT) else ""),
                                      a_int("driver_id"))
    return render_template("admin/settlement_requests.html", data=paged(stmt, 40), ReqStatus=ReqStatus,
                           drivers=_drivers())


@bp.route("/settlement-requests/<int:req_id>", methods=["GET", "POST"])
@page(P.SETTLEMENT, P.EXPENSE_VIEW, P.EXPENSE_MGR)
def settlement_request_detail(req_id):
    r = cash_service.get_request(g.user, req_id)
    if request.method == "POST":
        act = request.form.get("action")
        if act in ("approve", "reject"):
            cash_service.review_expense(g.user, f_int("id", True), act == "approve", f_str("note"),
                                        invoice_no=f_str("invoice_no"), supplier_tax_code=f_str("supplier_tax_code"))
            flash("Đã kiểm tra khoản chi phí", "success")
        elif act in ("mgr_approve", "mgr_reject"):
            cash_service.mgr_decide_expense(g.user, f_int("id", True), act == "mgr_approve", f_str("note"))
            flash("Đã ghi nhận ý kiến quản lý", "success")
        elif act == "settle":
            r = cash_service.settle_request(g.user, r.id, f_str("resolution") or "CARRY", f_str("note"))
            flash(f"Đã giải trừ theo phiếu {r.code} ({r.settlement.code})", "success")
        elif act == "return":
            cash_service.return_request(g.user, r.id, f_str("note") or "")
            flash("Đã trả lại phiếu cho tài xế", "success")
        return redirect(url_for("admin.settlement_request_detail", req_id=req_id))
    files = {e.id: attachment_service.list_for("EXPENSE", e.id) for e in r.expenses}
    from ..services import settlement_service

    return render_template("admin/settlement_request_detail.html", r=r, files=files,
                           checks=settlement_service.expense_checks(r.trip, list(r.expenses), files),
                           req_files=attachment_service.list_for("SETTLEMENT_REQ", r.id), ExpStatus=ExpStatus,
                           MgrStatus=MgrStatus, ReqStatus=ReqStatus,
                           balance=cash_service.ledger_balance(r.driver_id))


@bp.route("/settlement-requests/<int:req_id>/print")
@page(P.SETTLEMENT, P.EXPENSE_VIEW, P.EXPENSE_MGR)
def settlement_request_print(req_id):
    r = cash_service.get_request(g.user, req_id)
    return render_template("admin/settlement_request_print.html", r=r, ExpStatus=ExpStatus, MgrStatus=MgrStatus,
                           now=business_date())


@bp.route("/ledger")
@page(P.SETTLEMENT, P.CASH, P.REPORT_VIEW)
def ledger():
    return render_template("admin/ledger.html", rows=report_v2.ledger_summary(g.user))


@bp.route("/ledger/<int:driver_id>", methods=["GET", "POST"])
@page(P.SETTLEMENT, P.CASH, P.REPORT_VIEW)
def ledger_detail(driver_id):
    d = db.session.get(Driver, driver_id) or abort(404)
    if not data_scope(g.user).allows_driver(d):
        abort(404)
    if request.method == "POST":
        if request.form.get("action") == "settle":
            ids = [int(x) for x in request.form.getlist("expense_ids")]
            s = cash_service.create_settlement(g.user, d.id, ids, f_str("resolution") or "CARRY", f_str("note"))
            flash(f"Đã giải trừ {s.code}", "success")
        else:
            cash_service.record_cash(g.user, d.id, f_decimal("amount", True), f_str("direction", True),
                                     f_str("note", True))
            flash("Đã ghi nhận thu / chi", "success")
        return redirect(url_for("admin.ledger_detail", driver_id=d.id))
    entries = db.session.scalars(cash_service.ledger_stmt(g.user, d.id).limit(300)).all()
    open_exps = db.session.scalars(cash_service.expenses_stmt(g.user, ExpStatus.APPROVED, d.id)
                                   .where(cash_service.Expense.payment_source != "COMPANY")).all()
    sets = db.session.scalars(cash_service.settlements_stmt(g.user, d.id).limit(50)).all()
    return render_template("admin/ledger_detail.html", d=d, entries=entries, open_exps=open_exps, sets=sets,
                           balance=cash_service.ledger_balance(d.id))


# ================================================================== thưởng phạt, nghỉ phép

@bp.route("/pay-items", methods=["GET", "POST"])
@page(P.PAYITEM_CREATE, P.PAYITEM_APPROVE, P.PAYROLL_VIEW)
def pay_items():
    if request.method == "POST":
        act = request.form.get("action")
        if act == "create":
            cash_service.create_pay_item(g.user, f_int("driver_id", True), f_int("period_id", True),
                                         f_str("kind", True), f_decimal("amount", True), f_str("reason", True),
                                         request.form.get("taxable") == "on", f_int("trip_id"))
        else:
            cash_service.decide_pay_item(g.user, f_int("id", True), act == "approve")
        flash("Đã lưu", "success")
        return _back("admin.pay_items")
    stmt = data_scope(g.user).apply(select(PayItem), PayItem.driver_id).order_by(PayItem.id.desc())
    if a_int("period_id"):
        stmt = stmt.where(PayItem.period_id == a_int("period_id"))
    periods = db.session.scalars(select(PayrollPeriod).order_by(PayrollPeriod.start_date.desc()).limit(12)).all()
    return render_template("admin/pay_items.html", data=paged(stmt, 40), drivers=_drivers(), periods=periods)


@bp.route("/leaves", methods=["GET", "POST"])
@page(P.LEAVE_APPROVE, P.ATT_VIEW)
def leaves():
    if request.method == "POST":
        if request.form.get("action") == "create":
            shift_service.request_leave(g.user, f_date("date_from", True), f_date("date_to", True),
                                        f_str("leave_type", True), f_str("reason"), f_int("driver_id", True))
        else:
            shift_service.decide_leave(g.user, f_int("id", True), request.form.get("action") == "approve")
        flash("Đã lưu", "success")
        return _back("admin.leaves")
    stmt = data_scope(g.user).apply(select(LeaveRequest), LeaveRequest.driver_id).order_by(LeaveRequest.id.desc())
    return render_template("admin/leaves.html", data=paged(stmt, 40), drivers=_drivers())


# ================================================================== cấu hình, thông báo

@bp.route("/settings", methods=["GET", "POST"])
@page(P.SETTINGS, P.PAYRULES)
def settings():
    from ..modules import enabled_any, setting_modules

    # ẩn cấu hình thuộc module công ty chưa dùng (console tắt); dòng bị ẩn không gửi lên nên giữ nguyên giá trị
    items = [i for i in settings_service.all_settings() if i["group"] not in settings_service.UI_GROUPS
             and (not (mods := setting_modules(i["key"], i["group"])) or enabled_any(*mods))]
    if request.method == "POST":
        if not has_perm(g.user, P.SETTINGS):
            abort(403)
        for it in items:
            k = it["key"]
            if k not in request.form:
                continue
            if it["kind"] == "bool":
                v = "on" in request.form.getlist(k)
            elif it["kind"] == "list" and k == "trip.photo_required_legs":  # ô chọn theo loại chặng
                v = [x for x in request.form.getlist(k) if x]
            elif it["kind"] == "list":
                v = [x.strip() for x in (request.form.get(k) or "").split(",") if x.strip()]
            elif it["kind"] == "brackets":
                v = request.form.get(k) or ""
                if v.strip() == "\n".join(f"{a}, {b}" for a, b in it["value"]).strip():
                    continue
                settings_service.set_value(k, v, g.user.id)
                continue
            elif it["kind"] == "json":
                import json

                try:
                    v = json.loads(request.form.get(k) or "null")
                except ValueError as exc:
                    raise AppError(f"{it['description']}: dữ liệu không đúng định dạng", status=422) from exc
            else:
                v = request.form.get(k)
            if v != it["value"]:
                settings_service.set_value(k, v, g.user.id)
        db.session.commit()
        flash("Đã lưu cấu hình", "success")
        return redirect(url_for("admin.settings"))
    groups: dict[str, list] = {}
    for it in items:
        groups.setdefault(it["group"], []).append(it)
    from ..services.doc_reader import ai_key_configured

    return render_template("admin/settings.html", groups=groups, doc_ai_key=ai_key_configured())


@bp.route("/branding", methods=["GET", "POST"])
@page(P.SETTINGS)
def branding():
    """Giao diện & thông báo: tên, logo, màu, kiểu thanh menu, thanh thông báo hệ thống (web + app)."""
    from ..services import branding_service

    if request.method == "POST":
        act = request.form.get("action")
        if act == "logo":
            f = request.files.get("logo")
            branding_service.save_logo(f.read() if f else b"", g.user.id)
            flash("Đã cập nhật logo", "success")
        elif act == "logo_remove":
            branding_service.remove_logo(g.user.id)
            flash("Đã gỡ logo", "success")
        elif act == "reset":
            for k in ("brand.primary", "brand.accent", "brand.sidebar"):
                settings_service.set_value(k, settings_service.SPEC[k][0], g.user.id)
            flash("Đã trả màu về mặc định", "success")
        else:
            keys = ["brand.name", "brand.slogan", "brand.primary", "brand.accent", "brand.sidebar"] if act == "brand" \
                else ["notice.enabled", "notice.text", "notice.level", "notice.audience", "notice.until"]
            for k in keys:
                v = ("on" in request.form.getlist(k)) if k == "notice.enabled" else (request.form.get(k) or "")
                settings_service.set_value(k, v, g.user.id)
            flash("Đã lưu", "success")
        db.session.commit()
        return redirect(url_for("admin.branding"))
    get = settings_service.get
    return render_template("admin/branding.html", get=get, SPEC=settings_service.SPEC,
                           presets=[("#0f5c4c", "Xanh rêu"), ("#1d4ed8", "Xanh dương"), ("#0e7490", "Xanh biển"),
                                    ("#7c3aed", "Tím"), ("#b91c1c", "Đỏ"), ("#c2410c", "Cam"),
                                    ("#334155", "Xám than"), ("#15803d", "Xanh lá")])


@bp.route("/brand/logo")
def brand_logo():
    """Logo công ty (công khai: dùng cho trang đăng nhập và app)."""
    from ..services import branding_service

    p = branding_service.logo_path()
    if not p:
        abort(404)
    resp = send_file(p, max_age=86400)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@bp.route("/notifications", methods=["GET", "POST"])
@page()
def notifications():
    from ..services import push_service

    if request.method == "POST":
        if request.form.get("action") == "push_test":
            devs = push_service.devices_of(g.user.id)
            if not push_service.configured():
                flash("Máy chủ chưa cấu hình Firebase – xem hướng dẫn cài đặt thông báo đẩy", "error")
            elif not devs:
                flash("Tài khoản chưa đăng nhập app TMS trên điện thoại nào (hoặc chưa cho phép thông báo)", "error")
            else:
                ok = sum(push_service.send_one(d.token, "TMS · thông báo thử",
                                               "Điện thoại này đã nhận được thông báo từ hệ thống",
                                               {"kind": "test", "link": "/notifications"}) == "ok" for d in devs)
                flash(f"Đã gửi thử tới {ok}/{len(devs)} điện thoại", "success" if ok else "error")
            return redirect(url_for("admin.notifications"))
        db.session.execute(update(Notification).where(Notification.user_id == g.user.id,
                                                      Notification.read_at.is_(None)).values(read_at=utcnow()))
        db.session.commit()
        return redirect(url_for("admin.notifications"))
    stmt = select(Notification).where(Notification.user_id == g.user.id).order_by(Notification.id.desc())
    if request.args.get("f") == "unread":
        stmt = stmt.where(Notification.read_at.is_(None))
    data = paged(stmt, 50)
    groups: list[tuple[str, list]] = []
    today = business_date()
    for n in data["items"]:
        d = n.created_at.astimezone(BUSINESS_TZ).date()
        label = "Hôm nay" if d == today else ("Hôm qua" if d == today - timedelta(days=1) else d.strftime("%d/%m/%Y"))
        if not groups or groups[-1][0] != label:
            groups.append((label, []))
        groups[-1][1].append(n)
    return render_template("admin/notifications.html", data=data, groups=groups,
                           push_on=push_service.configured(), devices=push_service.devices_of(g.user.id))


@bp.get("/notifications/<int:nid>/open")
@page()
def notification_open(nid):
    """Bấm vào thông báo: đánh dấu đã đọc rồi mở đúng trang."""
    from .support import tenant_link

    n = db.session.get(Notification, nid)
    if not n or n.user_id != g.user.id:
        return redirect(url_for("admin.notifications"))
    if n.read_at is None:
        n.read_at = utcnow()
        db.session.commit()
    return redirect(tenant_link(n.link) if n.link else url_for("admin.notifications"))


# ================================================================== báo cáo v2

REPORTS = {
    "margin": ("Lãi gộp theo chuyến", [("trip", "Chuyến"), ("order", "Đơn"), ("customer", "Khách"),
                                        ("completed", "Ngày"), ("driver", "Tài xế / đối tác"),
                                        ("revenue", "Doanh thu"), ("driver_pay", "Tiền tài xế"),
                                        ("expenses", "Chi phí"), ("partner_cost", "Thuê ngoài"), ("margin", "Lãi gộp")]),
    "performance": ("Hiệu suất tài xế", [("driver_code", "Mã"), ("driver", "Tài xế"), ("shifts", "Ca"),
                                         ("hours", "Giờ"), ("km", "Km"), ("trips", "Chuyến"),
                                         ("avg_wait_min", "Chờ TB (phút)"), ("late_cutoff", "Trễ cắt máng"),
                                         ("trip_pay", "Tiền chuyến")]),
    "customer": ("Chi phí theo khách hàng", [("order", "Booking/Bill"), ("kind", "Loại"),
                                              ("container_no", "Số cont"), ("size", "Cỡ"), ("truck_pick", "Xe lấy"),
                                              ("truck_drop", "Xe hạ"), ("first_date", "Ngày đầu"),
                                              ("last_date", "Ngày cuối"), ("site", "Kho"), ("lift_on", "Phí nâng"),
                                              ("lift_on_inv", "HĐ nâng"), ("lift_off", "Phí hạ"),
                                              ("lift_off_inv", "HĐ hạ"), ("other", "Khác")]),
    "ledger": ("Công nợ tạm ứng", [("code", "Mã TX"), ("driver", "Tài xế"), ("balance", "Dư nợ"),
                                   ("last_entry", "Phát sinh cuối"), ("oldest_advance_days", "Tuổi nợ (ngày)")]),
}


PROFIT_COLS = [("day", "Ngày"), ("trip", "Chuyến"), ("kind", "Loại"), ("order", "Booking / bill"),
               ("customer", "Khách hàng"), ("containers", "Container"), ("driver", "Tài xế / đối tác"),
               ("vehicle", "Xe"), ("km", "Km"), ("status_label", "Trạng thái"), ("revenue", "Doanh thu"),
               ("driver_pay", "Tiền chuyến TX"), ("partner_cost", "Thuê ngoài"), ("expenses", "Chi phí đã duyệt"),
               ("expenses_pending", "Chi phí chờ duyệt"), ("cost", "Tổng chi phí"), ("profit", "Lãi / lỗ"),
               ("margin_pct", "Tỷ suất %"), ("rebill", "Chi hộ (thu lại khách)")]


@bp.route("/profit")
@page(P.PROFIT_VIEW)
def profit():
    """Doanh thu – chi phí – lãi lỗ từng chuyến, theo ngày và tổng."""
    today = business_date()
    d_from, d_to = _a_date("date_from", today), _a_date("date_to", today)
    data = report_v2.trip_profit(g.user, d_from, d_to, a_int("customer_id"))
    if request.args.get("export") == "xlsx":
        return Response(report_v2.to_xlsx(data["rows"], PROFIT_COLS, f"Lãi lỗ chuyến {d_from} – {d_to}"),
                        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="lai_lo_{d_from}_{d_to}.xlsx"'})
    return render_template("admin/profit.html", data=data, d_from=d_from, d_to=d_to, today=today,
                           revenue_on=settings_service.get("revenue.enabled"),
                           customers=db.session.scalars(select(Customer).order_by(Customer.name)).all())


@bp.route("/reports2")
@page(P.REPORT_VIEW)
def reports2():
    kind = request.args.get("kind", "margin")
    if kind not in REPORTS:
        abort(404)
    today = business_date()
    d_from, d_to = _a_date("date_from", today.replace(day=1)), _a_date("date_to", today)
    rows, extra = [], None
    if kind == "margin":
        rows = report_v2.trip_margin(g.user, d_from, d_to)
    elif kind == "performance":
        rows = report_v2.driver_performance(g.user, d_from, d_to)
    elif kind == "customer" and a_int("customer_id"):
        res = report_v2.customer_cost(g.user, a_int("customer_id"), d_from, d_to)
        rows, extra = res["rows"], res["totals"]
    elif kind == "ledger":
        rows = report_v2.ledger_summary(g.user)
    title, cols = REPORTS[kind]
    if request.args.get("export") == "xlsx":
        return Response(report_v2.to_xlsx(rows, cols, title), mimetype=(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
            headers={"Content-Disposition": f'attachment; filename="{kind}_{d_from}_{d_to}.xlsx"'})
    return render_template("admin/reports2.html", kind=kind, title=title, cols=cols, rows=rows, extra=extra,
                           reports=REPORTS, d_from=d_from, d_to=d_to,
                           customers=db.session.scalars(select(Customer).order_by(Customer.name)).all())


@bp.route("/payroll-periods/<int:period_id>/bank-file")
@page(P.REPORT_EXPORT)
def bank_file(period_id):
    p = db.session.get(PayrollPeriod, period_id) or abort(404)
    if p.status != "CLOSED":
        flash("Chỉ xuất file chuyển khoản cho kỳ đã chốt", "error")
        return _back("admin.periods")
    return Response(report_v2.bank_transfer_xlsx(p.id),
                    mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="chuyen_khoan_{p.code}.xlsx"'})


@bp.route("/payroll-periods/<int:period_id>/mode", methods=["POST"])
@page(P.PERIOD_MANAGE)
def period_mode(period_id):
    from ..services import period_service

    period_service.set_mode(period_id, f_str("mode", True))
    flash("Đã đổi cách tính lương của kỳ", "success")
    return _back("admin.periods")


def unread_count(user) -> int:
    if not user:
        return 0
    return db.session.scalar(select(func.count()).where(Notification.user_id == user.id,
                                                        Notification.read_at.is_(None))) or 0


_unused = (timedelta,)
