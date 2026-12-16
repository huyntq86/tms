"""RBAC + phạm vi dữ liệu (M01-03). Quyền luôn kiểm tra ở server."""

from dataclasses import dataclass
from functools import wraps

import jwt
from flask import g, request
from sqlalchemy import or_, select

from ..extensions import db
from ..models import AuthSession, Driver, ManagerScope, Role, User
from .errors import Forbidden, NotFound, Unauthorized


class P:
    ATT_OWN = "attendance.own"            # tài xế chấm công của mình
    ATT_REVIEW = "attendance.review"      # duyệt / trả lại trong phạm vi
    ATT_REVOKE = "attendance.revoke"      # thu hồi duyệt
    ATT_VIEW = "attendance.view"          # xem công (theo phạm vi)
    CATALOG_VIEW = "catalog.view"
    CATALOG_MANAGE = "catalog.manage"     # loại công, khu vực
    PRICING_MANAGE = "pricing.manage"
    MASTER_MANAGE = "master.manage"       # tài xế, xe, phân bổ
    PERIOD_VIEW = "period.view"
    PERIOD_MANAGE = "period.manage"       # tạo kỳ, tổng hợp
    PERIOD_APPROVE = "period.approve"
    PERIOD_CLOSE = "period.close"
    PAYROLL_VIEW = "payroll.view"         # xem bảng lương (theo phạm vi)
    PAYROLL_OWN = "payroll.own"
    ADJ_CREATE = "adjustment.create"
    ADJ_APPROVE = "adjustment.approve"
    REPORT_VIEW = "report.view"
    REPORT_EXPORT = "report.export"
    IMPORT = "import.catalog"
    USER_MANAGE = "user.manage"
    AUDIT_VIEW = "audit.view"
    # ---- v0.2 ----
    OPS_CATALOG = "ops.catalog"           # khách hàng, đối tác, hãng tàu, địa điểm
    DISPATCH = "dispatch.manage"          # đơn hàng, container, tạo / giao chuyến
    TRIP_APPROVE = "trip.approve"         # duyệt chuyến hoàn thành, đặt tiền tay
    SHIFT_REVIEW = "shift.review"         # duyệt ca ngoài vùng / bất thường
    DUTY = "duty.manage"                  # ca trực điều độ, giao ca
    TRACK_VIEW = "tracking.view"
    FLEET_MANAGE = "fleet.manage"         # romooc, giấy tờ, bảo trì
    PAYRULES = "payrules.manage"          # giá chuyến, phụ phí, hồ sơ lương, phụ cấp, cấu hình lương
    PAYITEM_CREATE = "payitem.create"
    PAYITEM_APPROVE = "payitem.approve"
    LEAVE_APPROVE = "leave.approve"
    ADV_APPROVE = "advance.approve"
    CASH = "cash.manage"                  # chi tạm ứng, thu hoàn ứng
    EXPENSE_REVIEW = "expense.review"
    EXPENSE_VIEW = "expense.view"
    SETTLEMENT = "settlement.manage"
    EXPENSE_MGR = "expense.mgr_approve"  # quản lý duyệt chi phí ngoài hóa đơn
    PROFIT_VIEW = "report.profit"  # doanh thu / chi phí / lãi lỗ từng chuyến
    SETTINGS = "settings.manage"
    # ---- v0.3 ----
    HR_VIEW = "hr.view"                   # xem hồ sơ nhân sự, hợp đồng
    HR_MANAGE = "hr.manage"               # sửa hồ sơ, hợp đồng, người phụ thuộc, bảng công
    HR_PAYROLL = "hr.payroll"             # tính lương nhân viên, bảo hiểm, thuế TNCN
    TASK_MANAGE = "task.manage"           # giao / quản lý công việc của người khác
    QUOTE_MANAGE = "quote.manage"         # xem yêu cầu báo giá, định giá
    QUOTE_APPROVE = "quote.approve"       # duyệt giá trước khi gửi khách


# Quyền "định danh" của tài xế (dùng để nhận biết người thao tác là tài xế): không cấp cho vai trò khác
IDENTITY_PERMS = {P.ATT_OWN, P.PAYROLL_OWN}
ALL_PERMS = {v for k, v in vars(P).items() if k.isupper() and isinstance(v, str)}

# Nhóm và tên tiếng Việt của từng quyền (màn hình Phân quyền)
PERM_GROUPS: list[tuple[str, list[tuple[str, str]]]] = [
    ("Điều độ & vận hành", [
        (P.DISPATCH, "Tạo / giao lệnh điều độ, đơn hàng, container"),
        (P.TRIP_APPROVE, "Duyệt chuyến hoàn thành, đặt tiền chuyến tay, giao khi tài xế chưa vào ca"),
        (P.TRACK_VIEW, "Xem bản đồ, theo dõi tài xế"),
        (P.SHIFT_REVIEW, "Duyệt ca tài xế (vào ca bất thường)"),
        (P.DUTY, "Ca trực điều độ, giao ca"),
        (P.OPS_CATALOG, "Danh mục vận hành: khách hàng, đối tác, hãng tàu, địa điểm"),
        (P.FLEET_MANAGE, "Đội xe: romooc, giấy tờ xe, bảo trì"),
        (P.MASTER_MANAGE, "Hồ sơ tài xế, xe, phân bổ xe"),
    ]),
    ("Chấm công & lương tài xế", [
        (P.ATT_VIEW, "Xem chấm công"),
        (P.ATT_REVIEW, "Duyệt / trả lại chấm công"),
        (P.ATT_REVOKE, "Thu hồi chấm công đã duyệt"),
        (P.LEAVE_APPROVE, "Duyệt nghỉ phép"),
        (P.PERIOD_VIEW, "Xem kỳ lương"),
        (P.PERIOD_MANAGE, "Tạo kỳ, tổng hợp, tính lương"),
        (P.PERIOD_APPROVE, "Duyệt kỳ lương"),
        (P.PERIOD_CLOSE, "Chốt kỳ lương"),
        (P.PAYROLL_VIEW, "Xem bảng lương tài xế"),
        (P.ADJ_CREATE, "Lập điều chỉnh lương"),
        (P.ADJ_APPROVE, "Duyệt điều chỉnh lương"),
        (P.PAYITEM_CREATE, "Lập thưởng / phạt"),
        (P.PAYITEM_APPROVE, "Duyệt thưởng / phạt"),
        (P.PAYRULES, "Giá chuyến, phụ phí, hồ sơ lương, phụ cấp, cấu hình lương"),
    ]),
    ("Tiền, chi phí & giải trừ", [
        (P.ADV_APPROVE, "Duyệt tạm ứng"),
        (P.CASH, "Chi tạm ứng, thu hoàn ứng (thủ quỹ)"),
        (P.EXPENSE_VIEW, "Xem chi phí chuyến"),
        (P.EXPENSE_REVIEW, "Kiểm tra chi phí (hợp lệ / loại)"),
        (P.EXPENSE_MGR, "Quản lý duyệt chi phí ngoài hóa đơn"),
        (P.SETTLEMENT, "Giải trừ chi phí, công nợ tạm ứng"),
    ]),
    ("Báo cáo", [
        (P.REPORT_VIEW, "Xem báo cáo"),
        (P.REPORT_EXPORT, "Xuất báo cáo, file chuyển khoản"),
        (P.PROFIT_VIEW, "Xem doanh thu / lãi lỗ, dashboard chi phí"),
    ]),
    ("Kinh doanh & báo giá", [
        (P.QUOTE_MANAGE, "Xem yêu cầu báo giá của khách, định giá, tạo lệnh từ báo giá"),
        (P.QUOTE_APPROVE, "Duyệt giá trước khi gửi khách"),
    ]),
    ("Nhân sự & công việc", [
        (P.HR_VIEW, "Xem hồ sơ nhân sự, hợp đồng"),
        (P.HR_MANAGE, "Sửa hồ sơ, hợp đồng, bảng công nhân viên"),
        (P.HR_PAYROLL, "Lương nhân viên, bảo hiểm, thuế TNCN"),
        (P.TASK_MANAGE, "Giao / quản lý công việc của người khác"),
    ]),
    ("Danh mục & hệ thống", [
        (P.CATALOG_VIEW, "Xem danh mục, bảng giá"),
        (P.CATALOG_MANAGE, "Sửa loại container, khu vực"),
        (P.PRICING_MANAGE, "Sửa đơn giá theo loại container"),
        (P.IMPORT, "Nhập Excel"),
        (P.SETTINGS, "Cấu hình, giao diện, thông báo hệ thống"),
        (P.USER_MANAGE, "Quản lý tài khoản và phân quyền"),
        (P.AUDIT_VIEW, "Xem nhật ký hệ thống"),
    ]),
]
PERM_LABELS = {k: v for _, rows in PERM_GROUPS for k, v in rows}

ROLE_PERMS: dict[str, set[str]] = {
    Role.DRIVER: {P.ATT_OWN, P.PAYROLL_OWN, P.CATALOG_VIEW},
    Role.HR: {
        P.HR_VIEW, P.HR_MANAGE, P.HR_PAYROLL, P.CATALOG_VIEW, P.PERIOD_VIEW, P.ATT_VIEW, P.REPORT_VIEW,
        P.REPORT_EXPORT, P.LEAVE_APPROVE, P.TASK_MANAGE,
    },
    Role.DISPATCHER: {
        P.CATALOG_VIEW, P.OPS_CATALOG, P.DISPATCH, P.TRACK_VIEW, P.ATT_VIEW, P.REPORT_VIEW, P.EXPENSE_VIEW,
        P.QUOTE_MANAGE,
    },
    Role.SHIFT_LEAD: {
        P.CATALOG_VIEW, P.OPS_CATALOG, P.DISPATCH, P.TRACK_VIEW, P.TRIP_APPROVE, P.SHIFT_REVIEW, P.DUTY,
        P.ATT_VIEW, P.ATT_REVIEW, P.REPORT_VIEW, P.ADV_APPROVE, P.PAYITEM_CREATE, P.LEAVE_APPROVE, P.EXPENSE_VIEW,
        P.PERIOD_VIEW, P.TASK_MANAGE, P.QUOTE_MANAGE,
    },
    Role.MANAGER: {
        P.ATT_REVIEW, P.ATT_VIEW, P.CATALOG_VIEW, P.REPORT_VIEW, P.PERIOD_VIEW, P.TRACK_VIEW, P.TRIP_APPROVE,
        P.SHIFT_REVIEW, P.FLEET_MANAGE, P.ADV_APPROVE, P.PAYITEM_CREATE, P.PAYITEM_APPROVE, P.LEAVE_APPROVE,
        P.EXPENSE_VIEW, P.DUTY, P.OPS_CATALOG, P.TASK_MANAGE, P.EXPENSE_MGR, P.PROFIT_VIEW,
        P.QUOTE_MANAGE, P.QUOTE_APPROVE,
    },
    Role.ACCOUNTANT: {
        P.ATT_VIEW, P.ATT_REVOKE, P.CATALOG_VIEW, P.CATALOG_MANAGE, P.PRICING_MANAGE, P.PERIOD_VIEW,
        P.PERIOD_MANAGE, P.PAYROLL_VIEW, P.ADJ_CREATE, P.REPORT_VIEW, P.REPORT_EXPORT, P.IMPORT,
        P.PAYRULES, P.PAYITEM_CREATE, P.EXPENSE_REVIEW, P.EXPENSE_VIEW, P.SETTLEMENT, P.SETTINGS, P.OPS_CATALOG,
        P.HR_VIEW, P.HR_PAYROLL, P.PROFIT_VIEW, P.QUOTE_MANAGE,
    },
    Role.CASHIER: {P.CATALOG_VIEW, P.CASH, P.EXPENSE_VIEW, P.REPORT_VIEW},
    Role.CLOSER: {
        P.ATT_VIEW, P.CATALOG_VIEW, P.PERIOD_VIEW, P.PERIOD_APPROVE, P.PERIOD_CLOSE, P.PAYROLL_VIEW,
        P.ADJ_APPROVE, P.REPORT_VIEW, P.REPORT_EXPORT, P.ADV_APPROVE, P.PAYITEM_APPROVE, P.EXPENSE_VIEW,
        P.HR_VIEW, P.EXPENSE_MGR, P.PROFIT_VIEW,
    },
}

# Quản trị là quyền cao nhất: mọi quyền trừ quyền định danh tài xế; không chỉnh được (tránh tự khóa mình)
ROLE_PERMS[Role.ADMIN] = ALL_PERMS - IDENTITY_PERMS
FIXED_ROLES = {Role.ADMIN, Role.DRIVER}

# Vai trò được thấy toàn bộ tài xế; Quản lý / điều độ / trưởng ca bị giới hạn theo đội; Tài xế chỉ thấy mình.
ALL_SCOPE_ROLES = {Role.ACCOUNTANT, Role.CLOSER, Role.ADMIN, Role.CASHIER, Role.HR}
TEAM_SCOPE_ROLES = {Role.MANAGER, Role.DISPATCHER, Role.SHIFT_LEAD}


def _overrides() -> dict[str, dict[str, bool]]:
    """Phân quyền tùy chỉnh của công ty (bảng role_permissions), đọc một lần cho mỗi request."""
    from flask import has_app_context

    if has_app_context():
        cached = g.get("_role_overrides")
        if cached is not None:
            return cached
    out: dict[str, dict[str, bool]] = {}
    try:
        from ..models import RolePermission

        # đọc trong giao dịch hiện tại (thấy cả thay đổi vừa lưu); savepoint để lỗi không làm hỏng giao dịch
        with db.session.begin_nested():
            rows = db.session.execute(select(RolePermission.role, RolePermission.perm, RolePermission.allowed)).all()
        for role, perm, allowed in rows:
            out.setdefault(role, {})[perm] = allowed
    except Exception:  # noqa: BLE001 - CSDL chưa có bảng (trước migration 0007): dùng mặc định
        out = {}
    if has_app_context():
        g._role_overrides = out
    return out


def reset_perm_cache() -> None:
    from flask import has_app_context

    if has_app_context():
        g.pop("_role_overrides", None)


def role_perms(role: str) -> set[str]:
    """Quyền hiệu lực của vai trò = mặc định ± tùy chỉnh của công ty (Quản trị, Tài xế cố định)."""
    base = set(ROLE_PERMS.get(role, set()))
    if role in FIXED_ROLES:
        return base
    for perm, allowed in _overrides().get(role, {}).items():
        if perm in IDENTITY_PERMS or perm not in ALL_PERMS:
            continue
        if allowed:
            base.add(perm)
        else:
            base.discard(perm)
    return base


def has_perm(user: User | None, perm: str) -> bool:
    return bool(user) and perm in role_perms(user.role)


def require_perm(user: User, *perms: str) -> None:
    if not any(has_perm(user, p) for p in perms):
        raise Forbidden("Bạn không có quyền thực hiện thao tác này")


@dataclass
class DataScope:
    all: bool = False
    team_ids: tuple[int, ...] = ()
    driver_id: int | None = None

    def apply(self, stmt, driver_id_col, driver_team_col=None):
        """Lọc câu truy vấn theo phạm vi. driver_team_col: cột Driver.team_id nếu đã join."""
        if self.all:
            return stmt
        if self.driver_id is not None:
            return stmt.where(driver_id_col == self.driver_id)
        if self.team_ids:
            # Đội mình phụ trách + tài xế chưa xếp đội (để không "mất" dữ liệu của tài xế mới tạo)
            sub = select(Driver.id).where(or_(Driver.team_id.in_(self.team_ids), Driver.team_id.is_(None)))
            return stmt.where(driver_id_col.in_(sub))
        return stmt.where(driver_id_col == -1)

    def allows_driver(self, driver: Driver) -> bool:
        if self.all:
            return True
        if self.driver_id is not None:
            return driver.id == self.driver_id
        return driver.team_id is None or driver.team_id in self.team_ids


def data_scope(user: User) -> DataScope:
    if user.role in ALL_SCOPE_ROLES:
        return DataScope(all=True)
    if user.role == Role.DRIVER:
        d = db.session.scalar(select(Driver).where(Driver.user_id == user.id))
        return DataScope(driver_id=d.id if d else -1)
    if user.role in TEAM_SCOPE_ROLES:
        ids = db.session.scalars(select(ManagerScope.team_id).where(ManagerScope.user_id == user.id)).all()
        # Chưa được giao đội nào = phụ trách toàn công ty (công ty nhỏ không chia đội)
        return DataScope(team_ids=tuple(ids)) if ids else DataScope(all=True)
    return DataScope()


def ensure_driver_in_scope(user: User, driver: Driver) -> None:
    """Ngoài phạm vi trả 404 để không lộ sự tồn tại của dữ liệu (T14)."""
    if not data_scope(user).allows_driver(driver):
        raise NotFound("Không tìm thấy dữ liệu")


def current_driver(user: User) -> Driver:
    d = db.session.scalar(select(Driver).where(Driver.user_id == user.id))
    if not d:
        raise Forbidden("Tài khoản chưa được liên kết với hồ sơ tài xế")
    return d


def current_user() -> User:
    user = getattr(g, "user", None)
    if user is None:
        raise Unauthorized("Chưa xác thực")
    return user


def _authenticate_bearer() -> User:
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        raise Unauthorized("Thiếu access token")
    try:
        claims = jwt_decode(header[7:])
    except jwt.ExpiredSignatureError as exc:
        raise Unauthorized("Access token đã hết hạn", code="TOKEN_EXPIRED") from exc
    except jwt.PyJWTError as exc:
        raise Unauthorized("Access token không hợp lệ", code="TOKEN_INVALID") from exc
    from flask import current_app

    tenant = current_app.config.get("TENANT_CODE")
    if tenant and claims.get("tid") and claims["tid"] != tenant:
        raise Unauthorized("Phiên đăng nhập thuộc công ty khác", code="TENANT_MISMATCH")
    sess = db.session.scalar(select(AuthSession).where(AuthSession.sid == claims["sid"]))
    if sess is None or sess.revoked_at is not None:
        raise Unauthorized("Phiên đăng nhập đã bị thu hồi", code="SESSION_REVOKED")
    user = db.session.get(User, int(claims["sub"]))
    if user is None or not user.is_active:
        raise Unauthorized("Tài khoản không hoạt động", code="ACCOUNT_LOCKED")
    g.session_sid = sess.sid
    return user


def jwt_decode(token: str) -> dict:
    from .security import decode_access_token

    return decode_access_token(token)


def api_auth(*perms: str):
    """Decorator cho API: xác thực Bearer và (tùy chọn) kiểm tra quyền."""

    def deco(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            g.user = _authenticate_bearer()
            if perms:
                require_perm(g.user, *perms)
            return fn(*args, **kwargs)

        return wrapper

    return deco
