"""Giải trừ chi phí theo chuyến (kế toán) và dashboard chi phí (quản lý / giám đốc)."""

from datetime import date, timedelta

from flask import flash, g, redirect, render_template, request, url_for

from ..common.rbac import P
from ..common.timeutil import business_date
from ..models import AdvStatus, ExpStatus, MgrStatus, ReqStatus, TripStatus
from ..models.ops import LegStatus, LegType
from ..services import cash_service, settlement_service
from . import bp
from .support import a_int, f_int, f_str, page
from .views_v2 import _a_date, _drivers


def _period(default_days: int = 30) -> tuple[date, date]:
    today = business_date()
    q = request.args.get("range")
    if q == "month":
        return today.replace(day=1), today
    if q == "last_month":
        end = today.replace(day=1) - timedelta(days=1)
        return end.replace(day=1), end
    if q and q.isdigit():
        return today - timedelta(days=int(q) - 1), today
    d_from = _a_date("date_from", today - timedelta(days=default_days - 1))
    d_to = _a_date("date_to", today)
    return (d_to, d_from) if d_from > d_to else (d_from, d_to)


@bp.route("/settle/trips")
@page(P.SETTLEMENT, P.EXPENSE_VIEW, P.EXPENSE_MGR, P.EXPENSE_REVIEW)
def settle_trips():
    d_from, d_to = _period()
    state = request.args.get("state", "")
    rows = settlement_service.trip_rows(g.user, d_from, d_to, state or None, a_int("driver_id"), request.args.get("q"))
    counts = {}
    for r in settlement_service.trip_rows(g.user, d_from, d_to, None, a_int("driver_id"), request.args.get("q")) \
            if state else rows:
        counts[r["state"]] = counts.get(r["state"], 0) + 1
    return render_template("admin/settle_trips.html", rows=rows, d_from=d_from, d_to=d_to, state=state, counts=counts,
                           labels=settlement_service.TRIP_STATE_LABELS, drivers=_drivers())


@bp.route("/settle/trips/<int:trip_id>", methods=["GET", "POST"])
@page(P.SETTLEMENT, P.EXPENSE_VIEW, P.EXPENSE_MGR, P.EXPENSE_REVIEW)
def settle_trip(trip_id):
    if request.method == "POST":
        act = request.form.get("action")
        if act in ("approve", "reject"):
            cash_service.review_expense(g.user, f_int("id", True), act == "approve", f_str("note"),
                                        invoice_no=f_str("invoice_no"), supplier_tax_code=f_str("supplier_tax_code"))
            flash("Đã kiểm tra khoản chi phí", "success")
        elif act in ("mgr_approve", "mgr_reject"):
            cash_service.mgr_decide_expense(g.user, f_int("id", True), act == "mgr_approve", f_str("note"))
            flash("Đã ghi nhận ý kiến quản lý", "success")
        elif act == "approve_clean":
            n = settlement_service.approve_clean(g.user, trip_id)
            flash(f"Đã xác nhận hợp lệ {n} khoản không có cảnh báo" if n else "Không có khoản nào đủ điều kiện duyệt nhanh",
                  "success" if n else "info")
        elif act == "settle":
            done = settlement_service.settle_trip(g.user, trip_id, f_str("resolution") or "CARRY", f_str("note"))
            flash("Đã giải trừ: " + ", ".join(f"{s.code} ({s.expense_total:,.0f} đ)" for s in done), "success")
        return redirect(url_for("admin.settle_trip", trip_id=trip_id))
    v = settlement_service.trip_view(g.user, trip_id)
    return render_template("admin/settle_trip.html", **v, ExpStatus=ExpStatus, MgrStatus=MgrStatus,
                           ReqStatus=ReqStatus, AdvStatus=AdvStatus, TripStatus=TripStatus, LegType=LegType,
                           LegStatus=LegStatus, labels=settlement_service.TRIP_STATE_LABELS)


@bp.route("/settle/trips/<int:trip_id>/print")
@page(P.SETTLEMENT, P.EXPENSE_VIEW, P.EXPENSE_MGR, P.EXPENSE_REVIEW)
def settle_trip_print(trip_id):
    v = settlement_service.trip_view(g.user, trip_id)
    return render_template("admin/settle_trip_print.html", **v, ExpStatus=ExpStatus, now=business_date())


@bp.route("/cost-dashboard")
@page(P.PROFIT_VIEW, P.REPORT_VIEW)
def cost_dashboard():
    d_from, d_to = _period(30)
    data = settlement_service.dashboard(g.user, d_from, d_to)
    peak = max((x["invoice"] + x["no_invoice"] for x in data["days"]), default=0)
    return render_template("admin/cost_dashboard.html", d=data, d_from=d_from, d_to=d_to, chart_top=_nice_max(peak),
                           short_money=_short_money)


def _nice_max(v) -> float:
    """Mốc trên cùng của trục: 1 / 2 / 4 / 6 / 8 x 10^n vừa lớn hơn giá trị lớn nhất."""
    v = float(v or 0)
    if v <= 0:
        return 1_000_000.0
    mag = 10 ** (len(str(int(v))) - 1)
    for m in (1, 2, 4, 6, 8, 10):  # chia 4 vạch vẫn ra số tròn
        if m * mag >= v:
            return m * mag
    return 10.0 * mag


def _short_money(v) -> str:
    v = float(v)
    if v >= 1e9:
        return f"{v / 1e9:.1f}".rstrip("0").rstrip(".") + " tỷ"
    if v >= 1e6:
        return f"{v / 1e6:.1f}".rstrip("0").rstrip(".") + " tr"
    if v >= 1e3:
        return f"{v / 1e3:.0f} k"
    return f"{v:.0f}"


# ================================================================== phân quyền theo vai trò

@bp.route("/permissions", methods=["GET", "POST"])
@page(P.USER_MANAGE)
def permissions():
    from sqlalchemy import func, select

    from ..common.rbac import FIXED_ROLES, IDENTITY_PERMS, PERM_GROUPS, ROLE_PERMS, role_perms
    from ..extensions import db
    from ..models import Role, User
    from ..services import user_service

    roles = [r for r in (Role.ADMIN, Role.MANAGER, Role.CLOSER, Role.ACCOUNTANT, Role.CASHIER, Role.SHIFT_LEAD,
                         Role.DISPATCHER, Role.HR, Role.DRIVER)]
    from ..modules import ROLE_MODULE, enabled_any, perm_visible

    counts = dict(db.session.execute(select(User.role, func.count()).where(User.status == "ACTIVE")
                                     .group_by(User.role)).all())
    # vai trò / quyền thuộc module công ty đang tắt (console) thì ẩn; khi lưu giữ nguyên phần bị ẩn
    shown = [r for r in roles if r not in ROLE_MODULE or enabled_any(*ROLE_MODULE[r]) or counts.get(r)]
    if request.method == "POST":
        if request.form.get("action") == "reset":
            user_service.save_role_perms(g.user, {r: set(ROLE_PERMS.get(r, set())) for r in roles})
            flash("Đã khôi phục phân quyền mặc định", "success")
        else:
            granted = {r: set() for r in roles}
            for key in request.form.getlist("p"):
                role, _, perm = key.partition("|")
                if role in granted:
                    granted[role].add(perm)
            for r in roles:
                if r not in shown:
                    granted[r] = set(role_perms(r))
                else:
                    granted[r] |= {p for p in role_perms(r) if not perm_visible(p)}
            n = user_service.save_role_perms(g.user, granted)
            flash(f"Đã lưu phân quyền ({n} thay đổi so với mặc định). Người dùng thấy quyền mới ở lần tải trang kế tiếp.",
                  "success")
        return redirect(url_for("admin.permissions"))
    eff = {r: role_perms(r) for r in roles}
    groups = [(name, rows2) for name, rows in PERM_GROUPS if (rows2 := [(p, lb) for p, lb in rows if perm_visible(p)])]
    return render_template("admin/permissions.html", roles=shown, groups=groups, eff=eff, defaults=ROLE_PERMS,
                           fixed=FIXED_ROLES, identity=IDENTITY_PERMS, counts=counts, Role=Role)


@bp.post("/doc-read")
@page()
def doc_read():
    """Web: đọc hóa đơn / booking từ ảnh, PDF, XML, mã QR -> JSON để điền sẵn form (người dùng xem lại rồi lưu)."""
    from flask import jsonify

    from ..common.errors import AppError
    from ..services import doc_reader

    f = request.files.get("file")
    try:
        return jsonify(doc_reader.read(request.form.get("kind") or "invoice", f.read() if f else None,
                                       f.filename if f else None, f.mimetype if f else None,
                                       qr=request.form.get("qr"), text=request.form.get("text")))
    except AppError as e:
        return jsonify({"error": {"code": e.code, "message": e.message}}), 422
