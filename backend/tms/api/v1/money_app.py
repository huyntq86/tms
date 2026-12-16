"""API v0.2: app tài xế (ca, chuyến của tôi, mốc, sự cố, vị trí, chi phí, tạm ứng, nghỉ, thông báo, phiếu lương)
và nghiệp vụ tiền cho kế toán / thủ quỹ / quản lý."""

from datetime import date, datetime
from decimal import Decimal

from flask import Response, jsonify, request
from pydantic import BaseModel, Field
from sqlalchemy import select, update

from ...common.errors import NotFound, Unprocessable
from ...common.http import paginate, parse_body
from ...common.idempotency import idempotent
from ...common.rbac import P, api_auth, current_driver, current_user, has_perm, require_perm
from ...common.serializers import money
from ...common.serializers_v2 import (
    advance_out,
    expense_out,
    ledger_out,
    notification_out,
    pay_item_out,
    payroll_line_out,
    settlement_out,
    settlement_request_out,
    shift_out,
    trip_out,
)
from ...common.timeutil import business_date, to_local_iso, utcnow
from ...extensions import db
from ...models import (
    ExpenseCategory,
    LeaveRequest,
    Notification,
    PayItem,
    Payroll,
    Trailer,
    Vehicle,
)
from ...services import (
    attachment_service,
    cash_service,
    dispatch_service,
    payroll_service,
    period_service,
    report_v2,
    shift_service,
)
from . import bp


def _d(name):
    v = request.args.get(name)
    return date.fromisoformat(v) if v else None


def _range():
    today = business_date()
    return _d("date_from") or today.replace(day=1), _d("date_to") or today


def _i(name):
    v = request.args.get(name)
    return int(v) if v not in (None, "") else None


# ================================================================== APP TÀI XẾ

class CheckInV2(BaseModel):
    vehicle_id: int
    trailer_id: int | None = None
    lat: float | None = None
    lng: float | None = None
    accuracy_m: float | None = None
    mock_location: bool = False
    odo: int | None = Field(default=None, ge=0)
    checklist: dict | None = None
    photo_ids: list[int] = []
    consent: bool = False
    note: str | None = None


class CheckOutV2(BaseModel):
    lat: float | None = None
    lng: float | None = None
    odo: int | None = Field(default=None, ge=0)
    note: str | None = None
    mock_location: bool = False


class MilestoneIn(BaseModel):
    leg_id: int
    action: str
    lat: float | None = None
    lng: float | None = None
    accuracy_m: float | None = None
    mock_location: bool = False
    client_at: datetime | None = None
    photo_ids: list[int] = []
    container_no: str | None = None
    seal_no: str | None = None
    container_id: int | None = None
    note: str | None = Field(default=None, max_length=500)


class ContainerFixIn(BaseModel):
    container_no: str | None = Field(default=None, max_length=20)
    seal_no: str | None = Field(default=None, max_length=30)
    photo_ids: list[int] = []
    note: str | None = Field(default=None, max_length=500)


class IncidentIn(BaseModel):
    kind: str = Field(min_length=1, max_length=40)
    note: str = Field(min_length=1, max_length=500)
    lat: float | None = None
    lng: float | None = None
    photo_ids: list[int] = []


class ExpenseIn(BaseModel):
    category_id: int
    spent_on: date
    total: Decimal | None = Field(default=None, max_digits=15, decimal_places=2)
    amount_before_vat: Decimal | None = Field(default=None, max_digits=15, decimal_places=2)
    vat_rate: Decimal = Decimal(0)
    trip_id: int | None = None
    container_id: int | None = None
    invoice_no: str | None = None
    invoice_date: date | None = None
    supplier_name: str | None = None
    supplier_tax_code: str | None = None
    payment_source: str = "ADVANCE"
    note: str | None = None
    photo_ids: list[int] = []
    driver_id: int | None = None
    has_invoice: bool | None = None  # False = ngoài hóa đơn (quản lý duyệt); không gửi = theo số hóa đơn


class AdvanceIn(BaseModel):
    amount: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    purpose: str = "TRIP_COST"
    reason: str | None = None
    trip_id: int | None = None
    driver_id: int | None = None


class LeaveIn(BaseModel):
    date_from: date
    date_to: date
    leave_type: str = "PAID"
    reason: str | None = None
    driver_id: int | None = None


@bp.get("/me/shift")
@api_auth(P.ATT_OWN)
def my_shift():
    s = shift_service.current(current_user())
    from ...services import settings_service

    return jsonify({"shift": shift_out(s) if s else None,
                    "ping_minutes": int(settings_service.get("shift.ping_minutes"))})


@bp.get("/me/shift/options")
@api_auth(P.ATT_OWN)
def shift_options():
    """Danh sách xe / romooc khả dụng để vào ca; mặc định xe được phân bổ."""
    from ...services import fleet_service

    driver = current_driver(current_user())
    default = fleet_service.default_vehicle(driver.id, business_date())
    vehicles = db.session.scalars(select(Vehicle).where(Vehicle.status == "ACTIVE").order_by(Vehicle.license_plate))
    trailers = db.session.scalars(select(Trailer).where(Trailer.status == "ACTIVE").order_by(Trailer.plate))
    return jsonify({"default_vehicle_id": default.id if default else None,
                    "consent_given": driver.location_consent_at is not None,
                    "vehicles": [{"id": v.id, "plate": v.license_plate} for v in vehicles],
                    "trailers": [{"id": t.id, "plate": t.plate} for t in trailers]})


@bp.post("/me/shift/check-in")
@api_auth(P.ATT_OWN)
@idempotent(required=True)
def shift_check_in():
    b = parse_body(CheckInV2)
    return jsonify(shift_out(shift_service.check_in(current_user(), **b.model_dump()))), 201


@bp.post("/me/shift/check-out")
@api_auth(P.ATT_OWN)
@idempotent(required=False)
def shift_check_out():
    b = parse_body(CheckOutV2)
    return jsonify(shift_out(shift_service.check_out(current_user(), **b.model_dump())))


@bp.post("/me/locations")
@api_auth(P.ATT_OWN)
def post_locations():
    pts = (request.get_json(silent=True) or {}).get("points") or []
    return jsonify({"saved": shift_service.ping(current_user(), pts)})


@bp.get("/me/shifts")
@api_auth(P.ATT_OWN)
def my_shifts():
    user = current_user()
    return jsonify(paginate(shift_service.shifts_stmt(user, _d("date_from"), _d("date_to")), shift_out))


@bp.get("/me/trips")
@api_auth(P.ATT_OWN)
def my_trips():
    user = current_user()
    me = current_driver(user).id
    stmt = dispatch_service.my_trips_stmt(user, request.args.get("active") in ("1", "true"))
    return jsonify(paginate(stmt, lambda t: {**trip_out(t), "handed_over": t.driver_id != me}))


@bp.post("/me/trips/<int:trip_id>/milestone")
@api_auth()
@idempotent(required=False)
def post_milestone(trip_id):
    b = parse_body(MilestoneIn)
    t = dispatch_service.milestone(current_user(), trip_id, **b.model_dump())
    return jsonify(trip_out(t))


@bp.post("/me/trips/<int:trip_id>/containers/<int:container_id>")
@api_auth(P.ATT_OWN)
@idempotent(required=False)
def driver_container(trip_id, container_id):
    """Tài xế cập nhật số cont / seal (quét camera), kèm ảnh cửa cont / seal."""
    b = parse_body(ContainerFixIn)
    t = dispatch_service.driver_set_container(current_user(), trip_id, container_id, **b.model_dump())
    return jsonify(trip_out(t))


@bp.get("/me/trips/<int:trip_id>/expenses")
@api_auth(P.ATT_OWN)
def my_trip_expenses(trip_id):
    """Chi phí tài xế đã trả cho chuyến: từng khoản (kèm ảnh, hồ sơ) và tổng theo loại phí."""
    from collections import OrderedDict

    from ...models import Expense, ExpStatus, Trip

    driver = current_driver(current_user())
    trip = db.session.get(Trip, trip_id)
    if trip is None or (trip.driver_id != driver.id and not any(lg.driver_id == driver.id for lg in trip.legs)):
        raise NotFound("Không tìm thấy chuyến")
    rows = db.session.scalars(select(Expense).where(Expense.trip_id == trip.id).order_by(Expense.id)).all()
    groups: OrderedDict[str, dict] = OrderedDict()
    total = Decimal(0)
    for e in rows:
        if e.status == ExpStatus.REJECTED:
            continue
        g = groups.setdefault(e.category.name, {"category": e.category.name, "count": 0, "total": Decimal(0)})
        g["count"] += 1
        g["total"] += e.total
        total += e.total
    from ...models import SettlementRequest

    live = [e for e in rows if e.status != ExpStatus.REJECTED]
    # khoản chưa nằm trong phiếu đề nghị nào: được đưa vào phiếu giải trừ mới
    open_ids = [e.id for e in live if e.request_id is None and e.settlement_id is None
                and e.payment_source != "COMPANY"]
    reqs = db.session.scalars(select(SettlementRequest).where(SettlementRequest.trip_id == trip.id)
                              .order_by(SettlementRequest.id.desc())).all()
    return jsonify({"items": [expense_out(e, attachment_service.list_for("EXPENSE", e.id)) for e in rows],
                    "invoice_total": str(sum((e.total for e in live if e.has_invoice), Decimal(0))),
                    "no_invoice_total": str(sum((e.total for e in live if not e.has_invoice), Decimal(0))),
                    "open_expense_ids": open_ids,
                    "requests": [settlement_request_out(r, with_expenses=False) for r in reqs],
                    "by_category": [{**g, "total": str(g["total"])} for g in groups.values()],
                    "total": str(total)})


@bp.post("/me/trips/<int:trip_id>/incident")
@api_auth()
@idempotent(required=False)
def post_incident(trip_id):
    b = parse_body(IncidentIn)
    ev = dispatch_service.incident(current_user(), trip_id, **b.model_dump())
    return jsonify({"id": ev.id}), 201


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=500)


@bp.get("/trips/<int:trip_id>/messages")
@api_auth()
def trip_messages(trip_id):
    """Trao đổi trong chuyến (điều độ ↔ tài xế), cũ trước mới sau."""
    t = dispatch_service.get_trip(current_user(), trip_id)
    items = [{"id": e.id, "text": e.note, "at": to_local_iso(e.at), "mine": e.actor_id == current_user().id,
              "by": (e.actor.full_name or e.actor.username) if e.actor else None}
             for e in dispatch_service.events(t) if e.event_type == "MESSAGE"]
    return jsonify({"items": items})


@bp.post("/trips/<int:trip_id>/messages")
@api_auth()
@idempotent(required=False)
def post_trip_message(trip_id):
    ev = dispatch_service.post_message(current_user(), trip_id, parse_body(MessageIn).text)
    return jsonify({"id": ev.id}), 201


@bp.get("/me/summary")
@api_auth(P.ATT_OWN)
def my_summary_v2():
    """Trang chủ app v2: ca hiện tại, lệnh đang chạy, số chuyến tháng, dư nợ tạm ứng, thông báo chưa đọc."""
    from sqlalchemy import func

    from ...models import Trip, TripPayLine, TripStatus

    user = current_user()
    driver = current_driver(user)
    today = business_date()
    month_start = today.replace(day=1)
    trips = db.session.scalars(dispatch_service.my_trips_stmt(user)).all()
    month = [t for t in trips if t.completed_at and t.completed_at.date() >= month_start]
    approved_pay = db.session.scalar(select(func.coalesce(func.sum(TripPayLine.amount), 0)).join(Trip).where(
        TripPayLine.driver_id == driver.id, Trip.status.in_([TripStatus.APPROVED, TripStatus.LOCKED]),
        Trip.completed_at >= datetime.combine(month_start, datetime.min.time())))
    unread = db.session.scalar(select(func.count()).where(Notification.user_id == user.id,
                                                          Notification.read_at.is_(None)))
    s = shift_service.current(user)
    return jsonify({
        "driver": {"id": driver.id, "code": driver.driver_code, "name": driver.full_name},
        "shift": shift_out(s) if s else None,
        "active_trips": [trip_out(t) for t in trips if t.status in TripStatus.ACTIVE and t.driver_id == driver.id],
        "month_trips_done": len(month),
        "month_trips_approved": sum(1 for t in month if t.status in (TripStatus.APPROVED, TripStatus.LOCKED)),
        "month_trip_pay": money(approved_pay),
        "advance_balance": money(cash_service.ledger_balance(driver.id)),
        "unread_notifications": unread or 0,
        "dispatch_mode": "TRIP" if dispatch_service.trip_mode() else "SHIFT",
    })


@bp.get("/me/payslips")
@api_auth(P.PAYROLL_OWN)
def my_payslips():
    driver = current_driver(current_user())
    rows = db.session.scalars(select(Payroll).where(Payroll.driver_id == driver.id, Payroll.is_current.is_(True))
                              .order_by(Payroll.period_id.desc())).all()
    return jsonify({"items": [{
        "id": p.id, "period": p.period.code, "final": p.is_final, "net": money(p.total_amount),
        "gross": money(p.gross_amount), "deductions": money(p.deduction_amount), "trip_count": p.trip_count,
        "working_days": p.working_days, "warnings": p.warnings,
        "lines": [payroll_line_out(ln) for ln in p.lines],
    } for p in rows]})


@bp.get("/me/notifications")
@api_auth()
def my_notifications():
    user = current_user()
    stmt = select(Notification).where(Notification.user_id == user.id).order_by(Notification.id.desc())
    if request.args.get("unread") in ("1", "true"):
        stmt = stmt.where(Notification.read_at.is_(None))
    return jsonify(paginate(stmt, notification_out))


@bp.post("/me/notifications/read")
@api_auth()
def read_notifications():
    user = current_user()
    ids = (request.get_json(silent=True) or {}).get("ids")
    stmt = update(Notification).where(Notification.user_id == user.id, Notification.read_at.is_(None))
    if ids:
        stmt = stmt.where(Notification.id.in_(ids))
    db.session.execute(stmt.values(read_at=utcnow()))
    db.session.commit()
    return "", 204


@bp.get("/expense-categories")
@api_auth()
def expense_categories():
    rows = db.session.scalars(select(ExpenseCategory).where(ExpenseCategory.active.is_(True))
                              .order_by(ExpenseCategory.name))
    return jsonify({"items": [{"id": c.id, "code": c.code, "name": c.name, "requires_invoice": c.requires_invoice}
                              for c in rows]})


# ================================================================== TẠM ỨNG / CHI PHÍ / GIẢI TRỪ

@bp.get("/advances")
@api_auth()
def list_advances():
    stmt = cash_service.advances_stmt(current_user(), request.args.get("status"), _i("driver_id"))
    return jsonify(paginate(stmt, advance_out))


@bp.post("/advances")
@api_auth()
@idempotent(required=False)
def create_advance():
    b = parse_body(AdvanceIn)
    return jsonify(advance_out(cash_service.request_advance(current_user(), **b.model_dump()))), 201


@bp.post("/advances/<int:adv_id>/<action>")
@api_auth()
def advance_action(adv_id, action):
    user, b = current_user(), request.get_json(silent=True) or {}
    if action == "approve":
        a = cash_service.decide_advance(user, adv_id, True, b.get("note"))
    elif action == "reject":
        a = cash_service.decide_advance(user, adv_id, False, b.get("note"))
    elif action == "pay":
        a = cash_service.pay_advance(user, adv_id, b.get("method", "CASH"), b.get("ref"))
    elif action == "cancel":
        a = cash_service.cancel_advance(user, adv_id)
    else:
        raise Unprocessable("Thao tác không hợp lệ")
    return jsonify(advance_out(a))


@bp.get("/expenses")
@api_auth()
def list_expenses():
    from ...models import Expense

    stmt = cash_service.expenses_stmt(current_user(), request.args.get("status"), _i("driver_id"), _i("trip_id"),
                                      _d("date_from"), _d("date_to"))
    if request.args.get("mgr"):
        stmt = stmt.where(Expense.mgr_status == request.args["mgr"])
    if request.args.get("doc") in ("invoice", "no_invoice"):
        stmt = stmt.where(Expense.has_invoice.is_(request.args["doc"] == "invoice"))
    return jsonify(paginate(stmt, lambda e: expense_out(e, attachment_service.list_for("EXPENSE", e.id))))


@bp.post("/expenses")
@api_auth()
@idempotent(required=False)
def create_expense():
    b = parse_body(ExpenseIn)
    e = cash_service.create_expense(current_user(), **b.model_dump())
    return jsonify(expense_out(e, attachment_service.list_for("EXPENSE", e.id))), 201


@bp.post("/expenses/<int:exp_id>/<action>")
@api_auth()
def expense_action(exp_id, action):
    b = request.get_json(silent=True) or {}
    if action in ("mgr-approve", "mgr-reject"):  # quản lý duyệt chi phí ngoài hóa đơn
        e = cash_service.mgr_decide_expense(current_user(), exp_id, action == "mgr-approve", b.get("note"))
        return jsonify(expense_out(e))
    if action not in ("approve", "reject"):
        raise Unprocessable("Thao tác không hợp lệ")
    fix = {k: b.get(k) for k in ("invoice_no", "supplier_name", "supplier_tax_code")}
    if b.get("invoice_date"):
        fix["invoice_date"] = date.fromisoformat(b["invoice_date"])
    e = cash_service.review_expense(current_user(), exp_id, action == "approve", b.get("note"), **fix)
    return jsonify(expense_out(e))


class SettlementRequestIn(BaseModel):
    trip_id: int | None = None
    expense_ids: list[int] = []
    requested_total: Decimal | None = Field(default=None, max_digits=15, decimal_places=2)
    container_nos: str | None = Field(default=None, max_length=300)
    note: str | None = Field(default=None, max_length=500)
    photo_ids: list[int] = []


def _req_out(r):
    return settlement_request_out(r, attachment_service.list_for("SETTLEMENT_REQ", r.id))


@bp.post("/me/settlement-requests")
@api_auth(P.ATT_OWN)
@idempotent(required=False)
def create_settlement_request():
    """Tài xế lập phiếu đề nghị giải trừ chi phí (số tiền, số cont, các khoản chi phí, ảnh phiếu đã ký)."""
    b = parse_body(SettlementRequestIn)
    r = cash_service.create_request(current_user(), **b.model_dump())
    return jsonify(_req_out(r)), 201


@bp.get("/settlement-requests")
@api_auth()
def list_settlement_requests():
    stmt = cash_service.requests_stmt(current_user(), request.args.get("status"), _i("driver_id"))
    return jsonify(paginate(stmt, lambda r: settlement_request_out(r, with_expenses=False)))


@bp.get("/settlement-requests/<int:req_id>")
@api_auth()
def get_settlement_request(req_id):
    return jsonify(_req_out(cash_service.get_request(current_user(), req_id)))


@bp.post("/settlement-requests/<int:req_id>/<action>")
@api_auth()
def settlement_request_action(req_id, action):
    b = request.get_json(silent=True) or {}
    user = current_user()
    if action == "cancel":
        r = cash_service.cancel_request(user, req_id)
    elif action == "return":
        r = cash_service.return_request(user, req_id, b.get("note") or "")
    elif action == "settle":
        r = cash_service.settle_request(user, req_id, b.get("resolution", "CARRY"), b.get("note"))
    else:
        raise Unprocessable("Thao tác không hợp lệ")
    return jsonify(_req_out(r))


@bp.get("/settlements")
@api_auth()
def list_settlements():
    return jsonify(paginate(cash_service.settlements_stmt(current_user(), _i("driver_id")), settlement_out))


@bp.post("/settlements")
@api_auth(P.SETTLEMENT)
def create_settlement():
    b = request.get_json(silent=True) or {}
    s = cash_service.create_settlement(current_user(), b.get("driver_id"), b.get("expense_ids") or [],
                                       b.get("resolution", "CARRY"), b.get("note"))
    return jsonify(settlement_out(s)), 201


@bp.get("/ledger/<int:driver_id>")
@api_auth()
def ledger(driver_id):
    user = current_user()
    page = paginate(cash_service.ledger_stmt(user, driver_id), ledger_out)
    page["balance"] = money(cash_service.ledger_balance(driver_id))
    return jsonify(page)


@bp.get("/me/ledger")
@api_auth(P.ATT_OWN)
def my_ledger():
    user = current_user()
    d = current_driver(user)
    page = paginate(cash_service.ledger_stmt(user, d.id), ledger_out)
    page["balance"] = money(cash_service.ledger_balance(d.id))
    return jsonify(page)


@bp.post("/ledger/<int:driver_id>/cash")
@api_auth(P.CASH)
def ledger_cash(driver_id):
    b = request.get_json(silent=True) or {}
    e = cash_service.record_cash(current_user(), driver_id, Decimal(str(b.get("amount", 0))), b.get("direction", ""),
                                 b.get("note", ""))
    return jsonify(ledger_out(e)), 201


@bp.get("/reports/ledger")
@api_auth()
def report_ledger():
    return jsonify({"items": report_v2.ledger_summary(current_user())})


# ================================================================== THƯỞNG / PHẠT / NGHỈ

@bp.get("/pay-items")
@api_auth(P.PAYITEM_CREATE, P.PAYITEM_APPROVE, P.PAYROLL_VIEW)
def list_pay_items():
    from ...common.rbac import data_scope

    stmt = data_scope(current_user()).apply(select(PayItem), PayItem.driver_id).order_by(PayItem.id.desc())
    if request.args.get("period_id"):
        stmt = stmt.where(PayItem.period_id == int(request.args["period_id"]))
    if request.args.get("status"):
        stmt = stmt.where(PayItem.status == request.args["status"])
    return jsonify(paginate(stmt, pay_item_out))


@bp.post("/pay-items")
@api_auth(P.PAYITEM_CREATE)
def create_pay_item():
    b = request.get_json(silent=True) or {}
    it = cash_service.create_pay_item(current_user(), b.get("driver_id"), b.get("period_id"), b.get("kind", ""),
                                      Decimal(str(b.get("amount", 0))), b.get("reason", ""), b.get("taxable", True),
                                      b.get("trip_id"))
    return jsonify(pay_item_out(it)), 201


@bp.post("/pay-items/<int:item_id>/<action>")
@api_auth(P.PAYITEM_APPROVE)
def pay_item_action(item_id, action):
    return jsonify(pay_item_out(cash_service.decide_pay_item(current_user(), item_id, action == "approve")))


@bp.post("/leaves")
@api_auth()
def create_leave():
    b = parse_body(LeaveIn)
    lr = shift_service.request_leave(current_user(), **b.model_dump())
    return jsonify({"id": lr.id, "status": lr.status}), 201


@bp.get("/leaves")
@api_auth()
def list_leaves():
    from ...common.rbac import data_scope

    user = current_user()
    stmt = data_scope(user).apply(select(LeaveRequest), LeaveRequest.driver_id).order_by(LeaveRequest.id.desc())
    return jsonify(paginate(stmt, lambda x: {"id": x.id, "driver": x.driver.full_name, "date_from": x.date_from.isoformat(),
                                             "date_to": x.date_to.isoformat(), "leave_type": x.leave_type,
                                             "reason": x.reason, "status": x.status}))


@bp.post("/leaves/<int:leave_id>/<action>")
@api_auth(P.LEAVE_APPROVE)
def leave_action(leave_id, action):
    lr = shift_service.decide_leave(current_user(), leave_id, action == "approve")
    return jsonify({"id": lr.id, "status": lr.status})


# ================================================================== KỲ LƯƠNG v2, BÁO CÁO

@bp.post("/payroll-periods/<int:period_id>/mode")
@api_auth(P.PERIOD_MANAGE)
def period_mode(period_id):
    from ...common.serializers import period_out

    p = period_service.set_mode(period_id, (request.get_json(silent=True) or {}).get("mode", ""))
    return jsonify(period_out(p) | {"mode": p.mode})


@bp.get("/payrolls/<int:payroll_id>/lines")
@api_auth()
def payroll_lines(payroll_id):
    p = payroll_service.get_payroll(current_user(), payroll_id)
    return jsonify({"items": [payroll_line_out(ln) for ln in p.lines], "warnings": p.warnings,
                    "net": money(p.total_amount), "gross": money(p.gross_amount)})


@bp.get("/payroll-periods/<int:period_id>/bank-file")
@api_auth(P.REPORT_EXPORT)
def bank_file(period_id):
    p = period_service.get_period(period_id)
    if p.status != "CLOSED":
        raise Unprocessable("Chỉ xuất file chuyển khoản cho kỳ đã chốt")
    return Response(report_v2.bank_transfer_xlsx(period_id),
                    mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="chuyen_khoan_{p.code}.xlsx"'})


@bp.get("/reports/customer-cost")
@api_auth(P.REPORT_VIEW)
def rep_customer_cost():
    if not request.args.get("customer_id"):
        raise Unprocessable("Chọn khách hàng")
    return jsonify(report_v2.customer_cost(current_user(), int(request.args["customer_id"]), *_range()))


@bp.get("/reports/trip-margin")
@api_auth(P.REPORT_VIEW)
def rep_margin():
    return jsonify({"items": report_v2.trip_margin(current_user(), *_range())})


@bp.get("/reports/profit")
@api_auth(P.PROFIT_VIEW)
def report_profit():
    """Doanh thu / chi phí / lãi lỗ từng chuyến, theo ngày và tổng (mặc định hôm nay)."""
    today = business_date()
    return jsonify(report_v2.trip_profit(current_user(), _d("date_from") or today, _d("date_to") or today,
                                         _i("customer_id")))


@bp.get("/reports/driver-performance")
@api_auth(P.REPORT_VIEW)
def rep_perf():
    return jsonify({"items": report_v2.driver_performance(current_user(), *_range())})


_unused = (has_perm, require_perm, NotFound)
