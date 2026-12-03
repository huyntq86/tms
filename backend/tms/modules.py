"""Module chức năng bật / tắt riêng cho từng công ty (console → công ty → Module chức năng).

Phần lõi luôn bật: Tổng quan, Thông báo, Danh mục, Cấu hình, Tài khoản, Nhật ký, Giao diện.
Module tắt thì: ẩn khỏi menu web và app, trang web báo "chưa kích hoạt", API trả 403 MODULE_DISABLED.
"""

from __future__ import annotations

from flask import current_app

# khóa -> (tên, mô tả)
MODULES: dict[str, tuple[str, str]] = {
    "dispatch": ("Điều độ & chuyến", "Lệnh điều độ, đơn hàng / container, bảng điều độ, ca trực, lệnh trên app tài xế"),
    "tracking": ("Ca tài xế & GPS", "Check-in / check-out ca có GPS, bản đồ theo dõi vị trí"),
    "attendance": ("Chấm công theo ngày", "Chấm công ngày, loại container & khu vực, đơn giá theo loại container"),
    "finance": ("Tiền & chi phí", "Tạm ứng, chi phí chuyến, đề nghị giải trừ, công nợ, thưởng / phạt tài xế"),
    "payroll": ("Lương tài xế", "Kỳ lương, tính và chốt lương tài xế, phiếu lương, file chuyển khoản"),
    "reports": ("Báo cáo & lãi lỗ", "Lãi lỗ chuyến, báo cáo vận hành, chi phí theo khách"),
    "hr": ("Nhân sự", "Hồ sơ nhân viên, bảng công, lương nhân viên, bảo hiểm, thuế TNCN"),
    "plan": ("Kế hoạch & công việc", "Công việc, nhắc việc, kế hoạch mốc thời gian"),
    "mobile": ("Ứng dụng di động", "Đăng nhập và dùng app TMS (tài xế và nhân viên)"),
}

# Đường dẫn (sau /admin hoặc /api/v1) -> module. Khớp nguyên đoạn: "/reports" không khớp "/reports2".
ADMIN_PATHS: dict[str, tuple[str, ...]] = {
    "dispatch": ("/dispatch", "/orders", "/trips", "/duty"),
    "tracking": ("/shifts", "/tracking", "/tracking.json"),
    "attendance": ("/attendances", "/catalog", "/pricing"),
    "finance": ("/advances", "/expenses", "/settlement-requests", "/ledger", "/pay-items", "/settle"),
    "payroll": ("/periods", "/payroll-periods", "/me/payslips", "/reports", "/hr/driver-payslips"),
    "reports": ("/profit", "/reports2", "/cost-dashboard"),
    "hr": ("/hr",),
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


def normalize(keys) -> list[str]:
    return sorted({k for k in (keys or []) if k in MODULES})
