"""M20: dashboard điều độ, chi phí theo khách hàng, lãi gộp theo chuyến, hiệu suất tài xế, công nợ tạm ứng,
nhập đơn hàng từ Excel, file chuyển khoản lương."""

import io
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal

from openpyxl import Workbook, load_workbook
from sqlalchemy import func, select

from ..common.errors import Forbidden, Unprocessable
from ..common.rbac import P, data_scope, has_perm
from ..common.timeutil import BUSINESS_TZ, to_local_iso, utcnow
from ..extensions import db
from ..models import (
    Advance,
    AdvStatus,
    Container,
    Customer,
    Driver,
    DriverShift,
    Expense,
    ExpenseCategory,
    ExpStatus,
    LedgerEntry,
    Location,
    Order,
    OrderStatus,
    Payroll,
    ShiftStatus,
    ShippingLine,
    Trip,
    TripContainer,
    TripLeg,
    TripPayLine,
    TripStatus,
    User,
    Vehicle,
)
from . import dispatch_service
from .report_service import _write_table

ZERO = Decimal(0)


def _dt(d: date) -> datetime:
    return datetime.combine(d, datetime.min.time(), tzinfo=BUSINESS_TZ)


def dispatch_dashboard(user: User) -> dict:
    if not (has_perm(user, P.DISPATCH) or has_perm(user, P.TRACK_VIEW) or has_perm(user, P.TRIP_APPROVE)):
        raise Forbidden("Không có quyền")
    scope = data_scope(user)
    trips = dispatch_service.board_stmt(user).where(Trip.status.in_(TripStatus.OPEN))
    by_status = defaultdict(int)
    for t in db.session.scalars(trips):
        by_status[t.status] += 1
    on_shift = db.session.scalar(scope.apply(select(func.count()).select_from(DriverShift)
                                             .where(DriverShift.status == ShiftStatus.OPEN), DriverShift.driver_id))
    busy = db.session.scalar(scope.apply(select(func.count(func.distinct(Trip.driver_id)))
                                         .where(Trip.status.in_(TripStatus.ACTIVE)), Trip.driver_id))
    now = utcnow()
    soon = db.session.scalars(select(Order).where(Order.status.in_([OrderStatus.NEW, OrderStatus.IN_PROGRESS]),
                                                  Order.cutoff_cy.isnot(None),
                                                  Order.cutoff_cy <= now + timedelta(hours=48))
                              .order_by(Order.cutoff_cy)).all()
    review = db.session.scalar(scope.apply(select(func.count()).select_from(DriverShift)
                                           .where(DriverShift.status == ShiftStatus.NEEDS_REVIEW), DriverShift.driver_id))
    adv_wait = db.session.scalar(scope.apply(select(func.count()).select_from(Advance)
                                             .where(Advance.status == AdvStatus.REQUESTED), Advance.driver_id))
    return {"trips_by_status": dict(by_status), "drivers_on_shift": on_shift or 0, "drivers_busy": busy or 0,
            "drivers_free": max((on_shift or 0) - (busy or 0), 0), "shifts_to_review": review or 0,
            "advances_waiting": adv_wait or 0,
            "cutoff_soon": [{"id": o.id, "ref_no": o.ref_no, "cutoff_cy": to_local_iso(o.cutoff_cy),
                             "late": o.cutoff_cy < now} for o in soon]}


def customer_cost(user: User, customer_id: int, date_from: date, date_to: date) -> dict:
    """Bảng tính chi phí khách hàng (mẫu 5041-1): mỗi container một dòng, phí nâng / hạ kèm số hóa đơn."""
    if not has_perm(user, P.REPORT_VIEW):
        raise Forbidden("Không có quyền")
    rows = []
    totals = defaultdict(Decimal)
    conts = db.session.scalars(select(Container).join(Order).where(
        Order.customer_id == customer_id, Order.status != OrderStatus.CANCELLED,
        Container.status != "CANCELLED")).all()
    for c in conts:
        trips = db.session.scalars(select(Trip).join(TripContainer).where(
            TripContainer.container_id == c.id, Trip.status.notin_([TripStatus.CANCELLED]))).all()
        legs = [lg for t in trips for lg in t.legs if lg.done_at]
        if not legs:
            continue
        first = min(lg.done_at for lg in legs).astimezone(BUSINESS_TZ).date()
        if not (date_from <= first <= date_to):
            continue
        exps = db.session.scalars(select(Expense).join(ExpenseCategory).where(
            Expense.container_id == c.id, Expense.status.in_([ExpStatus.APPROVED, ExpStatus.SETTLED]))).all()
        grp = defaultdict(lambda: [ZERO, []])
        for e in exps:
            key = e.category.report_group or "OTHER"
            grp[key][0] += Decimal(e.total)
            if e.invoice_no:
                grp[key][1].append(e.invoice_no)
        pick = next((t for t in trips if any(lg.leg_type in ("PICKUP_EMPTY", "PICKUP_FULL", "PICKUP") for lg in t.legs)),
                    trips[0])
        drop = next((t for t in reversed(trips) if any(lg.leg_type in ("DROP_FULL", "RETURN_EMPTY", "DROP")
                                                       for lg in t.legs)), trips[-1])
        site = next((lg for t in trips for lg in t.legs if lg.leg_type in ("STUFFING", "DELIVERY", "DROP")), None)
        row = {"order": c.order.ref_no, "kind": c.order.kind, "container_no": c.container_no, "size": c.size_type,
               "truck_pick": pick.vehicle.license_plate if pick.vehicle else (pick.partner.name if pick.partner else None),
               "truck_drop": drop.vehicle.license_plate if drop.vehicle else (drop.partner.name if drop.partner else None),
               "first_date": first.isoformat(),
               "last_date": max(lg.done_at for lg in legs).astimezone(BUSINESS_TZ).date().isoformat(),
               "site": site.location.name if site and site.location else None,
               "lift_on": str(grp["LIFT_ON"][0]), "lift_on_inv": ", ".join(grp["LIFT_ON"][1]),
               "lift_off": str(grp["LIFT_OFF"][0]), "lift_off_inv": ", ".join(grp["LIFT_OFF"][1]),
               "other": str(sum((v[0] for k, v in grp.items() if k not in ("LIFT_ON", "LIFT_OFF")), ZERO))}
        totals[c.size_group] += 1
        totals["lift_on"] += grp["LIFT_ON"][0]
        totals["lift_off"] += grp["LIFT_OFF"][0]
        rows.append(row)
    cust = db.session.get(Customer, customer_id)
    return {"customer": cust.name if cust else None, "rows": rows,
            "totals": {k: str(v) for k, v in totals.items()}}


def trip_margin(user: User, date_from: date, date_to: date) -> list[dict]:
    if not has_perm(user, P.REPORT_VIEW):
        raise Forbidden("Không có quyền")
    out = []
    stmt = select(Trip).where(Trip.status.in_([TripStatus.APPROVED, TripStatus.LOCKED]),
                              Trip.completed_at >= _dt(date_from), Trip.completed_at < _dt(date_to + timedelta(days=1)))
    for t in db.session.scalars(stmt.order_by(Trip.completed_at)):
        pay = sum((Decimal(pl.amount) for pl in t.pay_lines), ZERO)
        cost = Decimal(db.session.scalar(select(func.coalesce(func.sum(Expense.total), 0)).where(
            Expense.trip_id == t.id, Expense.status.in_([ExpStatus.APPROVED, ExpStatus.SETTLED]))))
        partner = Decimal(t.partner_cost or 0)
        rev = Decimal(t.revenue_amount) if t.revenue_amount is not None else None
        out.append({"trip": t.code, "order": t.order.ref_no, "customer": t.order.customer.name,
                    "completed": t.completed_at.astimezone(BUSINESS_TZ).date().isoformat(),
                    "driver": t.driver.full_name if t.driver else (t.partner.name if t.partner else None),
                    "revenue": str(rev) if rev is not None else None, "driver_pay": str(pay), "expenses": str(cost),
                    "partner_cost": str(partner),
                    "margin": str(rev - pay - cost - partner) if rev is not None else None})
    return out


def _trip_day(t: Trip) -> date:
    when = t.completed_at or t.planned_start or t.created_at
    return when.astimezone(BUSINESS_TZ).date()


def trip_profit(user: User, date_from: date, date_to: date, customer_id: int | None = None) -> dict:
    """Doanh thu / chi phí / lãi lỗ từng chuyến và theo ngày (ngày hoàn thành, chưa xong thì ngày dự kiến / tạo).

    Doanh thu và tiền chuyến tài xế: chuyến đã duyệt lấy số đã chốt; chưa duyệt thì tạm tính theo bảng giá.
    Chi phí: khoản đã duyệt + khoản chờ duyệt (tách riêng); "chi hộ khách hàng" không tính vào chi phí.
    """
    from . import pay_engine

    if not has_perm(user, P.PROFIT_VIEW):
        raise Forbidden("Không có quyền xem lãi lỗ")
    start, end = _dt(date_from - timedelta(days=1)), _dt(date_to + timedelta(days=2))
    when = func.coalesce(Trip.completed_at, Trip.planned_start, Trip.created_at)
    stmt = select(Trip).where(Trip.status != TripStatus.CANCELLED, when >= start, when < end)
    if customer_id:
        stmt = stmt.join(Order).where(Order.customer_id == customer_id)
    rows, days = [], defaultdict(lambda: defaultdict(Decimal))
    total = defaultdict(Decimal)
    for t in db.session.scalars(scope_trips(user, stmt).order_by(when)):
        day = _trip_day(t)
        if not (date_from <= day <= date_to):
            continue
        settled = t.status in (TripStatus.APPROVED, TripStatus.LOCKED)
        preview = None if settled and t.revenue_amount is not None else pay_engine.compute(t, revenue=True)
        rev = Decimal(t.revenue_amount) if t.revenue_amount is not None else (preview.revenue if preview else None)
        if settled or t.partner_id:
            pay = sum((Decimal(pl.amount) for pl in t.pay_lines), ZERO)
        else:
            pay = (preview or pay_engine.compute(t, revenue=False)).total
        partner = Decimal(t.partner_cost or 0)
        exp_ok, exp_wait, rebill = ZERO, ZERO, ZERO
        for e in db.session.scalars(select(Expense).where(Expense.trip_id == t.id,
                                                          Expense.status != ExpStatus.REJECTED)):
            if e.category.report_group == "REBILL":
                rebill += Decimal(e.total)
            elif e.status in (ExpStatus.APPROVED, ExpStatus.SETTLED):
                exp_ok += Decimal(e.total)
            else:
                exp_wait += Decimal(e.total)
        cost = pay + partner + exp_ok + exp_wait
        profit = (rev - cost) if rev is not None else None
        km = t.distance_km if t.distance_km is not None else (preview.km if preview else None)
        row = {"id": t.id, "trip": t.code, "day": day.isoformat(), "status": t.status,
               "status_label": TripStatus.LABELS.get(t.status, t.status), "kind": t.order.kind,
               "order": t.order.ref_no, "customer": t.order.customer.name,
               "containers": ", ".join(c.container_no or c.size_type for c in t.containers),
               "driver": t.driver.full_name if t.driver else (t.partner.name if t.partner else None),
               "vehicle": t.vehicle.license_plate if t.vehicle else None, "km": km,
               "revenue": str(rev) if rev is not None else None, "revenue_estimated": not (settled and
                                                                                           t.revenue_amount is not None),
               "driver_pay": str(pay), "partner_cost": str(partner), "expenses": str(exp_ok),
               "expenses_pending": str(exp_wait), "rebill": str(rebill), "cost": str(cost),
               "profit": str(profit) if profit is not None else None,
               "margin_pct": round(float(profit / rev * 100), 1) if profit is not None and rev else None}
        rows.append(row)
        d = days[day.isoformat()]
        d["trips"] += 1
        for k, v in (("revenue", rev or ZERO), ("driver_pay", pay), ("partner_cost", partner),
                     ("expenses", exp_ok + exp_wait), ("cost", cost), ("profit", profit or ZERO)):
            d[k] += v
            total[k] += v
        if rev is None:
            d["no_price"] += 1
            total["no_price"] += 1
        total["trips"] += 1
    by_day = [{"day": k, **{kk: str(vv) for kk, vv in v.items()}} for k, v in sorted(days.items())]
    return {"rows": rows, "by_day": by_day, "total": {k: str(v) for k, v in total.items()}}


def scope_trips(user: User, stmt):
    scope = data_scope(user)
    return stmt if scope.all else scope.apply(stmt, Trip.driver_id)


def driver_performance(user: User, date_from: date, date_to: date) -> list[dict]:
    if not has_perm(user, P.REPORT_VIEW):
        raise Forbidden("Không có quyền")
    scope = data_scope(user)
    drivers = db.session.scalars(scope.apply(select(Driver).order_by(Driver.driver_code), Driver.id)).all()
    out = []
    for d in drivers:
        shifts = db.session.scalars(select(DriverShift).where(
            DriverShift.driver_id == d.id, DriverShift.business_date >= date_from,
            DriverShift.business_date <= date_to)).all()
        trips = db.session.scalars(select(Trip).where(
            Trip.driver_id == d.id, Trip.status.in_([TripStatus.COMPLETED, TripStatus.APPROVED, TripStatus.LOCKED]),
            Trip.completed_at >= _dt(date_from), Trip.completed_at < _dt(date_to + timedelta(days=1)))).all()
        if not shifts and not trips:
            continue
        waits = [lg.wait_minutes for t in trips for lg in t.legs if lg.wait_minutes is not None]
        late = 0
        for t in trips:
            cut = t.order.cutoff_cy
            drop = next((lg for lg in t.legs if lg.leg_type == "DROP_FULL" and lg.done_at), None)
            if cut and drop and drop.done_at > cut:
                late += 1
        pay = Decimal(db.session.scalar(select(func.coalesce(func.sum(TripPayLine.amount), 0)).where(
            TripPayLine.driver_id == d.id, TripPayLine.trip_id.in_([t.id for t in trips] or [0]))))
        out.append({"driver_code": d.driver_code, "driver": d.full_name, "shifts": len(shifts),
                    "hours": round(sum(s.hours or 0 for s in shifts), 1),
                    "km": sum(s.km or 0 for s in shifts), "trips": len(trips),
                    "avg_wait_min": round(sum(waits) / len(waits)) if waits else None,
                    "late_cutoff": late, "trip_pay": str(pay)})
    return out


def ledger_summary(user: User) -> list[dict]:
    if not (has_perm(user, P.SETTLEMENT) or has_perm(user, P.CASH) or has_perm(user, P.REPORT_VIEW)):
        raise Forbidden("Không có quyền")
    rows = db.session.execute(data_scope(user).apply(
        select(LedgerEntry.driver_id, func.sum(LedgerEntry.amount), func.max(LedgerEntry.entry_date))
        .group_by(LedgerEntry.driver_id), LedgerEntry.driver_id)).all()
    out = []
    for driver_id, bal, last in rows:
        d = db.session.get(Driver, driver_id)
        oldest_paid = db.session.scalar(select(func.min(Advance.paid_at)).where(
            Advance.driver_id == driver_id, Advance.status == AdvStatus.PAID, Advance.purpose == "TRIP_COST"))
        out.append({"driver_id": driver_id, "driver": d.full_name, "code": d.driver_code, "balance": str(bal),
                    "last_entry": last.isoformat() if last else None,
                    "oldest_advance_days": (utcnow() - oldest_paid).days if oldest_paid and bal > 0 else None})
    return sorted(out, key=lambda r: -Decimal(r["balance"]))


def to_xlsx(rows: list[dict], columns: list[tuple[str, str]], title: str) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = title[:30]
    _write_table(ws, 1, [lbl for _, lbl in columns], [[r.get(k) for k, _ in columns] for r in rows])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def bank_transfer_xlsx(period_id: int) -> bytes:
    """File chuyển khoản lương (cột chuẩn; ngân hàng khác mẫu thì chỉnh cột ở đây)."""
    rows = []
    for p in db.session.scalars(select(Payroll).where(Payroll.period_id == period_id, Payroll.is_current.is_(True))
                                .order_by(Payroll.driver_code)):
        d = db.session.get(Driver, p.driver_id)
        if p.total_amount <= 0:
            continue
        rows.append({"stt": len(rows) + 1, "holder": d.bank_holder or d.full_name, "account": d.bank_account,
                     "bank": d.bank_name, "amount": float(p.total_amount),
                     "content": f"Luong {p.period.code} {d.driver_code}"})
    from ..models import HrPayslip

    for ps in db.session.scalars(select(HrPayslip).where(HrPayslip.period_id == period_id,
                                                         HrPayslip.is_current.is_(True))
                                 .order_by(HrPayslip.employee_code)):
        if ps.net <= 0:
            continue
        e = ps.employee
        rows.append({"stt": len(rows) + 1, "holder": e.bank_holder or e.full_name, "account": e.bank_account,
                     "bank": e.bank_name, "amount": float(ps.net),
                     "content": f"Luong {ps.period.code} {ps.employee_code}"})
    return to_xlsx(rows, [("stt", "STT"), ("holder", "Tên người nhận"), ("account", "Số tài khoản"),
                          ("bank", "Ngân hàng"), ("amount", "Số tiền"), ("content", "Nội dung")], "ChuyenKhoan")


# ------------------------------------------------------------------ import đơn hàng

ORDER_COLS = ["kind", "ref_no", "customer_code", "shipping_line_code", "vessel", "cutoff_cy", "size_type",
              "container_no", "seal_no", "weight_kg", "loc_a_code", "loc_b_code", "loc_c_code"]


def import_orders(user: User, file_bytes: bytes, commit: bool) -> dict:
    if not has_perm(user, P.DISPATCH):
        raise Forbidden("Không có quyền")
    try:
        ws = load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True).active
    except Exception as exc:
        raise Unprocessable("File Excel không hợp lệ") from exc
    it = ws.iter_rows(values_only=True)
    header = [str(h).strip().lower() if h else "" for h in next(it, [])]
    miss = [c for c in ("kind", "ref_no", "customer_code", "size_type") if c not in header]
    if miss:
        raise Unprocessable(f"Thiếu cột: {', '.join(miss)}")
    idx = {c: header.index(c) for c in ORDER_COLS if c in header}
    by_code = lambda model, code: db.session.scalar(select(model).where(model.code == str(code).strip().upper())) if code else None  # noqa: E731
    preview, seen = [], set()
    for no, raw in enumerate(it, start=2):
        if not raw or all(v in (None, "") for v in raw):
            continue
        r = {c: raw[i] if i < len(raw) else None for c, i in idx.items()}
        errs = []
        kind = str(r.get("kind") or "").strip().upper()
        if kind not in ("EXPORT", "IMPORT", "DOMESTIC"):
            errs.append("kind = EXPORT / IMPORT / DOMESTIC")
        cust = by_code(Customer, r.get("customer_code"))
        if not cust:
            errs.append("Mã khách hàng không tồn tại")
        sl = by_code(ShippingLine, r.get("shipping_line_code"))
        if r.get("shipping_line_code") and not sl:
            errs.append("Mã hãng tàu không tồn tại")
        for k in ("loc_a_code", "loc_b_code", "loc_c_code"):
            if r.get(k) and not by_code(Location, r[k]):
                errs.append(f"{k} không tồn tại")
        cno = str(r.get("container_no") or "").strip().upper() or None
        if cno:
            if not dispatch_service.valid_container_no(cno):
                errs.append("Số cont sai số kiểm tra")
            if cno in seen:
                errs.append("Trùng số cont trong file")
            seen.add(cno)
        preview.append({"row": no, "data": {k: (v.isoformat() if isinstance(v, datetime | date) else v)
                                            for k, v in r.items()}, "errors": errs})
    result = {"total": len(preview), "errors": sum(1 for p in preview if p["errors"]), "rows": preview,
              "committed": False}
    if commit:
        if result["errors"]:
            raise Unprocessable("File còn lỗi", code="IMPORT_HAS_ERRORS", extra={"result": result})
        orders: dict[tuple, Order] = {}
        for p in preview:
            r = p["data"]
            sl = by_code(ShippingLine, r.get("shipping_line_code"))
            key = (r["kind"].upper(), str(r["ref_no"]).strip().upper(), sl.id if sl else None)
            o = orders.get(key) or db.session.scalar(select(Order).where(
                Order.kind == key[0], Order.ref_no == key[1], Order.shipping_line_id == key[2]))
            if o is None:
                cut = r.get("cutoff_cy")
                o = Order(kind=key[0], ref_no=key[1], customer_id=by_code(Customer, r["customer_code"]).id,
                          shipping_line_id=key[2], vessel=r.get("vessel"), source="EXCEL", created_by=user.id,
                          cutoff_cy=datetime.fromisoformat(cut).replace(tzinfo=BUSINESS_TZ) if cut else None)
                db.session.add(o)
                db.session.flush()
            orders[key] = o
            loc = lambda k, r=r: (by_code(Location, r.get(k)).id if r.get(k) else None)  # noqa: E731
            dispatch_service.add_container(user, o.id, str(r["size_type"]).strip().upper(),
                                           r.get("container_no"), r.get("seal_no"),
                                           int(r["weight_kg"]) if r.get("weight_kg") else None,
                                           loc("loc_a_code"), loc("loc_b_code"), loc("loc_c_code"), commit=False)
        db.session.commit()
        result["committed"] = True
        result["orders"] = len(orders)
    return result


_unused = (TripLeg, Vehicle)
