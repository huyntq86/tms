"""Giải trừ chi phí theo chuyến cho kế toán + dashboard chi phí cho quản lý / giám đốc.

- Đối chiếu tự động từng khoản chi phí tài xế kê với kế hoạch điều độ (container, chặng, thời gian, định mức).
- Tổng hợp chi phí, tạm ứng, phiếu đề nghị theo chuyến; duyệt nhanh khoản "sạch"; giải trừ cả chuyến một lần.
"""

from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal
from statistics import median

from sqlalchemy import func, select

from ..common.errors import Conflict, Forbidden, NotFound
from ..common.rbac import P, data_scope, has_perm, require_perm
from ..common.timeutil import BUSINESS_TZ, business_date, utcnow
from ..extensions import db
from ..models import (
    Advance,
    AdvStatus,
    Expense,
    ExpStatus,
    LedgerEntry,
    MgrStatus,
    Order,
    ReqStatus,
    SettlementRequest,
    Trip,
    TripStatus,
    User,
)
from ..models.master import LocKind
from . import attachment_service, cash_service

ZERO = Decimal(0)

# Chặng có nâng / hạ container (phí Lo-lo) khi diễn ra ở cảng / depot
LIFT_ON_LEGS = {"PICKUP_EMPTY", "PICKUP_FULL"}
LIFT_OFF_LEGS = {"DROP_FULL", "RETURN_EMPTY"}
LIFT_PLACES = {LocKind.PORT, LocKind.DEPOT}

# Trạng thái giải trừ của một chuyến (để lọc danh sách)
T_REVIEW, T_MGR, T_READY, T_DONE, T_NONE = "REVIEW", "MGR", "READY", "DONE", "NONE"
TRIP_STATE_LABELS = {T_REVIEW: "Chờ kế toán kiểm tra", T_MGR: "Chờ quản lý duyệt", T_READY: "Sẵn sàng giải trừ",
                     T_DONE: "Đã giải trừ xong", T_NONE: "Chưa có chi phí"}


def _can_view(user: User) -> bool:
    return any(has_perm(user, p) for p in (P.SETTLEMENT, P.EXPENSE_VIEW, P.EXPENSE_MGR, P.EXPENSE_REVIEW))


def _dt(d: date) -> datetime:
    return datetime.combine(d, datetime.min.time(), tzinfo=BUSINESS_TZ)


def _local_day(v: datetime | None) -> date | None:
    return v.astimezone(BUSINESS_TZ).date() if v else None


# ================================================================== đối chiếu với kế hoạch điều độ

def _typical(category_id: int) -> tuple[Decimal | None, int]:
    """Mức chi thường gặp (trung vị 120 ngày gần nhất, khoản đã hợp lệ) của một loại phí."""
    since = business_date() - timedelta(days=120)
    vals = db.session.scalars(select(Expense.total).where(
        Expense.category_id == category_id, Expense.status.in_([ExpStatus.APPROVED, ExpStatus.SETTLED]),
        Expense.spent_on >= since).limit(500)).all()
    return (Decimal(median(vals)) if len(vals) >= 5 else None), len(vals)


def expense_checks(trip: Trip | None, exps: list[Expense], files: dict[int, list] | None = None) -> dict[int, list]:
    """Cảnh báo cho từng khoản: [(mức 'warn' | 'info', nội dung)]. Không chặn nghiệp vụ, chỉ để kế toán xem kỹ."""
    out: dict[int, list] = {e.id: [] for e in exps}
    typical: dict[int, tuple] = {}
    live = [e for e in exps if e.status != ExpStatus.REJECTED]
    trip_conts = {tc.container_id for tc in trip.trip_containers} if trip else set()
    start = end = None
    if trip:
        first = trip.assigned_at or trip.planned_start or trip.created_at
        start = (_local_day(first) or business_date()) - timedelta(days=1)
        last = trip.completed_at or max((lg.done_at for lg in trip.legs if lg.done_at), default=None)
        end = (_local_day(last) + timedelta(days=3)) if last else None
    lift_on = sum(1 for lg in (trip.legs if trip else []) if lg.leg_type in LIFT_ON_LEGS
                  and lg.location and lg.location.kind in LIFT_PLACES)
    lift_off = sum(1 for lg in (trip.legs if trip else []) if lg.leg_type in LIFT_OFF_LEGS
                   and lg.location and lg.location.kind in LIFT_PLACES)
    n_cont = max(len(trip_conts), 1)
    seen: dict[tuple, int] = {}
    for e in exps:
        msgs = out[e.id]
        if e.status == ExpStatus.REJECTED:
            continue
        cat = e.category
        if trip and e.container_id and e.container_id not in trip_conts:
            msgs.append(("warn", "Container không thuộc chuyến theo lệnh điều độ"))
        if trip and len(trip_conts) > 1 and not e.container_id and cat.report_group in ("LIFT_ON", "LIFT_OFF"):
            msgs.append(("info", "Chuyến nhiều cont: chưa ghi phí này của cont nào"))
        if start and e.spent_on < start:
            msgs.append(("warn", f"Ngày chi {e.spent_on:%d/%m} trước khi nhận lệnh"))
        if end and e.spent_on > end:
            msgs.append(("warn", f"Ngày chi {e.spent_on:%d/%m} sau khi chuyến đã xong"))
        if not trip and e.driver_id:
            msgs.append(("info", "Không gắn chuyến"))
        if trip and cat.report_group == "LIFT_ON" and lift_on == 0:
            msgs.append(("warn", "Lệnh không có chặng nâng cont ở cảng / depot"))
        if trip and cat.report_group == "LIFT_OFF" and lift_off == 0:
            msgs.append(("warn", "Lệnh không có chặng hạ cont ở cảng / depot"))
        if cat.max_amount and e.total > cat.max_amount:
            msgs.append(("warn", f"Vượt mức tối đa {cat.max_amount:,.0f} đ / lần"))
        if cat.id not in typical:
            typical[cat.id] = _typical(cat.id)
        med, _n = typical[cat.id]
        if med and e.total > med * Decimal("1.5"):
            msgs.append(("warn", f"Cao hơn mức thường gặp ({med:,.0f} đ)"))
        if cat.requires_invoice and not e.has_invoice:
            msgs.append(("warn", "Loại phí này bắt buộc có hóa đơn"))
        if e.has_invoice and files is not None and not files.get(e.id):
            msgs.append(("warn", "Có hóa đơn nhưng chưa đính kèm ảnh / PDF"))
        if e.has_invoice and not e.supplier_tax_code:
            msgs.append(("info", "Thiếu MST nhà cung cấp"))
        key = (cat.id, e.container_id, e.total)
        if key in seen:
            msgs.append(("warn", f"Trùng loại phí, cont và số tiền với khoản #{seen[key]}"))
        else:
            seen[key] = e.id
    # Số lần nâng / hạ kê vượt số chặng theo lệnh
    if trip:
        for grp, legs, label in (("LIFT_ON", lift_on, "nâng"), ("LIFT_OFF", lift_off, "hạ")):
            rows = [e for e in live if e.category.report_group == grp]
            if legs and len(rows) > legs * n_cont:
                for e in rows:
                    out[e.id].append(("warn", f"Kê {len(rows)} lần phí {label}, lệnh chỉ có {legs * n_cont}"))
    return out


def expected_missing(trip: Trip, exps: list[Expense]) -> list[str]:
    """Chi phí dự kiến theo lệnh điều độ nhưng tài xế chưa kê (để nhắc, không bắt buộc)."""
    groups = {e.category.report_group for e in exps if e.status != ExpStatus.REJECTED}
    out = []
    for lg in trip.legs:
        if not lg.location or lg.location.kind not in LIFT_PLACES or lg.status != "DONE":
            continue
        if lg.leg_type in LIFT_ON_LEGS and "LIFT_ON" not in groups:
            out.append(f"Phí nâng tại {lg.location.name}")
        if lg.leg_type in LIFT_OFF_LEGS and "LIFT_OFF" not in groups:
            out.append(f"Phí hạ tại {lg.location.name}")
    return out


# ================================================================== tổng hợp theo chuyến

def _trip_numbers(exps: list[Expense]) -> dict:
    n = defaultdict(Decimal)
    for e in exps:
        if e.status == ExpStatus.REJECTED:
            n["rejected"] += e.total
            continue
        n["declared"] += e.total
        n["invoice" if e.has_invoice else "no_invoice"] += e.total
        if e.status == ExpStatus.SUBMITTED:
            n["mgr_wait" if e.mgr_status == MgrStatus.PENDING else "review_wait"] += e.total
        elif e.status == ExpStatus.APPROVED:
            n["approved" if e.payment_source != "COMPANY" else "company"] += e.total
        elif e.status == ExpStatus.SETTLED:
            n["settled"] += e.total
    return n


def _state(n: dict, count: int) -> str:
    if not count:
        return T_NONE
    if n["review_wait"]:
        return T_REVIEW
    if n["mgr_wait"]:
        return T_MGR
    if n["approved"]:
        return T_READY
    return T_DONE


def trip_rows(user: User, date_from: date, date_to: date, state: str | None = None, driver_id: int | None = None,
              q: str | None = None) -> list[dict]:
    """Chuyến có chi phí tài xế kê trong khoảng ngày (theo ngày hoàn thành / dự kiến của chuyến)."""
    if not _can_view(user):
        raise Forbidden("Không có quyền")
    when = func.coalesce(Trip.completed_at, Trip.planned_start, Trip.created_at)
    stmt = (select(Trip).join(Order).where(Trip.status != TripStatus.CANCELLED,
                                           when >= _dt(date_from), when < _dt(date_to + timedelta(days=1)),
                                           Trip.id.in_(select(Expense.trip_id).where(Expense.trip_id.isnot(None))))
            .order_by(when.desc()))
    scope = data_scope(user)
    if not scope.all:
        stmt = scope.apply(stmt, Trip.driver_id)
    if driver_id:
        stmt = stmt.where(Trip.driver_id == driver_id)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(Trip.code.ilike(like) | Order.ref_no.ilike(like))
    trips = db.session.scalars(stmt.limit(500)).all()
    ids = [t.id for t in trips]
    by_trip = defaultdict(list)
    for e in db.session.scalars(select(Expense).where(Expense.trip_id.in_(ids or [0]))):
        by_trip[e.trip_id].append(e)
    reqs = defaultdict(list)
    for r in db.session.scalars(select(SettlementRequest).where(SettlementRequest.trip_id.in_(ids or [0]),
                                                                SettlementRequest.status == ReqStatus.SUBMITTED)):
        reqs[r.trip_id].append(r)
    adv = dict(db.session.execute(select(Advance.trip_id, func.sum(Advance.amount)).where(
        Advance.trip_id.in_(ids or [0]), Advance.status == AdvStatus.PAID).group_by(Advance.trip_id)).all())
    out = []
    for t in trips:
        exps = by_trip[t.id]
        n = _trip_numbers(exps)
        st = _state(n, len(exps))
        if state and st != state:
            continue
        out.append({"trip": t, "n": n, "state": st, "state_label": TRIP_STATE_LABELS[st], "count": len(exps),
                    "requests": reqs[t.id], "advance": adv.get(t.id) or ZERO,
                    "day": _local_day(t.completed_at or t.planned_start or t.created_at)})
    return out


def trip_view(user: User, trip_id: int) -> dict:
    """Toàn bộ thông tin để kế toán đối chiếu và giải trừ một chuyến."""
    from . import dispatch_service

    if not _can_view(user):
        raise Forbidden("Không có quyền")
    t = db.session.get(Trip, trip_id)
    if t is None:
        raise NotFound("Không tìm thấy chuyến")
    scope = data_scope(user)
    if not scope.all and t.driver and not scope.allows_driver(t.driver):
        raise NotFound("Không tìm thấy chuyến")
    exps = db.session.scalars(select(Expense).where(Expense.trip_id == t.id).order_by(Expense.spent_on, Expense.id)).all()
    files = {e.id: attachment_service.list_for("EXPENSE", e.id) for e in exps}
    events = [(ev, attachment_service.list_for("TRIP_EVENT", ev.id)) for ev in dispatch_service.events(t)]
    reqs = db.session.scalars(select(SettlementRequest).where(SettlementRequest.trip_id == t.id)
                              .order_by(SettlementRequest.id)).all()
    advances = db.session.scalars(select(Advance).where(Advance.trip_id == t.id).order_by(Advance.id)).all()
    drivers = {e.driver for e in exps if e.driver} | ({t.driver} if t.driver else set())
    n = _trip_numbers(exps)
    by_cat = defaultdict(lambda: [0, ZERO])
    for e in exps:
        if e.status != ExpStatus.REJECTED:
            by_cat[e.category.name][0] += 1
            by_cat[e.category.name][1] += e.total
    by_cont = defaultdict(lambda: ZERO)
    for e in exps:
        if e.status != ExpStatus.REJECTED:
            by_cont[e.container.container_no if e.container else "Không ghi cont"] += e.total
    return {
        "t": t, "exps": exps, "files": files, "events": events, "requests": reqs, "advances": advances,
        "checks": expense_checks(t, exps, files), "missing": expected_missing(t, exps), "n": n,
        "state": _state(n, len(exps)), "by_cat": sorted(by_cat.items(), key=lambda kv: -kv[1][1]),
        "by_cont": sorted(by_cont.items()),
        "balances": {d.id: (d, cash_service.ledger_balance(d.id)) for d in drivers},
        "adv_paid": sum((a.amount for a in advances if a.status == AdvStatus.PAID), ZERO),
    }


def approve_clean(user: User, trip_id: int) -> int:
    """Duyệt nhanh: xác nhận hợp lệ mọi khoản chờ kiểm tra không có cảnh báo (khoản ngoài HĐ phải được QL duyệt)."""
    require_perm(user, P.EXPENSE_REVIEW)
    v = trip_view(user, trip_id)
    n = 0
    for e in v["exps"]:
        if e.status != ExpStatus.SUBMITTED or e.mgr_status == MgrStatus.PENDING:
            continue
        if any(level == "warn" for level, _ in v["checks"][e.id]):
            continue
        cash_service.review_expense(user, e.id, True, "Duyệt nhanh: khớp lệnh điều độ")
        n += 1
    return n


def settle_trip(user: User, trip_id: int, resolution: str = "CARRY", note: str | None = None) -> list:
    """Giải trừ cả chuyến: giải trừ các phiếu đề nghị đang chờ rồi các khoản hợp lệ còn lại (mỗi tài xế một phiếu)."""
    require_perm(user, P.SETTLEMENT)
    v = trip_view(user, trip_id)
    t = v["t"]
    if v["n"]["review_wait"] or v["n"]["mgr_wait"]:
        raise Conflict("Còn khoản chi phí chưa kiểm tra / chờ quản lý duyệt", code="NOT_REVIEWED")
    done = []
    for r in v["requests"]:
        if r.status == ReqStatus.SUBMITTED:
            if any(e.status == ExpStatus.APPROVED for e in r.expenses):
                done.append(cash_service.settle_request(user, r.id, resolution, note).settlement)
            else:
                cash_service.return_request(user, r.id, "Không có khoản hợp lệ để giải trừ")
    db.session.expire_all()
    rest = defaultdict(list)
    for e in db.session.scalars(select(Expense).where(Expense.trip_id == t.id, Expense.status == ExpStatus.APPROVED,
                                                      Expense.settlement_id.is_(None),
                                                      Expense.payment_source != "COMPANY",
                                                      Expense.driver_id.isnot(None))):
        rest[e.driver_id].append(e.id)
    for driver_id, ids in rest.items():
        done.append(cash_service.create_settlement(user, driver_id, ids, resolution,
                                                   (note or "") + f" · Giải trừ theo chuyến {t.code}"))
    if not done:
        raise Conflict("Chuyến không còn khoản hợp lệ nào chờ giải trừ", code="NOTHING_TO_SETTLE")
    return done


# ================================================================== dashboard chi phí

def dashboard(user: User, date_from: date, date_to: date) -> dict:
    """Số liệu cho quản lý / giám đốc: chi phí, giải trừ, tạm ứng, doanh thu - lãi lỗ trong kỳ."""
    if not (has_perm(user, P.PROFIT_VIEW) or has_perm(user, P.REPORT_VIEW)):
        raise Forbidden("Không có quyền xem báo cáo")
    from . import report_v2

    scope = data_scope(user)
    stmt = select(Expense).where(Expense.spent_on >= date_from, Expense.spent_on <= date_to)
    if not scope.all:
        stmt = scope.apply(stmt, Expense.driver_id)
    exps = db.session.scalars(stmt).all()
    tot = _trip_numbers(exps)
    by_day = defaultdict(lambda: [ZERO, ZERO])
    by_group = defaultdict(lambda: ZERO)
    by_driver = defaultdict(lambda: ZERO)
    by_customer = defaultdict(lambda: ZERO)
    trips_with_exp, conts = set(), set()
    flagged = 0
    for e in exps:
        if e.status == ExpStatus.REJECTED:
            continue
        by_day[e.spent_on][0 if e.has_invoice else 1] += e.total
        by_group[e.category.name] += e.total
        if e.driver:
            by_driver[e.driver.full_name] += e.total
        if e.trip:
            trips_with_exp.add(e.trip_id)
            by_customer[e.trip.order.customer.name] += e.total
            conts.update(tc.container_id for tc in e.trip.trip_containers)
    days, d = [], date_from
    while d <= date_to and len(days) < 93:
        days.append({"day": d, "invoice": by_day[d][0], "no_invoice": by_day[d][1]})
        d += timedelta(days=1)
    # cảnh báo đối chiếu trên các khoản chờ kiểm tra
    pending = [e for e in exps if e.status == ExpStatus.SUBMITTED]
    by_trip = defaultdict(list)
    for e in pending:
        by_trip[e.trip_id].append(e)
    for trip_id, rows in by_trip.items():
        chk = expense_checks(db.session.get(Trip, trip_id) if trip_id else None, rows)
        flagged += sum(1 for v in chk.values() if any(lv == "warn" for lv, _ in v))
    # phiếu đề nghị đang chờ và tuổi phiếu
    rq = select(SettlementRequest).where(SettlementRequest.status == ReqStatus.SUBMITTED)
    if not scope.all:
        rq = scope.apply(rq, SettlementRequest.driver_id)
    open_reqs = db.session.scalars(rq).all()
    now = utcnow()
    ages = [(now - r.created_at).total_seconds() / 86400 for r in open_reqs]
    # tạm ứng: dư nợ toàn công ty và đã chi trong kỳ
    bal_rows = db.session.execute(scope.apply(select(LedgerEntry.driver_id, func.sum(LedgerEntry.amount))
                                              .group_by(LedgerEntry.driver_id), LedgerEntry.driver_id)).all()
    owed = sum((b for _, b in bal_rows if b > 0), ZERO)
    company_owes = -sum((b for _, b in bal_rows if b < 0), ZERO)
    adv_q = select(func.coalesce(func.sum(Advance.amount), 0)).where(
        Advance.status == AdvStatus.PAID, Advance.paid_at >= _dt(date_from), Advance.paid_at < _dt(date_to + timedelta(days=1)))
    if not scope.all:
        adv_q = scope.apply(adv_q, Advance.driver_id)
    adv_paid = Decimal(db.session.scalar(adv_q) or 0)
    ledger = report_v2.ledger_summary(user) if any(has_perm(user, p) for p in (P.SETTLEMENT, P.CASH, P.REPORT_VIEW)) \
        else []
    profit = report_v2.trip_profit(user, date_from, date_to)["total"] if has_perm(user, P.PROFIT_VIEW) else None
    live = tot["declared"]
    top = lambda m, k=8: sorted(m.items(), key=lambda kv: -kv[1])[:k]  # noqa: E731
    return {
        "tot": tot, "count": sum(1 for e in exps if e.status != ExpStatus.REJECTED),
        "days": days, "groups": top(by_group, 10), "drivers": top(by_driver), "customers": top(by_customer),
        "invoice_pct": round(float(tot["invoice"] / live * 100), 1) if live else None,
        "per_trip": (live / len(trips_with_exp)) if trips_with_exp else None,
        "per_cont": (live / len(conts)) if conts else None, "trips": len(trips_with_exp),
        "flagged": flagged, "open_reqs": len(open_reqs), "open_reqs_total": sum((r.requested_total for r in open_reqs), ZERO),
        "oldest_req_days": round(max(ages), 1) if ages else None,
        "avg_req_days": round(sum(ages) / len(ages), 1) if ages else None,
        "owed": owed, "company_owes": company_owes, "adv_paid": adv_paid, "ledger": ledger[:8], "profit": profit,
    }
