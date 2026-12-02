"""Phiên đăng nhập web, CSRF, menu theo quyền, xử lý lỗi nghiệp vụ thành thông báo."""

import secrets
from datetime import date
from decimal import Decimal, InvalidOperation
from functools import wraps

from flask import abort, current_app, flash, g, redirect, request, session, url_for
from sqlalchemy import func, select

from ..common.errors import AppError
from ..common.rbac import P, has_perm
from ..common.timeutil import to_local_iso
from ..extensions import db
from ..models import AttStatus, AuthSession, PeriodStatus, Role, User

MENU = [
    ("Tổng quan", "admin.dashboard", None),
    ("Kế hoạch & mốc thời gian", "admin.plan", None),
    ("Công việc của tôi", "admin.tasks", None),
    ("— Điều độ", None, (P.DISPATCH, P.TRIP_APPROVE, P.TRACK_VIEW, P.SHIFT_REVIEW)),
    ("Lệnh điều độ mới", "admin.dispatch_new", (P.DISPATCH,)),
    ("Đơn hàng & container", "admin.orders", (P.DISPATCH,)),
    ("Bảng điều độ / chuyến", "admin.trips", (P.DISPATCH, P.TRIP_APPROVE, P.TRACK_VIEW)),
    ("Ca tài xế (check-in)", "admin.shifts", (P.SHIFT_REVIEW, P.TRACK_VIEW)),
    ("Bản đồ theo dõi", "admin.tracking", (P.TRACK_VIEW,)),
    ("Ca trực điều độ", "admin.duty", (P.DUTY,)),
    ("Nghỉ phép", "admin.leaves", (P.LEAVE_APPROVE,)),
    ("— Tiền", None, (P.ADV_APPROVE, P.CASH, P.EXPENSE_VIEW, P.SETTLEMENT, P.PAYITEM_CREATE, P.PAYITEM_APPROVE)),
    ("Tạm ứng", "admin.advances", (P.ADV_APPROVE, P.CASH, P.SETTLEMENT)),
    ("Chi phí chuyến", "admin.expenses", (P.EXPENSE_VIEW, P.EXPENSE_REVIEW, P.EXPENSE_MGR)),
    ("Đề nghị giải trừ", "admin.settlement_requests", (P.SETTLEMENT, P.EXPENSE_VIEW, P.EXPENSE_MGR)),
    ("Công nợ & giải trừ", "admin.ledger", (P.SETTLEMENT, P.CASH)),
    ("Thưởng / phạt", "admin.pay_items", (P.PAYITEM_CREATE, P.PAYITEM_APPROVE)),
    ("— Nhân sự", None, (P.HR_VIEW, P.HR_PAYROLL)),
    ("Tổng quan nhân sự", "admin.hr_home", (P.HR_VIEW,)),
    ("Hồ sơ nhân viên", "admin.hr_employees", (P.HR_VIEW,)),
    ("Bảng công nhân viên", "admin.hr_timesheet", (P.HR_VIEW,)),
    ("Thưởng / phạt nhân viên", "admin.hr_pay_items", (P.HR_VIEW, P.HR_PAYROLL, P.PAYITEM_APPROVE)),
    ("Lương nhân viên", "admin.hr_payroll", (P.HR_PAYROLL, P.HR_VIEW)),
    ("Bảo hiểm & thuế TNCN", "admin.hr_insurance", (P.HR_PAYROLL, P.HR_VIEW)),
    ("— Lương & báo cáo", None, (P.ATT_VIEW, P.PERIOD_VIEW, P.REPORT_VIEW)),
    ("Chấm công & duyệt", "admin.attendances", (P.ATT_REVIEW, P.ATT_VIEW)),
    ("Kỳ lương", "admin.periods", (P.PERIOD_VIEW,)),
    ("Báo cáo", "admin.reports", (P.REPORT_VIEW,)),
    ("Lãi lỗ chuyến", "admin.profit", (P.PROFIT_VIEW,)),
    ("Báo cáo vận hành", "admin.reports2", (P.REPORT_VIEW,)),
    ("— Khai báo", None, (P.CATALOG_VIEW, P.MASTER_MANAGE, P.USER_MANAGE)),
    ("Danh mục vận hành & giá", "admin.res_index", (P.CATALOG_VIEW,)),
    ("Cấu hình", "admin.settings", (P.SETTINGS, P.PAYRULES)),
    ("Tài xế", "admin.drivers", (P.MASTER_MANAGE, P.ATT_REVIEW)),
    ("Xe & phân bổ", "admin.vehicles", (P.MASTER_MANAGE,)),
    ("Loại công & khu vực", "admin.catalog", (P.CATALOG_MANAGE,)),
    ("Bảng giá", "admin.pricing", (P.CATALOG_VIEW,)),
    ("Nhập Excel", "admin.imports", (P.IMPORT,)),
    ("Tài khoản", "admin.users", (P.USER_MANAGE,)),
    ("Nhật ký", "admin.audit", (P.AUDIT_VIEW,)),
]


def load_web_user():
    g.user = None
    uid, sid = session.get("uid"), session.get("sid")
    if not uid or not sid:
        return
    sess = db.session.scalar(select(AuthSession).where(AuthSession.sid == sid))
    user = db.session.get(User, uid)
    if sess is None or sess.revoked_at is not None or user is None or not user.is_active:
        session.clear()
        return
    g.user = user


def csrf_token() -> str:
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


def check_csrf():
    if request.method == "POST":
        token = request.form.get("_csrf") or request.headers.get("X-CSRF-Token")
        if not token or not secrets.compare_digest(token, session.get("csrf", "")):
            abort(400, "CSRF token không hợp lệ, vui lòng tải lại trang")


def page(*perms):
    """Yêu cầu đăng nhập + quyền; lỗi nghiệp vụ khi POST -> flash rồi quay lại."""

    def deco(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if g.user is None:
                return redirect(url_for("admin.login", next=request.script_root + request.full_path))
            if g.user.role == Role.DRIVER:
                session.clear()
                flash("Tài xế vui lòng dùng ứng dụng di động", "error")
                return redirect(url_for("admin.login"))
            if perms and not any(has_perm(g.user, p) for p in perms):
                abort(403)
            check_csrf()
            try:
                return fn(*args, **kwargs)
            except AppError as exc:
                db.session.rollback()
                msg = exc.message
                if exc.field_errors:
                    msg += ": " + "; ".join(f"{k} - {', '.join(v)}" for k, v in exc.field_errors.items())
                flash(msg, "error")
                if request.method == "POST":
                    return redirect(request.referrer or url_for("admin.dashboard"))
                return redirect(url_for("admin.dashboard"))

        return wrapper

    return deco


def menu_for(user):
    if not user:
        return []
    return [(label, ep) for label, ep, perms in MENU if perms is None or any(has_perm(user, p) for p in perms)]


# ---------- form helpers ----------

def f_str(name, required=False, default=None):
    v = (request.form.get(name) or "").strip()
    if required and not v:
        raise AppError(f"Thiếu trường bắt buộc: {name}", status=422)
    return v or default


def f_int(name, required=False):
    v = f_str(name, required)
    if v is None:
        return None
    try:
        return int(v)
    except ValueError as exc:
        raise AppError(f"{name} phải là số nguyên", status=422) from exc


def f_date(name, required=False):
    v = f_str(name, required)
    if v is None:
        return None
    try:
        return date.fromisoformat(v)
    except ValueError as exc:
        raise AppError(f"{name} phải là ngày hợp lệ", status=422) from exc


def f_decimal(name, required=False):
    v = f_str(name, required)
    if v is None:
        return None
    try:
        return Decimal(v.replace(" ", "").replace(",", ""))
    except InvalidOperation as exc:
        raise AppError(f"{name} phải là số", status=422) from exc


def a_int(name):
    v = request.args.get(name)
    try:
        return int(v) if v not in (None, "") else None
    except ValueError:
        return None


def paged(stmt, per_page=30):
    page_no = max(a_int("page") or 1, 1)
    total = db.session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    items = db.session.scalars(stmt.limit(per_page).offset((page_no - 1) * per_page)).all()
    pages = max((total + per_page - 1) // per_page, 1)
    return {"items": items, "page": page_no, "pages": pages, "total": total}


# ---------- jinja filters ----------

def vnd(v):
    if v is None or v == "":
        return "—"
    v = Decimal(v)
    s = f"{v:,.0f}" if v == v.to_integral() else f"{v:,.2f}"
    return s.replace(",", "·").replace(".", ",").replace("·", ".")


def dmy(v):
    if not v:
        return "—"
    if isinstance(v, str):
        v = date.fromisoformat(v[:10])
    return v.strftime("%d/%m/%Y")


def dt_local(v):
    s = to_local_iso(v)
    return f"{s[8:10]}/{s[5:7]}/{s[:4]} {s[11:16]}" if s else "—"


def _unread(user):
    if not user:
        return 0
    from ..models import Notification

    return db.session.scalar(select(func.count()).where(Notification.user_id == user.id,
                                                        Notification.read_at.is_(None))) or 0


def register_template_helpers(app_or_bp):
    @app_or_bp.app_context_processor
    def _ctx():
        return {
            "csrf_token": csrf_token, "menu": menu_for(getattr(g, "user", None)), "P": P,
            "has_perm": lambda p: has_perm(getattr(g, "user", None), p),
            "AttStatus": AttStatus, "PeriodStatus": PeriodStatus, "Role": Role,
            "unread": _unread(getattr(g, "user", None)),
            "TENANT_CODE": current_app.config.get("TENANT_CODE"),
            "TENANT_NAME": current_app.config.get("TENANT_NAME"),
            "TENANT_VIA_DOMAIN": current_app.config.get("TENANT_VIA_DOMAIN"),
        }

    app_or_bp.add_app_template_filter(vnd, "vnd")
    app_or_bp.add_app_template_filter(dmy, "dmy")
    app_or_bp.add_app_template_filter(dt_local, "dt")
    app_or_bp.add_app_template_filter(tenant_link, "tl")


def tenant_link(link):
    """Link tuyệt đối trong hệ thống ("/admin/...") -> thêm tiền tố tenant (/t/<MST>) khi chạy nhiều công ty."""
    if not link or not link.startswith("/") or link.startswith("//"):
        return link
    root = request.script_root or ""
    return link if root and link.startswith(root + "/") else root + link
