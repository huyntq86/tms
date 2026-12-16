import re
from datetime import date, timedelta
from decimal import Decimal

from flask import Response, abort, flash, g, redirect, render_template, request, session, url_for
from sqlalchemy import func, select

from ..common.audit import audit
from ..common.errors import AppError
from ..common.rbac import P, data_scope, has_perm
from ..common.security import new_sid
from ..common.timeutil import business_date
from ..extensions import db
from ..models import (
    AdjStatus,
    Attendance,
    AttendanceDetail,
    AttStatus,
    AuditLog,
    AuthSession,
    Driver,
    Payroll,
    PayrollAdjustment,
    PayrollPeriod,
    PeriodStatus,
    PricingRule,
    Role,
    Team,
    User,
    Vehicle,
    VehicleAssignment,
    WorkingArea,
    WorkType,
)
from ..services import (
    approval_service,
    attendance_service,
    auth_service,
    catalog_service,
    fleet_service,
    payroll_service,
    period_service,
    report_service,
    user_service,
)
from . import bp
from .support import (
    a_int,
    check_csrf,
    driver_web_enabled,
    f_date,
    f_decimal,
    f_int,
    f_str,
    load_web_user,
    page,
    paged,
    register_template_helpers,
)

register_template_helpers(bp)
bp.before_request(load_web_user)


# ---------------- Auth ----------------

@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        check_csrf()
        try:
            user = auth_service.authenticate(f_str("username") or "", request.form.get("password") or "")
            if user.role == Role.DRIVER and not driver_web_enabled():
                raise AppError("Tài xế vui lòng đăng nhập bằng ứng dụng di động", status=403)
            sess = AuthSession(sid=new_sid(), user_id=user.id, user_agent="web")
            db.session.add(sess)
            audit("auth.login_web", "user", user.id, actor_id=user.id)
            db.session.commit()
            session.clear()
            session.permanent = True
            session.update(uid=user.id, sid=sess.sid)
            nxt = request.args.get("next") or ""
            if not nxt.startswith(request.script_root + "/admin/") and nxt != request.script_root + "/admin":
                nxt = url_for("admin.dashboard")
            if user.role == Role.DRIVER:
                m = re.search(r"/admin/trips/(\d+)$", nxt.split("?")[0])
                nxt = url_for("admin.driver_portal") + (f"#trip-{m.group(1)}" if m else "")
            if user.must_change_password:
                flash("Vui lòng đổi mật khẩu trước khi tiếp tục", "info")
                return redirect(url_for("admin.password"))
            return redirect(nxt)
        except AppError as exc:
            db.session.rollback()
            flash(exc.message, "error")
    return render_template("admin/login.html")


@bp.get("/sso")
def sso():
    """Mở trang web từ app di động: đổi vé 60 giây lấy phiên web dùng chung phiên của app."""
    from itsdangerous import BadSignature, SignatureExpired

    from ..api.v1.app_menu import TICKET_MAX_AGE, ticket_serializer

    try:
        data = ticket_serializer().loads(request.args.get("t", ""), max_age=TICKET_MAX_AGE)
    except SignatureExpired:
        flash("Liên kết từ ứng dụng đã hết hạn, vui lòng mở lại", "error")
        return redirect(url_for("admin.login"))
    except BadSignature:
        abort(400, "Liên kết không hợp lệ")
    sess = db.session.scalar(select(AuthSession).where(AuthSession.sid == data["sid"]))
    user = db.session.get(User, data["uid"])
    if sess is None or sess.revoked_at is not None or sess.user_id != data["uid"] or user is None \
            or not user.is_active or user.role == Role.DRIVER:
        flash("Phiên đăng nhập không còn hiệu lực", "error")
        return redirect(url_for("admin.login"))
    session.clear()
    session.permanent = True
    session.update(uid=user.id, sid=sess.sid, app=0 if request.args.get("browser") else 1)
    nxt = request.args.get("next") or ""
    if not (nxt == request.script_root + "/admin" or nxt.startswith(request.script_root + "/admin/")):
        nxt = url_for("admin.dashboard")
    if user.must_change_password:
        return redirect(url_for("admin.password"))
    return redirect(nxt)


@bp.post("/logout")
def logout():
    check_csrf()
    if session.get("sid"):
        auth_service.logout(session["sid"])
    session.clear()
    return redirect(url_for("admin.login"))


@bp.route("/account/password", methods=["GET", "POST"])
@page()
def password():
    if request.method == "POST":
        auth_service.change_password(g.user, request.form.get("old_password", ""), request.form.get("new_password", ""))
        flash("Đã đổi mật khẩu", "success")
        return redirect(url_for("admin.dashboard"))
    return render_template("admin/password.html")


# ---------------- Dashboard ----------------

def _period_from_args():
    pid = a_int("period_id")
    if pid:
        return db.session.get(PayrollPeriod, pid)
    today = business_date()
    return period_service.find_period(today.year, today.month)


@bp.get("/")
@page()
def dashboard():
    """Trang chủ: toàn bộ chức năng theo phân hệ (đúng quyền + module công ty) và việc đang chờ xử lý."""
    from .support import SECTION_DESC, menu_sections

    sections = [s for s in menu_sections(g.user) if any(ep != "admin.dashboard" for _l, ep in s["items"])]
    todo = _home_todo()
    tiles = []
    for sec in sections:
        eps = [ep for _l, ep in sec["items"] if ep != "admin.dashboard"]
        tiles.append({"title": HOME_TITLE.get(sec["title"], sec["title"]), "icon": sec["icon"], "url": url_for(eps[0]),
                      "desc": SECTION_DESC.get(sec["title"], ""), "count": sum(n for _l, n, ep in todo if ep in eps),
                      "todo": [(label, n) for label, n, ep in todo if ep in eps]})
    return render_template("admin/home.html", tiles=tiles, home=True)


HOME_TITLE = {"Chung": "Thông báo & công việc"}


def _home_todo() -> list[tuple[str, int, str]]:
    """(việc, số lượng, endpoint) đang chờ người dùng này xử lý; chỉ việc thuộc quyền + module đang bật."""
    from ..models import (
        Advance,
        AdvStatus,
        Expense,
        ExpStatus,
        LeaveRequest,
        SettlementRequest,
        Trip,
        TripStatus,
    )
    from ..modules import enabled

    u, out = g.user, []

    def add(label, ep, stmt):
        n = db.session.scalar(stmt) or 0
        if n:
            out.append((label, n, ep))

    if enabled("dispatch") and has_perm(u, P.DISPATCH):
        add("Chuyến chờ giao tài xế", "admin.trips", select(func.count(Trip.id)).where(Trip.status == TripStatus.PLANNED))
    if enabled("dispatch") and has_perm(u, P.TRIP_APPROVE):
        add("Chuyến hoàn thành chờ duyệt", "admin.trips",
            select(func.count(Trip.id)).where(Trip.status == TripStatus.COMPLETED))
    if enabled("finance") and has_perm(u, P.EXPENSE_REVIEW):
        add("Chi phí chờ kế toán kiểm tra", "admin.settle_trips",
            select(func.count(Expense.id)).where(Expense.status == ExpStatus.SUBMITTED))
    if enabled("finance") and has_perm(u, P.SETTLEMENT):
        add("Phiếu đề nghị giải trừ chờ xử lý", "admin.settlement_requests",
            select(func.count(SettlementRequest.id)).where(SettlementRequest.status == "SUBMITTED"))
    if enabled("finance") and has_perm(u, P.ADV_APPROVE):
        add("Tạm ứng chờ duyệt", "admin.advances",
            select(func.count(Advance.id)).where(Advance.status == AdvStatus.REQUESTED))
    if enabled("finance") and has_perm(u, P.CASH):
        add("Tạm ứng đã duyệt chờ chi", "admin.advances",
            select(func.count(Advance.id)).where(Advance.status == AdvStatus.APPROVED))
    if enabled("quote"):
        from ..models import QuoteRequest, QuoteStatus

        if has_perm(u, P.QUOTE_MANAGE):
            add("Yêu cầu báo giá chờ định giá", "admin.quotes",
                select(func.count(QuoteRequest.id)).where(QuoteRequest.status == QuoteStatus.SUBMITTED))
            add("Khách đồng ý báo giá – chờ tạo lệnh", "admin.quotes",
                select(func.count(QuoteRequest.id)).where(QuoteRequest.status == QuoteStatus.ACCEPTED))
        if has_perm(u, P.QUOTE_APPROVE):
            add("Báo giá chờ duyệt", "admin.quotes",
                select(func.count(QuoteRequest.id)).where(QuoteRequest.status == QuoteStatus.PENDING))
    if has_perm(u, P.LEAVE_APPROVE):
        add("Đơn nghỉ chờ duyệt", "admin.leaves",
            select(func.count(LeaveRequest.id)).where(LeaveRequest.status == "PENDING"))
    if enabled("attendance") and has_perm(u, P.ATT_REVIEW):
        add("Chấm công chờ duyệt", "admin.attendances",
            select(func.count(Attendance.id)).where(Attendance.status == AttStatus.SUBMITTED))
    return out


@bp.get("/att-overview")
@page(P.ATT_VIEW, P.ATT_REVIEW, P.PERIOD_VIEW)
def att_overview():
    periods = db.session.scalars(select(PayrollPeriod).order_by(PayrollPeriod.year.desc(), PayrollPeriod.month.desc())).all()
    period = _period_from_args()
    scope = data_scope(g.user)
    stats = {"drivers": db.session.scalar(
        scope.apply(select(func.count(Driver.id)).where(Driver.status == "ACTIVE"), Driver.id))}
    by_status, by_type, daily = {}, [], []
    if period:
        rows = db.session.execute(scope.apply(
            select(Attendance.status, func.count()).where(Attendance.period_id == period.id)
            .group_by(Attendance.status), Attendance.driver_id)).all()
        by_status = dict(rows)
        base = (
            select(AttendanceDetail.work_type_name, AttendanceDetail.unit, func.sum(AttendanceDetail.quantity),
                   func.sum(AttendanceDetail.amount))
            .join(Attendance, Attendance.id == AttendanceDetail.attendance_id)
            .where(Attendance.period_id == period.id,
                   Attendance.status.in_([AttStatus.APPROVED, AttStatus.LOCKED]))
            .group_by(AttendanceDetail.work_type_name, AttendanceDetail.unit)
        )
        by_type = db.session.execute(scope.apply(base, Attendance.driver_id)).all()
        daily = db.session.execute(scope.apply(
            select(Attendance.work_date, func.sum(AttendanceDetail.amount))
            .join(AttendanceDetail, AttendanceDetail.attendance_id == Attendance.id)
            .where(Attendance.period_id == period.id, Attendance.status.in_([AttStatus.APPROVED, AttStatus.LOCKED]))
            .group_by(Attendance.work_date).order_by(Attendance.work_date), Attendance.driver_id)).all()
        stats["approved_qty"] = sum(r[2] or 0 for r in by_type)
        stats["approved_amount"] = sum((r[3] or Decimal(0) for r in by_type), Decimal(0))
        stats["pending"] = by_status.get(AttStatus.SUBMITTED, 0)
    max_daily = max([r[1] for r in daily] or [1])
    profit_today = None
    from ..modules import enabled

    if has_perm(g.user, P.PROFIT_VIEW) and enabled("reports"):
        from ..services import report_v2

        profit_today = report_v2.trip_profit(g.user, business_date(), business_date())["total"]
    return render_template("admin/dashboard.html", periods=periods, period=period, stats=stats,
                           by_status=by_status, by_type=by_type, daily=daily, max_daily=max_daily,
                           profit_today=profit_today)


# ---------------- Attendances ----------------

@bp.get("/attendances")
@page(P.ATT_REVIEW, P.ATT_VIEW)
def attendances():
    period = _period_from_args()
    # Mặc định hiện mọi phiếu (kể cả tài xế vừa vào ca, chưa gửi duyệt); lọc "Chờ duyệt" bằng tham số status
    status = request.args.get("status", "")
    stmt = attendance_service.history_stmt(
        g.user, status=status or None, driver_id=a_int("driver_id"), period_id=period.id if period else None)
    if request.args.get("vehicle_changed"):
        stmt = stmt.where(Attendance.default_vehicle_id.isnot(None),
                          Attendance.default_vehicle_id != Attendance.actual_vehicle_id)
    drivers = db.session.scalars(data_scope(g.user).apply(select(Driver).order_by(Driver.driver_code), Driver.id)).all()
    periods = db.session.scalars(select(PayrollPeriod).order_by(PayrollPeriod.year.desc(), PayrollPeriod.month.desc())).all()
    return render_template("admin/attendances.html", data=paged(stmt), period=period, periods=periods,
                           drivers=drivers, status=status)


@bp.get("/attendances/<int:att_id>")
@page(P.ATT_REVIEW, P.ATT_VIEW)
def attendance_detail(att_id):
    att = attendance_service.get_for_user(att_id, g.user)
    return render_template("admin/attendance_detail.html", a=att)


@bp.post("/attendances/<int:att_id>/<action>")
@page(P.ATT_REVIEW, P.ATT_REVOKE)
def attendance_action(att_id, action):
    version = f_int("version")
    if action == "approve":
        approval_service.approve(g.user, att_id, version)
        flash("Đã duyệt", "success")
    elif action == "reject":
        approval_service.reject(g.user, att_id, f_str("reason"), version)
        flash("Đã trả lại cho tài xế", "success")
    elif action == "revoke":
        approval_service.revoke(g.user, att_id, f_str("reason"))
        flash("Đã thu hồi duyệt", "success")
    else:
        raise AppError("Thao tác không hợp lệ")
    nxt = request.form.get("next")
    return redirect(nxt if nxt and nxt.startswith(request.script_root + "/admin") else url_for("admin.attendance_detail", att_id=att_id))


@bp.post("/attendances/bulk-approve")
@page(P.ATT_REVIEW)
def bulk_approve():
    ids = [int(x) for x in request.form.getlist("ids") if x.isdigit()]
    if not ids:
        flash("Chưa chọn phiếu nào. Chỉ phiếu Chờ duyệt (tài xế đã bấm Gửi duyệt) mới chọn được.", "error")
        return redirect(request.referrer or url_for("admin.attendances"))
    ok, errors = 0, []
    for att_id in ids:
        try:
            approval_service.approve(g.user, att_id)
            ok += 1
        except AppError as exc:
            db.session.rollback()
            errors.append(f"#{att_id}: {exc.message}")
    flash(f"Đã duyệt {ok}/{len(ids)} bản", "success" if not errors else "info")
    for e in errors[:5]:
        flash(e, "error")
    return redirect(request.referrer or url_for("admin.attendances"))


# ---------------- Periods / payroll ----------------

@bp.route("/periods", methods=["GET", "POST"])
@page(P.PERIOD_VIEW)
def periods():
    if request.method == "POST":
        if not has_perm(g.user, P.PERIOD_MANAGE):
            raise AppError("Không có quyền tạo kỳ", status=403)
        p = period_service.create_period(f_int("year", True), f_int("month", True))
        flash(f"Đã tạo kỳ {p.code}", "success")
        return redirect(url_for("admin.period_detail", period_id=p.id))
    rows = db.session.scalars(select(PayrollPeriod).order_by(PayrollPeriod.year.desc(), PayrollPeriod.month.desc())).all()
    totals = dict(db.session.execute(
        select(Payroll.period_id, func.sum(Payroll.total_amount)).where(Payroll.is_current.is_(True))
        .group_by(Payroll.period_id)).all())
    today = business_date()
    return render_template("admin/periods.html", rows=rows, totals=totals, today=today)


@bp.get("/periods/<int:period_id>")
@page(P.PERIOD_VIEW)
def period_detail(period_id):
    period = period_service.get_period(period_id)
    payrolls = []
    if has_perm(g.user, P.PAYROLL_VIEW):
        payrolls = db.session.scalars(payroll_service.payroll_stmt(g.user, period_id=period.id)).all()
    pending = payroll_service.pending_summary(period.id)
    anomalies = approval_service.anomalies(g.user, period.id) if (
        has_perm(g.user, P.ATT_VIEW) or has_perm(g.user, P.ATT_REVIEW)) else None
    adjustments = []
    if has_perm(g.user, P.ADJ_CREATE) or has_perm(g.user, P.ADJ_APPROVE):
        adjustments = db.session.scalars(
            select(PayrollAdjustment).where(PayrollAdjustment.target_period_id == period.id)
            .order_by(PayrollAdjustment.id.desc())).all()
    closed_periods = db.session.scalars(select(PayrollPeriod).where(PayrollPeriod.status == PeriodStatus.CLOSED)
                                        .order_by(PayrollPeriod.year.desc(), PayrollPeriod.month.desc())).all()
    drivers = db.session.scalars(select(Driver).order_by(Driver.driver_code)).all()
    total = sum((p.total_amount for p in payrolls), Decimal(0))
    return render_template("admin/period_detail.html", p=period, payrolls=payrolls, pending=pending,
                           anomalies=anomalies, adjustments=adjustments, closed_periods=closed_periods,
                           drivers=drivers, total=total)


@bp.post("/periods/<int:period_id>/<action>")
@page(P.PERIOD_MANAGE, P.PERIOD_APPROVE, P.PERIOD_CLOSE)
def period_action(period_id, action):
    version = f_int("version")
    if action == "calculate":
        res = payroll_service.calculate(g.user, period_id)
        flash(f"Đã tổng hợp lần {res['calc_run']}: {res['drivers']} tài xế", "success")
    elif action == "approve":
        payroll_service.approve_period(g.user, period_id, version)
        flash("Đã xác nhận kỳ lương", "success")
    elif action == "close":
        payroll_service.close_period(g.user, period_id, version)
        flash("Đã chốt kỳ. Dữ liệu kỳ chuyển sang chỉ đọc.", "success")
    else:
        raise AppError("Thao tác không hợp lệ")
    return redirect(url_for("admin.period_detail", period_id=period_id))


@bp.get("/periods/<int:period_id>/export")
@page(P.REPORT_EXPORT)
def period_export(period_id):
    data, filename = report_service.export_period_xlsx(g.user, period_id)
    return Response(data, mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@bp.get("/payrolls/<int:payroll_id>")
@page(P.PAYROLL_VIEW)
def payroll_detail(payroll_id):
    p = payroll_service.get_payroll(g.user, payroll_id)
    runs = db.session.scalars(select(Payroll).where(Payroll.period_id == p.period_id, Payroll.driver_id == p.driver_id)
                              .order_by(Payroll.calc_run.desc())).all()
    adjustments = db.session.scalars(select(PayrollAdjustment).where(
        PayrollAdjustment.target_period_id == p.period_id, PayrollAdjustment.driver_id == p.driver_id,
        PayrollAdjustment.status == AdjStatus.APPROVED)).all()
    return render_template("admin/payroll_detail.html", p=p, runs=runs, adjustments=adjustments)


@bp.post("/adjustments")
@page(P.ADJ_CREATE)
def adjustment_create():
    payroll_service.create_adjustment(g.user, f_int("driver_id", True), f_int("source_period_id", True),
                                      f_int("target_period_id", True), f_decimal("amount", True),
                                      f_str("reason", True))
    flash("Đã tạo khoản điều chỉnh, chờ duyệt", "success")
    return redirect(request.referrer or url_for("admin.periods"))


@bp.post("/adjustments/<int:adj_id>/<action>")
@page(P.ADJ_APPROVE)
def adjustment_decide(adj_id, action):
    payroll_service.decide_adjustment(g.user, adj_id, action == "approve", f_str("note"))
    flash("Đã xử lý khoản điều chỉnh", "success")
    return redirect(request.referrer or url_for("admin.periods"))


# ---------------- Reports & imports ----------------

@bp.get("/reports")
@page(P.REPORT_VIEW)
def reports():
    today = business_date()
    df = request.args.get("date_from") or today.replace(day=1).isoformat()
    dt = request.args.get("date_to") or today.isoformat()
    group_by = request.args.get("group_by", "driver")
    kw = dict(driver_id=a_int("driver_id"), area_id=a_int("area_id"), work_type_id=a_int("work_type_id"))
    report = report_service.attendance_report(g.user, date.fromisoformat(df), date.fromisoformat(dt),
                                              group_by=group_by, **kw)
    if request.args.get("format") == "xlsx":
        return Response(report_service.report_to_xlsx(report),
                        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="bao_cao_{df}_{dt}.xlsx"'})
    return render_template(
        "admin/reports.html", report=report, df=df, dt=dt, group_by=group_by,
        drivers=db.session.scalars(data_scope(g.user).apply(select(Driver).order_by(Driver.driver_code), Driver.id)).all(),
        work_types=db.session.scalars(select(WorkType).order_by(WorkType.code)).all(),
        areas=db.session.scalars(select(WorkingArea).order_by(WorkingArea.code)).all(),
    )


@bp.route("/imports", methods=["GET", "POST"])
@page(P.IMPORT)
def imports():
    result = None
    if request.method == "POST":
        f = request.files.get("file")
        if not f or not f.filename:
            raise AppError("Chưa chọn file")
        try:
            result = report_service.import_catalog(g.user, f_str("entity", True), f.read(),
                                                   commit=bool(request.form.get("commit")))
            if result["committed"]:
                flash(f"Đã nhập {result['total']} dòng", "success")
        except AppError as exc:
            if exc.code != "IMPORT_HAS_ERRORS":
                raise
            db.session.rollback()
            result = exc.extra["result"]
            flash("File còn lỗi, chưa nhập dữ liệu nào", "error")
    return render_template("admin/imports.html", result=result, specs=report_service.IMPORT_SPECS)


# ---------------- Master data ----------------

@bp.route("/drivers", methods=["GET", "POST"])
@page(P.MASTER_MANAGE, P.ATT_REVIEW)
def drivers():
    if request.method == "POST":
        if not has_perm(g.user, P.MASTER_MANAGE):
            raise AppError("Không có quyền", status=403)
        did = f_int("id")
        fields = dict(full_name=f_str("full_name", True), phone=f_str("phone"), team_id=f_int("team_id"),
                      user_id=f_int("user_id"), id_number=f_str("id_number"), bank_name=f_str("bank_name"),
                      bank_account=f_str("bank_account"), bank_holder=f_str("bank_holder"))
        if did:
            fields["status"] = f_str("status", default="ACTIVE")
            fleet_service.update_driver(did, **fields)
            flash("Đã cập nhật tài xế", "success")
        else:
            fleet_service.create_driver(f_str("driver_code", True), **fields)
            flash("Đã thêm tài xế", "success")
        return redirect(url_for("admin.drivers"))
    stmt = data_scope(g.user).apply(select(Driver).order_by(Driver.driver_code), Driver.id)
    q = request.args.get("q")
    if q:
        stmt = stmt.where(Driver.driver_code.ilike(f"%{q}%") | Driver.full_name.ilike(f"%{q}%"))
    edit = db.session.get(Driver, a_int("edit")) if a_int("edit") else None
    today = business_date()
    data = paged(stmt)
    defaults = {d.id: fleet_service.default_vehicle(d.id, today) for d in data["items"]}
    linked = set(db.session.scalars(select(Driver.user_id).where(Driver.user_id.isnot(None))).all())
    driver_users = [u for u in db.session.scalars(select(User).where(User.role == Role.DRIVER).order_by(User.username))
                    if u.id not in linked or (edit and edit.user_id == u.id)]
    teams = db.session.scalars(select(Team).order_by(Team.code)).all()
    return render_template("admin/drivers.html", data=data, edit=edit, defaults=defaults, teams=teams,
                           driver_users=driver_users, q=q)


@bp.route("/vehicles", methods=["GET", "POST"])
@page(P.MASTER_MANAGE)
def vehicles():
    if request.method == "POST":
        form = f_str("form")
        if form == "vehicle":
            vid = f_int("id")
            if vid:
                fleet_service.update_vehicle(vid, license_plate=f_str("license_plate", True),
                                             vehicle_type=f_str("vehicle_type"), status=f_str("status", default="ACTIVE"))
            else:
                fleet_service.create_vehicle(f_str("license_plate", True), f_str("vehicle_type"))
            flash("Đã lưu xe", "success")
        elif form == "assign":
            fleet_service.create_assignment(f_int("driver_id", True), f_int("vehicle_id", True),
                                            f_date("valid_from", True), f_date("valid_to"), f_str("note"))
            flash("Đã phân bổ xe mặc định", "success")
        elif form == "end":
            fleet_service.end_assignment(f_int("assignment_id", True), f_date("valid_to", True))
            flash("Đã kết thúc phân bổ", "success")
        return redirect(url_for("admin.vehicles"))
    vehicles_ = db.session.scalars(select(Vehicle).order_by(Vehicle.license_plate)).all()
    assignments = db.session.scalars(select(VehicleAssignment).order_by(
        VehicleAssignment.valid_to.is_(None).desc(), VehicleAssignment.valid_from.desc()).limit(200)).all()
    drivers_ = db.session.scalars(select(Driver).where(Driver.status == "ACTIVE").order_by(Driver.driver_code)).all()
    edit = db.session.get(Vehicle, a_int("edit")) if a_int("edit") else None
    return render_template("admin/vehicles.html", vehicles=vehicles_, assignments=assignments, drivers=drivers_,
                           edit=edit, today=business_date())


@bp.route("/catalog", methods=["GET", "POST"])
@page(P.CATALOG_MANAGE)
def catalog():
    if request.method == "POST":
        kind, oid = f_str("kind", True), f_int("id")
        active = request.form.get("active") == "1"
        if kind == "work_type":
            if oid:
                catalog_service.update_work_type(oid, name=f_str("name"), unit=f_str("unit"), active=active)
            else:
                catalog_service.create_work_type(f_str("code", True), f_str("name", True),
                                                 f_str("unit", default="container"))
        else:
            if oid:
                catalog_service.update_area(oid, name=f_str("name"), active=active)
            else:
                catalog_service.create_area(f_str("code", True), f_str("name", True))
        flash("Đã lưu danh mục", "success")
        return redirect(url_for("admin.catalog"))
    return render_template(
        "admin/catalog.html",
        work_types=db.session.scalars(select(WorkType).order_by(WorkType.active.desc(), WorkType.code)).all(),
        areas=db.session.scalars(select(WorkingArea).order_by(WorkingArea.active.desc(), WorkingArea.code)).all(),
    )


def _incl_end(d):
    """Người dùng nhập "áp dụng đến hết ngày D"; hệ thống lưu mốc kết thúc không gồm = D + 1."""
    return d + timedelta(days=1) if d else None


@bp.route("/pricing", methods=["GET", "POST"])
@page(P.CATALOG_VIEW)
def pricing():
    if request.method == "POST":
        if not has_perm(g.user, P.PRICING_MANAGE):
            raise AppError("Chỉ Kế toán được quản lý giá", status=403)
        action = f_str("action", default="create")
        if action == "create":
            catalog_service.create_rule(f_int("work_type_id", True), f_int("area_id", True), f_decimal("price", True),
                                        f_date("valid_from", True), _incl_end(f_date("valid_to_incl")), f_str("note"),
                                        actor_id=g.user.id)
            flash("Đã thêm đơn giá", "success")
        elif action == "end":
            catalog_service.update_rule(f_int("id", True), valid_to=_incl_end(f_date("valid_to_incl", True)))
            flash("Đã kết thúc hiệu lực", "success")
        elif action == "delete":
            catalog_service.delete_rule(f_int("id", True))
            flash("Đã xóa đơn giá chưa sử dụng", "success")
        return redirect(url_for("admin.pricing", **{k: v for k, v in request.args.items()}))
    stmt = select(PricingRule).order_by(PricingRule.work_type_id, PricingRule.area_id, PricingRule.valid_from.desc())
    if a_int("work_type_id"):
        stmt = stmt.where(PricingRule.work_type_id == a_int("work_type_id"))
    if a_int("area_id"):
        stmt = stmt.where(PricingRule.area_id == a_int("area_id"))
    rules = db.session.scalars(stmt).all()
    used = {r.id for r in rules if catalog_service.rule_in_use(r.id)}
    today = business_date()
    return render_template(
        "admin/pricing.html", rules=rules, used=used, today=today, one_day=timedelta(days=1),
        work_types=db.session.scalars(select(WorkType).order_by(WorkType.code)).all(),
        areas=db.session.scalars(select(WorkingArea).order_by(WorkingArea.code)).all(),
        tomorrow=today + timedelta(days=1),
    )


# ---------------- Users & audit ----------------

@bp.route("/users", methods=["GET", "POST"])
@page(P.USER_MANAGE)
def users():
    if request.method == "POST":
        action = f_str("action", True)
        uid = f_int("id")
        team_ids = [int(x) for x in request.form.getlist("team_ids") if x.isdigit()]
        if action == "create":
            user_service.create_user(f_str("username", True), request.form.get("password", ""),
                                     f_str("full_name", True), f_str("role", True), team_ids)
            flash("Đã tạo tài khoản (người dùng phải đổi mật khẩu khi đăng nhập lần đầu)", "success")
        elif action == "update":
            user_service.update_user(uid, f_str("full_name"), f_str("role"), team_ids)
            flash("Đã cập nhật", "success")
        elif action in ("lock", "unlock"):
            user_service.set_status(uid, "LOCKED" if action == "lock" else "ACTIVE", g.user.id)
            flash("Đã cập nhật trạng thái", "success")
        elif action == "reset":
            user_service.reset_password(uid, request.form.get("password", ""))
            flash("Đã đặt lại mật khẩu và thu hồi các phiên đăng nhập", "success")
        elif action == "team":
            user_service.create_team(f_str("code", True), f_str("name", True))
            flash("Đã tạo đội", "success")
        return redirect(url_for("admin.users"))
    stmt = user_service.list_users(request.args.get("q"))
    edit = db.session.get(User, a_int("edit")) if a_int("edit") else None
    return render_template("admin/users.html", data=paged(stmt, 50), edit=edit,
                           teams=db.session.scalars(select(Team).order_by(Team.code)).all(), roles=Role.LABELS,
                           role_choices=_role_choices(edit))


def _role_choices(edit) -> dict:
    """Vai trò chọn được khi tạo / sửa tài khoản: bỏ vai trò thuộc module công ty đang tắt (trừ vai trò đang có)."""
    from ..modules import ROLE_MODULE, enabled_any

    return {k: v for k, v in Role.LABELS.items()
            if k not in ROLE_MODULE or enabled_any(*ROLE_MODULE[k]) or (edit is not None and edit.role == k)}


@bp.get("/audit", endpoint="audit")
@page(P.AUDIT_VIEW)
def audit_page():
    stmt = select(AuditLog).order_by(AuditLog.id.desc())
    if request.args.get("action"):
        stmt = stmt.where(AuditLog.action.ilike(f"{request.args['action']}%"))
    if request.args.get("entity_type"):
        stmt = stmt.where(AuditLog.entity_type == request.args["entity_type"])
    data = paged(stmt, 50)
    actor_ids = {a.actor_id for a in data["items"] if a.actor_id}
    actors = {u.id: u.username for u in db.session.scalars(select(User).where(User.id.in_(actor_ids)))} if actor_ids else {}
    return render_template("admin/audit.html", data=data, actors=actors)

