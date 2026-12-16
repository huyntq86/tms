"""Module chức năng bật / tắt riêng cho từng công ty (console → công ty → Module chức năng).

Phần lõi luôn bật: Tổng quan, Thông báo, Danh mục, Cấu hình, Tài khoản, Nhật ký, Giao diện.
Module tắt thì: ẩn khỏi menu web và app, trang web báo "chưa kích hoạt", API trả 403 MODULE_DISABLED.
"""

from __future__ import annotations

from flask import current_app

# khóa -> (tên, mô tả)
MODULES: dict[str, tuple[str, str]] = {
    "dispatch": ("Điều độ & chuyến", "Lệnh điều độ, đơn hàng / container, bảng điều độ, ca trực, lệnh trên app tài xế"),
    "tracking": ("Theo dõi vị trí & ca tài xế", "Vào ca / kết thúc ca có định vị, bản đồ theo dõi"),
    "attendance": ("Chấm công theo ngày", "Chấm công ngày, loại container & khu vực, đơn giá theo loại container"),
    "finance": ("Chi phí, tạm ứng & giải trừ", "Chi phí chuyến, giải trừ theo chuyến, đề nghị giải trừ, tạm ứng, công nợ, thưởng / phạt"),
    "payroll": ("Lương tài xế", "Kỳ lương, tính và chốt lương tài xế, phiếu lương, file chuyển khoản"),
    "reports": ("Báo cáo & lãi lỗ", "Tổng hợp chi phí, lãi lỗ chuyến, báo cáo vận hành"),
    "quote": ("Kinh doanh – Báo giá khách hàng",
              "Cổng cho khách gửi yêu cầu báo giá, tự tính tuyến đường, đề xuất giá bán, duyệt giá rồi gửi khách, "
              "tạo lệnh khi khách đồng ý"),
    "hr": ("Nhân sự văn phòng", "Hồ sơ nhân viên, bảng công, lương nhân viên, bảo hiểm, thuế TNCN"),
    "plan": ("Kế hoạch & công việc", "Công việc, nhắc việc, kế hoạch mốc thời gian"),
    "mobile": ("Ứng dụng di động", "Đăng nhập và dùng app TMS (tài xế và nhân viên)"),
}

# Nhóm module theo phân hệ (console hiện theo nhóm, khớp menu trang quản trị)
MODULE_SECTIONS: list[tuple[str, tuple[str, ...]]] = [
    ("Điều độ", ("dispatch", "tracking")),
    ("Tài xế & đội xe", ("attendance",)),
    ("Kế toán", ("finance", "payroll")),
    ("Báo cáo", ("reports",)),
    ("Kinh doanh", ("quote",)),
    ("Nhân sự", ("hr",)),
    ("Tiện ích", ("plan", "mobile")),
]

# Đường dẫn (sau /admin hoặc /api/v1) -> module. Khớp nguyên đoạn: "/reports" không khớp "/reports2".
ADMIN_PATHS: dict[str, tuple[str, ...]] = {
    "dispatch": ("/dispatch", "/orders", "/trips", "/duty"),
    "tracking": ("/shifts", "/tracking", "/tracking.json"),
    "attendance": ("/attendances", "/att-overview", "/catalog", "/pricing"),
    "finance": ("/advances", "/expenses", "/settlement-requests", "/ledger", "/pay-items", "/settle"),
    "payroll": ("/periods", "/payroll-periods", "/reports", "/hr/driver-payslips"),
    "reports": ("/profit", "/reports2", "/cost-dashboard"),
    "hr": ("/hr", "/me/payslips"),
    "quote": ("/quotes",),
    "plan": ("/plan", "/tasks"),
}
API_PATHS: dict[str, tuple[str, ...]] = {
    "dispatch": ("/orders", "/trips", "/dispatch", "/availability", "/containers", "/dashboard/dispatch", "/me/trips",
                 "/duty"),
    "tracking": ("/shifts", "/tracking", "/me/shift", "/me/shifts", "/me/locations"),
    "attendance": ("/attendances", "/approvals/queue", "/details", "/work-types", "/areas", "/pricing-rules",
                   "/reports/attendance"),
    "finance": ("/advances", "/expenses", "/expense-categories", "/settlement-requests", "/me/settlement-requests",
                "/settlements", "/ledger", "/me/ledger", "/pay-items", "/reports/ledger"),
    "payroll": ("/payroll-periods", "/payrolls", "/payroll-adjustments", "/me/payslips"),
    "reports": ("/reports/profit", "/reports/trip-margin", "/reports/customer-cost", "/reports/driver-performance"),
    "hr": ("/hr", "/me/payslips-all"),
    "plan": ("/plan", "/tasks"),
}
# App di động dùng API; tắt module "mobile" thì chỉ còn các API công khai này
MOBILE_OPEN = ("/branding", "/tenants")


def _match(path: str, prefixes: tuple[str, ...]) -> bool:
    return any(path == p or path.startswith(p + "/") for p in prefixes)


def module_for_path(path: str) -> str | None:
    """Module của một đường dẫn (đã bỏ /t/<MST>); None = phần lõi."""
    if path.startswith("/api/v1"):
        rest = path[len("/api/v1"):] or "/"
        for key, prefixes in API_PATHS.items():
            if _match(rest, prefixes):
                return key
        if not _match(rest, MOBILE_OPEN):
            return "mobile"
        return None
    if path == "/bao-gia" or path.startswith("/bao-gia/"):
        return "quote"
    if path.startswith("/admin"):
        rest = path[len("/admin"):] or "/"
        for key, prefixes in ADMIN_PATHS.items():
            if _match(rest, prefixes):
                return key
    return None


def blocked_by(path: str) -> str | None:
    """Module đang tắt chặn đường dẫn này (API: cả module của đường dẫn lẫn module app di động)."""
    off = disabled()
    if not off:
        return None
    m = module_for_path(path)
    if m in off:
        return m
    if path.startswith("/api/v1") and "mobile" in off and not _match(path[len("/api/v1"):], MOBILE_OPEN):
        return "mobile"
    return None


def disabled() -> frozenset[str]:
    try:
        return frozenset(current_app.config.get("TENANT_MODULES_OFF") or ())
    except RuntimeError:
        return frozenset()


def enabled(key: str) -> bool:
    return key not in disabled()


def enabled_any(*keys: str) -> bool:
    """Ít nhất một module trong danh sách đang bật (vd cấu hình bảo hiểm dùng cho cả lương tài xế lẫn nhân sự)."""
    off = disabled()
    return any(k not in off for k in keys)


# Quyền thuộc module nào: module tắt thì màn Phân quyền ẩn quyền đó (quyền vẫn giữ nguyên trong dữ liệu)
PERM_MODULE: dict[str, str] = {
    "dispatch.manage": "dispatch", "trip.approve": "dispatch", "duty.manage": "dispatch",
    "tracking.view": "tracking", "shift.review": "tracking",
    "attendance.view": "attendance", "attendance.review": "attendance", "attendance.revoke": "attendance",
    "catalog.manage": "attendance", "pricing.manage": "attendance",
    "period.view": "payroll", "period.manage": "payroll", "period.approve": "payroll", "period.close": "payroll",
    "payroll.view": "payroll", "adjustment.create": "payroll", "adjustment.approve": "payroll",
    "advance.approve": "finance", "cash.manage": "finance", "expense.view": "finance", "expense.review": "finance",
    "expense.mgr_approve": "finance", "settlement.manage": "finance", "payitem.create": "finance",
    "payitem.approve": "finance",
    "report.profit": "reports",
    "hr.view": "hr", "hr.manage": "hr", "hr.payroll": "hr",
    "task.manage": "plan",
    "quote.manage": "quote", "quote.approve": "quote",
}

# Vai trò gắn với một module: module tắt thì không chọn vai trò này khi tạo tài khoản mới
ROLE_MODULE: dict[str, tuple[str, ...]] = {"HR": ("hr",), "CLOSER": ("payroll", "hr"), "CASHIER": ("finance",)}


def setting_modules(key: str, group: str) -> tuple[str, ...]:
    """Module mà một dòng cấu hình phục vụ (bật ít nhất một module thì mới hiện); () = luôn hiện."""
    if key == "driver.web_login":
        return ()
    if key == "payroll.period_end_alert_days":
        return ("payroll",)
    return {
        "Tiền chuyến": ("payroll", "reports"), "Doanh thu": ("reports",), "Điều độ": ("dispatch",),
        "Ca làm việc": ("tracking",), "Lương": ("payroll",), "Bảo hiểm & thuế": ("payroll", "hr"),
        "Nhân sự": ("hr",), "Kế hoạch": ("plan",), "Tạm ứng": ("finance",), "Chi phí": ("finance",),
        "Báo giá": ("quote",),
    }.get(group, ())


def perm_visible(perm: str) -> bool:
    m = PERM_MODULE.get(perm)
    return m is None or m not in disabled()


# Module tùy chọn (bán riêng): mặc định TẮT với mọi công ty, chỉ bật khi console bật cho công ty đó
OPTIONAL_MODULES: tuple[str, ...] = ("quote",)


def effective_off(modules_off: str | None, modules_on: str | None) -> tuple[str, ...]:
    """Module tắt thực tế = module tắt đã lưu + module tùy chọn chưa được bật."""
    off = {x for x in (modules_off or "").split(",") if x}
    on = {x for x in (modules_on or "").split(",") if x}
    off |= {k for k in OPTIONAL_MODULES if k not in on}
    return tuple(sorted(off))


def normalize(keys) -> list[str]:
    return sorted({k for k in (keys or []) if k in MODULES})
