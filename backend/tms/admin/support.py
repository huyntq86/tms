"""Phiên đăng nhập web, CSRF, menu theo quyền, xử lý lỗi nghiệp vụ thành thông báo."""

import re
import secrets
from datetime import date
from decimal import Decimal, InvalidOperation
from functools import wraps

from flask import abort, current_app, flash, g, has_request_context, redirect, request, session, url_for
from sqlalchemy import func, select

from ..common.errors import AppError
from ..common.rbac import P, has_perm
from ..common.timeutil import to_local_iso
from ..extensions import db
from ..models import AttStatus, AuthSession, PeriodStatus, Role, User

# Menu theo nhóm nghiệp vụ: (tên nhóm, biểu tượng, [(tên chức năng, endpoint, quyền | None)]).
# Nhóm tự ẩn khi người dùng không có chức năng nào trong nhóm. App di động dùng chung menu này (/api/v1/me/menu).
MENU_GROUPS = [
    ("Chung", "home", [
        ("Trang chủ", "admin.dashboard", None),
        ("Thông báo", "admin.notifications", None),
        ("Công việc của tôi", "admin.tasks", None),
        ("Kế hoạch & mốc thời gian", "admin.plan", None),
    ]),
    ("Điều độ", "route", [
        ("Lệnh điều độ mới", "admin.dispatch_new", (P.DISPATCH,)),
        ("Bảng điều độ / chuyến", "admin.trips", (P.DISPATCH, P.TRIP_APPROVE, P.TRACK_VIEW)),
        ("Đơn hàng & container", "admin.orders", (P.DISPATCH,)),
        ("Bản đồ theo dõi", "admin.tracking", (P.TRACK_VIEW,)),
        ("Ca trực điều độ", "admin.duty", (P.DUTY,)),
    ]),
    ("Tài xế & đội xe", "truck", [
        ("Hồ sơ tài xế", "admin.drivers", (P.MASTER_MANAGE, P.ATT_REVIEW)),
        ("Xe & phân bổ", "admin.vehicles", (P.MASTER_MANAGE,)),
        ("Ca tài xế (vào ca)", "admin.shifts", (P.SHIFT_REVIEW, P.TRACK_VIEW)),
        ("Chấm công ngày & duyệt", "admin.attendances", (P.ATT_REVIEW, P.ATT_VIEW)),
        ("Tổng quan chấm công", "admin.att_overview", (P.ATT_VIEW, P.ATT_REVIEW, P.PERIOD_VIEW)),
        ("Nghỉ phép", "admin.leaves", (P.LEAVE_APPROVE,)),
    ]),
    ("Kế toán", "wallet", [
        ("Giải trừ theo chuyến", "admin.settle_trips", (P.SETTLEMENT, P.EXPENSE_VIEW, P.EXPENSE_MGR, P.EXPENSE_REVIEW)),
        ("Chi phí chuyến", "admin.expenses", (P.EXPENSE_VIEW, P.EXPENSE_REVIEW, P.EXPENSE_MGR)),
        ("Đề nghị giải trừ", "admin.settlement_requests", (P.SETTLEMENT, P.EXPENSE_VIEW, P.EXPENSE_MGR)),
        ("Tạm ứng", "admin.advances", (P.ADV_APPROVE, P.CASH, P.SETTLEMENT)),
        ("Công nợ tài xế", "admin.ledger", (P.SETTLEMENT, P.CASH)),
        ("Thưởng / phạt tài xế", "admin.pay_items", (P.PAYITEM_CREATE, P.PAYITEM_APPROVE)),
        ("Kỳ lương tài xế", "admin.periods", (P.PERIOD_VIEW,)),
    ]),
    ("Kinh doanh", "handshake", [
        ("Yêu cầu báo giá", "admin.quotes", (P.QUOTE_MANAGE, P.QUOTE_APPROVE)),
        ("Cổng báo giá cho khách", "portal.quote_form", (P.QUOTE_MANAGE,)),
    ]),
    ("Báo cáo", "chart", [
        ("Tổng hợp chi phí", "admin.cost_dashboard", (P.PROFIT_VIEW, P.REPORT_VIEW)),
        ("Lãi lỗ chuyến", "admin.profit", (P.PROFIT_VIEW,)),
        ("Báo cáo vận hành", "admin.reports2", (P.REPORT_VIEW,)),
        ("Báo cáo lương & chấm công", "admin.reports", (P.REPORT_VIEW,)),
    ]),
    ("Nhân sự", "users", [
        ("Tổng quan nhân sự", "admin.hr_home", (P.HR_VIEW,)),
        ("Hồ sơ nhân viên", "admin.hr_employees", (P.HR_VIEW,)),
        ("Bảng công nhân viên", "admin.hr_timesheet", (P.HR_VIEW,)),
        ("Thưởng / phạt nhân viên", "admin.hr_pay_items", (P.HR_VIEW, P.HR_PAYROLL, P.PAYITEM_APPROVE)),
        ("Lương nhân viên", "admin.hr_payroll", (P.HR_PAYROLL, P.HR_VIEW)),
        ("Bảo hiểm & thuế TNCN", "admin.hr_insurance", (P.HR_PAYROLL, P.HR_VIEW)),
    ]),
    ("Danh mục & bảng giá", "list", [
        ("Danh mục & giá chuyến", "admin.res_index", (P.CATALOG_VIEW,)),
        ("Đơn giá theo loại container", "admin.pricing", (P.CATALOG_VIEW,)),
        ("Loại container & khu vực", "admin.catalog", (P.CATALOG_MANAGE,)),
        ("Nhập Excel", "admin.imports", (P.IMPORT,)),
    ]),
    ("Hệ thống", "settings", [
        ("Giao diện & thông báo", "admin.branding", (P.SETTINGS,)),
        ("Cấu hình", "admin.settings", (P.SETTINGS, P.PAYRULES)),
        ("Tài khoản", "admin.users", (P.USER_MANAGE,)),
        ("Phân quyền vai trò", "admin.permissions", (P.USER_MANAGE,)),
        ("Nhật ký", "admin.audit", (P.AUDIT_VIEW,)),
    ]),
]

# Biểu tượng từng chức năng (menu dọc + trang chủ)
ITEM_ICON = {
    "admin.dashboard": "home", "admin.notifications": "bell", "admin.tasks": "tasks", "admin.plan": "calendar",
    "admin.dispatch_new": "plus", "admin.trips": "board", "admin.orders": "box", "admin.tracking": "pin",
    "admin.duty": "headset", "admin.drivers": "idcard", "admin.vehicles": "truck", "admin.shifts": "clock",
    "admin.attendances": "check", "admin.att_overview": "pie", "admin.leaves": "sun",
    "admin.settle_trips": "scale", "admin.expenses": "receipt", "admin.settlement_requests": "filecheck",
    "admin.advances": "cash", "admin.ledger": "book", "admin.pay_items": "award", "admin.periods": "payroll",
    "admin.quotes": "tag", "portal.quote_form": "globe",
    "admin.cost_dashboard": "chart", "admin.profit": "trend", "admin.reports2": "activity", "admin.reports": "sheet",
    "admin.hr_home": "users", "admin.hr_employees": "idcard", "admin.hr_timesheet": "calendar",
    "admin.hr_pay_items": "award", "admin.hr_payroll": "coins", "admin.hr_insurance": "shield",
    "admin.res_index": "list", "admin.pricing": "tag", "admin.catalog": "grid", "admin.imports": "upload",
    "admin.branding": "palette", "admin.settings": "sliders", "admin.users": "usercog", "admin.permissions": "lock",
    "admin.audit": "history",
}

# Mô tả nhóm và từng chức năng: hiện trên Trang chủ (bảng chức năng tổng thể)
SECTION_DESC = {
    "Chung": "Thông báo, công việc và kế hoạch",
    "Điều độ": "Tạo lệnh, giao chuyến cho tài xế, theo dõi tiến độ và vị trí",
    "Tài xế & đội xe": "Hồ sơ tài xế, xe, ca làm việc, chấm công, nghỉ phép",
    "Kế toán": "Chi phí chuyến, giải trừ, tạm ứng, công nợ và lương tài xế",
    "Kinh doanh": "Báo giá cho khách: tự tính tuyến đường, đề xuất giá, duyệt rồi gửi khách",
    "Báo cáo": "Chi phí, lãi lỗ, vận hành, lương",
    "Nhân sự": "Nhân viên văn phòng: hồ sơ, bảng công, lương, bảo hiểm, thuế",
    "Danh mục & bảng giá": "Khách hàng, địa điểm, loại chi phí, giá chuyến",
    "Hệ thống": "Tài khoản, phân quyền, cấu hình, nhật ký",
}
ITEM_DESC = {
    "admin.notifications": "Cảnh báo và tin mới của bạn",
    "admin.tasks": "Việc được giao, nhắc việc",
    "admin.plan": "Mốc cắt máng, hạn lưu cont, giấy tờ sắp hết hạn",
    "admin.dispatch_new": "Đơn hàng, container, các điểm, giao tài xế",
    "admin.trips": "Trạng thái mọi chuyến, giao lại, duyệt chuyến",
    "admin.orders": "Danh sách đơn, nhập Excel",
    "admin.quotes": "Định giá, duyệt giá, tạo lệnh khi khách đồng ý",
    "portal.quote_form": "Trang khách tự gửi yêu cầu báo giá (gửi đường dẫn này cho khách)",
    "admin.tracking": "Vị trí tài xế, đường đi chuyến",
    "admin.duty": "Ca trực của điều độ, giao ca",
    "admin.drivers": "Thông tin, giấy tờ, xe mặc định",
    "admin.vehicles": "Đầu kéo, romooc, hạn đăng kiểm, bảo trì",
    "admin.shifts": "Vào ca / kết thúc ca, duyệt ca bất thường",
    "admin.attendances": "Chấm công theo ngày, duyệt / trả lại",
    "admin.att_overview": "Sản lượng, tiền công đã duyệt theo kỳ",
    "admin.leaves": "Duyệt đơn nghỉ của tài xế",
    "admin.settle_trips": "Đối chiếu kế hoạch – thực hiện – chi phí từng chuyến",
    "admin.expenses": "Mọi khoản tài xế kê, lọc theo trạng thái",
    "admin.settlement_requests": "Phiếu đề nghị của tài xế",
    "admin.advances": "Duyệt, chi tạm ứng",
    "admin.ledger": "Dư nợ tạm ứng, sổ chi tiết từng tài xế",
    "admin.pay_items": "Khoản thưởng, phạt cộng / trừ lương",
    "admin.periods": "Tạo kỳ, tổng hợp, chốt lương tài xế",
    "admin.cost_dashboard": "Chi phí, tiến độ giải trừ, dư nợ tạm ứng",
    "admin.profit": "Doanh thu, chi phí, lãi từng chuyến",
    "admin.reports2": "Báo cáo vận hành, chi phí theo khách",
    "admin.reports": "Bảng lương, chấm công, xuất Excel",
    "admin.hr_home": "Số liệu nhân sự, hợp đồng sắp hết hạn",
    "admin.hr_employees": "Hồ sơ, hợp đồng, người phụ thuộc",
    "admin.hr_timesheet": "Ngày công nhân viên văn phòng",
    "admin.hr_pay_items": "Thưởng, phạt nhân viên",
    "admin.hr_payroll": "Tính và chốt lương nhân viên",
    "admin.hr_insurance": "BHXH, BHYT, BHTN, thuế TNCN",
    "admin.res_index": "Khách hàng, hãng tàu, địa điểm, loại chi phí, giá",
    "admin.pricing": "Đơn giá chấm công theo loại container",
    "admin.catalog": "Loại container, khu vực",
    "admin.imports": "Nhập tài xế, xe, danh mục từ Excel",
    "admin.branding": "Logo, màu, thông báo hệ thống",
    "admin.settings": "Cách giao việc, hạn mức, cách tính lương",
    "admin.users": "Tạo tài khoản, đặt lại mật khẩu",
    "admin.permissions": "Chức năng từng vai trò được dùng",
    "admin.audit": "Ai sửa gì, lúc nào",
}

# Dạng phẳng cũ (nhóm = dòng có endpoint None) cho mã còn dùng
MENU = [row for title, _icon, items in MENU_GROUPS for row in [("— " + title, None, None), *items]]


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


# Trang web tài xế được mở (khi bật "Cho phép tài xế dùng web"); mọi trang khác chuyển về cổng tài xế.
DRIVER_WEB_ENDPOINTS = {"admin.driver_portal", "admin.driver_token", "admin.notifications", "admin.notification_open", "admin.password", "admin.doc_read",
                        "admin.attachment"}


def driver_web_enabled() -> bool:
    from ..services import settings_service

    try:
        return bool(settings_service.get("driver.web_login"))
    except Exception:  # noqa: BLE001 - CSDL chưa có khóa cài đặt
        return True


def page(*perms):
    """Yêu cầu đăng nhập + quyền; lỗi nghiệp vụ khi POST -> flash rồi quay lại."""

    def deco(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if g.user is None:
                return redirect(url_for("admin.login", next=request.script_root + request.full_path))
            if g.user.role == Role.DRIVER:
                if not driver_web_enabled():
                    session.clear()
                    flash("Tài xế vui lòng dùng ứng dụng di động", "error")
                    return redirect(url_for("admin.login"))
                if request.endpoint not in DRIVER_WEB_ENDPOINTS:  # tài xế chỉ vào cổng tài xế
                    if request.endpoint == "admin.trip_detail":  # link chuyến: mở chuyến trong cổng
                        return redirect(url_for("admin.driver_portal") + f"#trip-{request.view_args['trip_id']}")
                    return redirect(url_for("admin.driver_portal"))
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


def menu_sections(user) -> list[dict]:
    """Menu của người dùng: chỉ chức năng có quyền, nhóm rỗng tự ẩn."""
    if not user:
        return []
    from ..modules import disabled, module_for_path

    off = disabled()
    root = request.script_root if has_request_context() else ""

    def on(ep):
        if not off:
            return True
        path = url_for(ep)
        return module_for_path(path[len(root):] if root and path.startswith(root) else path) not in off

    if user.role == Role.DRIVER:
        return [{"title": "Tài xế", "icon": "truck",
                 "items": [("Cổng tài xế", "admin.driver_portal"), ("Thông báo", "admin.notifications")]}]
    hidden = _mode_hidden()
    out = []
    for title, icon, items in MENU_GROUPS:
        rows = [(label, ep) for label, ep, perms in items
                if ep not in hidden and (perms is None or any(has_perm(user, p) for p in perms)) and on(ep)]
        if rows:
            out.append({"title": title, "icon": icon, "items": rows})
    return out


def _mode_hidden() -> set[str]:
    """Chức năng ẩn theo cách làm việc trong Cấu hình: giao theo chuyến thì không có ca tài xế;
    điều độ không làm theo ca trực thì không có Ca trực điều độ."""
    from ..services import dispatch_service, settings_service

    out = set()
    try:
        if dispatch_service.trip_mode():
            out.add("admin.shifts")
        if not settings_service.get("dispatch.duty_enabled"):
            out.add("admin.duty")
    except Exception:  # noqa: BLE001 - CSDL chưa sẵn sàng: hiện đủ menu
        return set()
    return out


def menu_for(user):
    return [row for sec in menu_sections(user) for row in [("— " + sec["title"], None), *sec["items"]]]


def current_menu(sections: list[dict], endpoint: str | None, path: str | None = None) -> tuple:
    """(nhóm, chức năng, endpoint chức năng, đúng trang danh sách?) của trang đang mở: đường dẫn trên thanh trên cùng,
    nút quay lại (trang chi tiết quay về đúng danh sách của nó). Khớp theo endpoint (trips_x thuộc trips) hoặc theo
    đường dẫn (/admin/trips/12 thuộc /admin/trips)."""
    best = (None, None, None, False, 0)
    for sec in sections:
        for label, ep in sec["items"]:
            if not endpoint:
                continue
            score = len(ep) if (endpoint == ep or endpoint.startswith(ep + "_")) else 0
            if not score and path and ep != "admin.dashboard":
                try:
                    base = url_for(ep)
                except Exception:  # noqa: BLE001
                    base = ""
                if base and base != "/" and path.startswith(base.rstrip("/") + "/"):
                    score = len(base)
            if score > best[4]:
                best = (sec["title"], label, ep, endpoint == ep, score)
    return best[:4]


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
        from ..common.wording import field_label

        raise AppError(f"{field_label(name)} phải là số nguyên", status=422) from exc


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
    from ..common.wording import field_label, parse_money_text

    try:
        return Decimal(parse_money_text(v))
    except InvalidOperation as exc:
        raise AppError(f"{field_label(name)} phải là số", status=422) from exc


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
    from ..common.wording import audit_action_label, audit_entity_label, choice_label

    app_or_bp.add_app_template_global(choice_label, "choice_label")
    app_or_bp.add_app_template_global(audit_action_label, "audit_action_label")
    app_or_bp.add_app_template_global(audit_entity_label, "audit_entity_label")

    @app_or_bp.app_template_global("term")
    def _term(code):
        from ..common.wording import term

        return term(code)

    @app_or_bp.app_template_global("human_dict")
    def _human_dict(d):
        from ..common.wording import human_dict

        return human_dict(d)

    @app_or_bp.app_template_global("human_value")
    def _human_value(v):
        from ..common.wording import human_value

        return human_value(v)

    @app_or_bp.app_template_global("item_icon")
    def _item_icon(ep):
        return ITEM_ICON.get(ep, "doc")

    @app_or_bp.app_template_global("notif_icon")
    def _notif_icon(kind):
        """(biểu tượng, màu) của thông báo theo loại."""
        k = kind or ""
        if k == "trip.message":
            return "chat", "info"
        if k.endswith(("overdue", "expiry", "rejected", "cancelled", "returned", "unassigned_soon")):
            return "warning", "err" if k.endswith(("overdue", "rejected", "cancelled")) else "warn"
        for prefix, v in (("trip.", ("route", "brand")), ("order.", ("box", "warn")), ("quote.", ("tag", "brand")),
                          ("advance.", ("cash", "ok")), ("expense.", ("receipt", "brand")), ("settlement.", ("scale", "brand")),
                          ("leave.", ("sun", "ok")), ("task.", ("tasks", "brand")), ("period.", ("calendar", "warn")),
                          ("maint.", ("truck", "warn")), ("doc.", ("doc", "warn")), ("hr.", ("users", "brand")),
                          ("duty.", ("headset", "brand"))):
            if k.startswith(prefix):
                return v
        return "bell", "gray"

    @app_or_bp.app_template_global("recent_notifications")
    def _recent_notifications(limit=8):
        user = getattr(g, "user", None)
        if not user:
            return []
        from ..models import Notification

        return db.session.scalars(select(Notification).where(Notification.user_id == user.id)
                                  .order_by(Notification.id.desc()).limit(limit)).all()

    @app_or_bp.app_template_filter("ago")
    def _ago(v):
        """Thời gian tương đối: vừa xong, 5 phút, 3 giờ, hôm qua, 12/12."""
        if not v:
            return ""
        from ..common.timeutil import BUSINESS_TZ, utcnow

        sec = (utcnow() - v).total_seconds()
        if sec < 60:
            return "vừa xong"
        if sec < 3600:
            return f"{int(sec // 60)} phút trước"
        if sec < 86400:
            return f"{int(sec // 3600)} giờ trước"
        if sec < 172800:
            return "hôm qua"
        return v.astimezone(BUSINESS_TZ).strftime("%d/%m")

    @app_or_bp.app_template_global("module_on")
    def _module_on(*keys):
        """Module công ty đang bật (console): ẩn phần giao diện thuộc module đã tắt."""
        from ..modules import enabled_any

        return enabled_any(*keys)

    @app_or_bp.app_template_global("module_off_list")
    def _module_off_list():
        from ..modules import disabled

        return sorted(disabled())

    @app_or_bp.app_template_global("dispatch_mode_note")
    def _dispatch_mode_note():
        """Nhãn nhỏ trên trang điều độ: đang giao theo chuyến hay theo ca, kèm link đổi (nếu có quyền)."""
        from markupsafe import Markup, escape

        from ..services import dispatch_service

        trip = dispatch_service.trip_mode()
        text = "Đang giao theo chuyến (không bắt buộc vào ca)" if trip else "Đang giao theo ca (tài xế phải vào ca)"
        user = getattr(g, "user", None)
        link = ""
        if user is not None and has_perm(user, P.SETTINGS):
            link = f' · <a href="{escape(url_for("admin.settings"))}#dispatch-mode">Đổi cách giao việc</a>'
        return Markup(f'<span class="badge {"b-LOCKED" if trip else "b-PENDING"}">{escape(text)}</span>'
                      f'<span class="muted" style="font-size:12px">{link}</span>')

    @app_or_bp.app_template_global("fleet_quota")
    def _fleet_quota():
        from ..services import quota

        return quota.usage()

    @app_or_bp.app_context_processor
    def _ctx():
        from ..services import branding_service

        user = getattr(g, "user", None)
        sections = menu_sections(user)
        try:
            brand = branding_service.branding()
        except Exception:  # CSDL chưa sẵn sàng (trang lỗi): dùng mặc định
            brand = {"name": "TMS", "slogan": "", "initials": "T", "logo_ver": 0, "sidebar": "dark",
                     "css": branding_service.palette("#0f5c4c", "#d97a17", "dark")}
        return {
            "csrf_token": csrf_token, "menu_sections": sections, "P": P,
            "current_menu": current_menu(sections, request.endpoint, request.script_root + request.path),
            "BRAND": brand, "NOTICE": branding_service.notice("web") if user else None,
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
    app_or_bp.add_app_template_filter(lambda v: (to_local_iso(v) or "")[:16], "dtinput")
    app_or_bp.add_app_template_filter(tenant_link, "tl")


def tenant_link(link):
    """Link tuyệt đối trong hệ thống ("/admin/...") -> thêm tiền tố tenant (/t/<MST>) khi chạy nhiều công ty."""
    if not link or not link.startswith("/") or link.startswith("//"):
        return link
    # link dạng app ("/trips/6"): tài xế mở chuyến trong cổng tài xế, nhân viên mở trang quản trị
    m = re.fullmatch(r"/trips/(\d+)", link)
    if m:
        user = g.get("user")
        if user is not None and user.role == Role.DRIVER:
            return url_for("admin.driver_portal") + f"#trip-{m.group(1)}"
        return url_for("admin.trip_detail", trip_id=int(m.group(1)))
    if not link.startswith("/admin") and not link.startswith("/t/"):
        link = "/admin" + link
    root = request.script_root or ""
    return link if root and link.startswith(root + "/") else root + link
