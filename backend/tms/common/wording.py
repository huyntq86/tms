"""Từ ngữ hiển thị cho người dùng: thay mã kỹ thuật bằng tiếng Việt dễ hiểu (lựa chọn, tên trường, lỗi, nhật ký)."""

import re
from decimal import Decimal, InvalidOperation

# Giá trị lựa chọn trong Cài đặt
CHOICE_LABELS = {
    "dispatch.mode": {"TRIP": "Theo chuyến (không bắt buộc vào ca)", "SHIFT": "Theo ca (phải vào ca mới được giao việc)"},
    "pay.scope": {"TRIP": "Theo cả chuyến", "LEG": "Cộng từng chặng"},
    "payroll.default_mode": {"QTY": "Tài xế tự khai sản lượng", "TRIP": "Theo chuyến và ca làm việc"},
    "brand.sidebar": {"dark": "Nền tối", "brand": "Màu thương hiệu", "light": "Nền sáng"},
    "notice.level": {"info": "Thông tin", "success": "Tin tốt", "warning": "Lưu ý", "danger": "Khẩn"},
    "notice.audience": {"all": "Tất cả", "web": "Người dùng web", "app": "Người dùng app", "drivers": "Tài xế",
                        "staff": "Nhân viên văn phòng"},
}


def choice_label(key: str, value: str) -> str:
    return CHOICE_LABELS.get(key, {}).get(value, value)


# Tên trường dữ liệu (dùng khi báo lỗi nhập liệu)
FIELD_LABELS = {
    "amount": "Số tiền", "total": "Tổng tiền", "price": "Đơn giá", "requested_total": "Số tiền đề nghị",
    "max_amount": "Mức tối đa", "cost": "Chi phí", "partner_cost": "Chi phí thuê xe ngoài",
    "base_salary": "Lương cơ bản", "insurance_salary": "Lương đóng bảo hiểm", "vat_rate": "Thuế VAT",
    "category_id": "Loại phí", "trip_id": "Chuyến", "container_id": "Container", "driver_id": "Tài xế",
    "vehicle_id": "Xe", "trailer_id": "Romooc", "customer_id": "Khách hàng", "shipping_line_id": "Hãng tàu",
    "loc_a_id": "Điểm thứ nhất", "loc_b_id": "Điểm thứ hai", "loc_c_id": "Điểm thứ ba", "leg_id": "Chặng",
    "spent_on": "Ngày chi", "invoice_no": "Số hóa đơn", "invoice_date": "Ngày hóa đơn",
    "supplier_tax_code": "MST nhà cung cấp", "supplier_name": "Nhà cung cấp", "note": "Ghi chú", "reason": "Lý do",
    "purpose": "Mục đích", "date_from": "Từ ngày", "date_to": "Đến ngày", "leave_type": "Loại nghỉ",
    "ref_no": "Số booking / bill", "containers": "Container", "size_type": "Loại container", "qty": "Số lượng",
    "container_no": "Số container", "seal_no": "Số seal", "weight_kg": "Trọng lượng hàng", "distance_km": "Quãng đường",
    "planned_start": "Giờ bắt đầu dự kiến", "cutoff_cy": "Giờ cắt máng", "odo": "Số km đồng hồ",
    "username": "Tên đăng nhập", "password": "Mật khẩu", "new_password": "Mật khẩu mới", "full_name": "Họ tên",
    "license_plate": "Biển số", "plate": "Biển số", "client_at": "Thời điểm thao tác", "lat": "Vị trí",
    "lng": "Vị trí", "photo_ids": "Ảnh", "expense_ids": "Khoản chi phí", "has_invoice": "Loại chứng từ",
    "payment_source": "Nguồn tiền", "resolution": "Cách xử lý chênh lệch", "kind": "Loại", "action": "Thao tác",
    "points": "Vị trí", "id": "Mã", "version": "Phiên bản dữ liệu", "year": "Năm", "month": "Tháng",
    "team_id": "Đội", "valid_from": "Hiệu lực từ", "valid_to": "Hiệu lực đến", "driver_code": "Mã tài xế",
    "active": "Đang dùng", "area_id": "Khu vực", "mgr_status": "Quản lý duyệt", "forced": "Giao bắt buộc",
    "lines": "Các dòng", "name": "Tên", "status": "Trạng thái", "work_type_id": "Loại công", "phone": "Số điện thoại",
    "code": "Mã", "no": "Số", "method": "Cách", "role": "Vai trò", "expenses": "Khoản chi phí",
    "vehicle_type": "Loại xe", "value": "Giá trị", "size": "Cỡ", "vehicle": "Xe", "in_zone": "Trong khu vực",
    "plate_normalized": "Biển số", "ref": "Tham chiếu", "user_id": "Tài khoản", "order": "Đơn hàng",
    "declared": "Khai báo", "hours": "Số giờ", "category": "Loại", "unit": "Đơn vị", "driver": "Tài xế",
    "pay_method": "Cách chi", "paid_ref": "Số phiếu / UNC", "settlement_id": "Phiếu giải trừ", "email": "Email",
    "description": "Mô tả", "title": "Tiêu đề", "due_at": "Hạn", "priority": "Mức ưu tiên", "address": "Địa chỉ",
    "tax_code": "Mã số thuế", "location_id": "Địa điểm", "leg_type": "Loại chặng", "trip": "Chuyến",
}


def field_label(name: str) -> str:
    base = name.split(".")[-1]
    if base.isdigit() and "." in name:  # containers.0.qty
        base = name.split(".")[-2] if len(name.split(".")) > 2 else base
    return FIELD_LABELS.get(base, FIELD_LABELS.get(name, "Dữ liệu nhập"))


def pydantic_message(err: dict) -> str:
    """Thông báo lỗi nhập liệu bằng tiếng Việt thay cho câu tiếng Anh của Pydantic."""
    t = err.get("type", "")
    ctx = err.get("ctx") or {}
    if t == "missing":
        return "bắt buộc nhập"
    if t in ("int_parsing", "int_type", "int_from_float"):
        return "phải là số nguyên"
    if t in ("decimal_parsing", "float_parsing", "decimal_type", "float_type", "decimal_max_places",
             "decimal_max_digits"):
        return "phải là số hợp lệ"
    if t in ("greater_than", "greater_than_equal"):
        return f"phải {'lớn hơn' if t == 'greater_than' else 'từ'} {_num(ctx.get('gt', ctx.get('ge')))} trở lên"
    if t in ("less_than", "less_than_equal"):
        return f"phải {'nhỏ hơn' if t == 'less_than' else 'không quá'} {_num(ctx.get('lt', ctx.get('le')))}"
    if t == "string_too_short":
        return "chưa nhập" if ctx.get("min_length") == 1 else f"cần ít nhất {ctx.get('min_length')} ký tự"
    if t == "string_too_long":
        return f"tối đa {ctx.get('max_length')} ký tự"
    if t in ("too_short", "too_long"):
        return "số lượng mục không hợp lệ"
    if t.startswith("date") or t.startswith("datetime") or t.startswith("time"):
        return "ngày giờ không hợp lệ"
    if t in ("bool_parsing", "bool_type"):
        return "phải chọn có / không"
    if t in ("enum", "literal_error"):
        return "giá trị không nằm trong danh sách cho phép"
    if t == "extra_forbidden":
        return "không được phép gửi trường này"
    if t == "value_error":  # thông báo tự viết trong validator: giữ phần sau "Value error, "
        return str(err.get("msg", "")).replace("Value error, ", "")
    return "giá trị không hợp lệ"


def _num(v) -> str:
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError):
        return str(v)
    return f"{d:,.0f}".replace(",", ".") if d == d.to_integral() else str(d)


HTTP_MESSAGES = {
    400: "Yêu cầu không hợp lệ, vui lòng tải lại trang và thử lại",
    401: "Phiên đăng nhập đã hết hạn, vui lòng đăng nhập lại",
    403: "Bạn không có quyền dùng chức năng này",
    404: "Không tìm thấy trang hoặc dữ liệu (có thể đã bị xóa hoặc đường dẫn sai)",
    405: "Thao tác này không được hỗ trợ ở đây",
    409: "Dữ liệu vừa bị người khác thay đổi, vui lòng tải lại",
    413: "Tệp quá lớn (tối đa 10 MB)",
    415: "Định dạng tệp không được hỗ trợ",
    429: "Thao tác quá nhanh, vui lòng chờ một chút rồi thử lại",
    500: "Lỗi hệ thống, vui lòng thử lại sau",
    502: "Máy chủ đang khởi động lại, vui lòng thử lại sau ít phút",
    503: "Hệ thống đang bảo trì, vui lòng thử lại sau",
}

HTTP_CODES = {400: "BAD_REQUEST", 401: "UNAUTHORIZED", 403: "FORBIDDEN", 404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED",
              409: "CONFLICT", 413: "FILE_TOO_LARGE", 415: "UNSUPPORTED_FILE", 429: "TOO_MANY_REQUESTS"}


# ------------------------------------------------------------------ nhật ký thao tác (audit)

AUDIT_ENTITIES = {
    "expense": "Chi phí", "expenses": "Chi phí", "advance": "Tạm ứng", "settlement": "Phiếu giải trừ",
    "settlement_request": "Phiếu đề nghị giải trừ", "trip": "Chuyến", "order": "Đơn hàng", "shift": "Ca tài xế",
    "driver_shift": "Ca tài xế", "user": "Tài khoản", "users": "Tài khoản", "driver": "Tài xế", "vehicle": "Xe",
    "trailer": "Romooc", "period": "Kỳ lương", "payroll_period": "Kỳ lương", "attendance": "Chấm công",
    "pricing": "Đơn giá", "pricing_rule": "Đơn giá", "adjustment": "Điều chỉnh lương", "pay_item": "Thưởng / phạt",
    "leave": "Nghỉ phép", "settings": "Cài đặt", "setting": "Cài đặt", "rbac": "Phân quyền",
    "role_permissions": "Phân quyền", "assignment": "Phân bổ xe", "maintenance": "Bảo trì",
    "branding": "Giao diện", "task": "Công việc", "employee": "Nhân viên", "contract": "Hợp đồng",
    "ledger": "Công nợ", "auth": "Đăng nhập", "import": "Nhập Excel", "res": "Danh mục", "container": "Container",
}
AUDIT_VERBS = {
    "create": "tạo mới", "update": "sửa", "delete": "xóa", "approve": "duyệt", "reject": "từ chối",
    "submit": "gửi", "cancel": "hủy", "pay": "chi tiền", "settle": "giải trừ", "return": "trả lại",
    "close": "chốt", "open": "mở", "reopen": "mở lại", "calculate": "tổng hợp", "assign": "giao",
    "accept": "nhận", "revoke": "thu hồi", "lock": "khóa", "unlock": "mở khóa", "reset_password": "đặt lại mật khẩu",
    "status": "đổi trạng thái", "mgr_approve": "quản lý duyệt", "mgr_reject": "quản lý không duyệt",
    "checkin": "vào ca", "check_in": "vào ca", "checkout": "kết thúc ca", "check_out": "kết thúc ca",
    "milestone": "báo mốc", "incident": "báo sự cố", "login": "đăng nhập", "logout": "đăng xuất",
    "change_password": "đổi mật khẩu", "complete": "hoàn thành", "reassign": "đổi tài xế", "review": "xét duyệt",
    "collect": "thu hoàn ứng", "commit": "ghi dữ liệu", "upload": "tải tệp",
}


AUDIT_LABELS = {
    "advance.decide": "Tạm ứng: duyệt / từ chối", "advance.request": "Tạm ứng: xin tạm ứng",
    "advance.pay": "Tạm ứng: chi tiền", "assignment.auto_close": "Phân bổ xe: tự kết thúc",
    "assignment.end": "Phân bổ xe: kết thúc", "assignment.create": "Phân bổ xe: gán xe",
    "attendance.change_vehicle": "Chấm công: đổi xe", "attendance.checkin": "Chấm công: chấm công",
    "attendance.detail_add": "Chấm công: thêm dòng công", "attendance.detail_delete": "Chấm công: xóa dòng công",
    "attendance.detail_update": "Chấm công: sửa dòng công", "attendance.submit": "Chấm công: gửi duyệt",
    "auth.login": "Đăng nhập trên app", "auth.login_web": "Đăng nhập trên web", "auth.logout": "Đăng xuất",
    "auth.change_password": "Đổi mật khẩu", "auth.refresh_reuse": "Phiên đăng nhập bị dùng lại (đã chặn)",
    "auth.throttled": "Đăng nhập sai nhiều lần (tạm khóa)", "duty.handover": "Ca trực điều độ: giao ca",
    "duty.open": "Ca trực điều độ: nhận ca", "expense.create": "Chi phí: kê khoản",
    "expense.mgr": "Chi phí: quản lý duyệt", "expense.review": "Chi phí: kế toán kiểm tra",
    "hr_payitem.create": "Thưởng / phạt nhân viên: thêm", "hr_payitem.decide": "Thưởng / phạt nhân viên: duyệt",
    "hr_payroll.calculate": "Lương nhân viên: tính lương", "leave.decide": "Nghỉ phép: duyệt / từ chối",
    "ledger.cash": "Công nợ: thu / chi tiền mặt", "payitem.create": "Thưởng / phạt tài xế: thêm",
    "payitem.decide": "Thưởng / phạt tài xế: duyệt", "period.export": "Kỳ lương: xuất file",
    "period.mode": "Kỳ lương: đổi cách tính", "period.unapprove": "Kỳ lương: bỏ xác nhận",
    "shift.checkin": "Ca tài xế: vào ca", "shift.checkout": "Ca tài xế: kết thúc ca",
    "shift.confirm_checkin": "Ca tài xế: xác nhận vào ca", "shift.force_close": "Ca tài xế: buộc kết thúc ca",
    "shift.review": "Ca tài xế: duyệt ca", "task.save": "Công việc: lưu", "task.status": "Công việc: đổi trạng thái",
    "timesheet.save": "Bảng công nhân viên: lưu", "trip.container": "Chuyến: nhập số container",
    "trip.outsource": "Chuyến: giao xe ngoài", "trip.override": "Chuyến: điều độ báo mốc thay",
    "trip.assign": "Chuyến: giao tài xế", "trip.approve": "Chuyến: duyệt", "rbac.update": "Phân quyền: lưu",
    "setting.update": "Cấu hình: lưu", "user.lock": "Tài khoản: khóa / mở", "user.reset_password": "Tài khoản: đặt lại mật khẩu",
    "settlement_request.cancel": "Đề nghị giải trừ: hủy", "settlement_request.create": "Đề nghị giải trừ: lập",
    "settlement_request.return": "Đề nghị giải trừ: trả lại", "settlement_request.settle": "Đề nghị giải trừ: giải trừ",
    "settlement.create": "Giải trừ: lập phiếu", "team.create": "Đội: thêm", "order.cancel": "Đơn hàng: hủy",
    "area.create": "Khu vực: thêm", "area.update": "Khu vực: sửa", "work_type.create": "Loại công: thêm",
    "work_type.update": "Loại công: sửa",
}


def audit_action_label(action: str | None) -> str:
    if not action:
        return ""
    if action in AUDIT_LABELS:
        return AUDIT_LABELS[action]
    head = action.split(".", 1)[0]
    ent = AUDIT_ENTITIES.get(head, AUDIT_ENTITIES.get(re.split(r"[._]", action, maxsplit=1)[0], "Dữ liệu"))
    verb_key = action.split(".", 1)[1] if "." in action else ""
    verb = AUDIT_VERBS.get(verb_key, AUDIT_VERBS.get(verb_key.split(".")[-1], verb_key.replace("_", " ")))
    return f"{ent}: {verb}" if verb else ent


def audit_entity_label(entity: str | None) -> str:
    return AUDIT_ENTITIES.get(entity or "", entity or "")


# ------------------------------------------------------------------ tiền nhập có dấu chấm phân cách

_GROUPED = re.compile(r"^-?\d{1,3}(\.\d{3})+$")


def parse_money_text(raw: str) -> str:
    """'1.500.000' / '1 500 000' / '1,500,000' -> '1500000'; số thập phân bình thường ('1.5') giữ nguyên."""
    v = raw.strip().replace(" ", "").replace(" ", "").replace("đ", "").replace("₫", "")
    if _GROUPED.match(v):
        return v.replace(".", "")
    if re.match(r"^-?\d{1,3}(,\d{3})+$", v):
        return v.replace(",", "")
    return v.replace(",", ".") if v.count(",") == 1 and "." not in v else v


# ---------- mã trạng thái / mã nội bộ -> chữ dễ hiểu (hiện trên giao diện, không lộ mã kỹ thuật) ----------
ACTION_TERMS = {"SUBMIT": "Gửi duyệt", "APPROVE": "Duyệt", "RETURN": "Trả lại", "REVOKE": "Thu hồi duyệt",
                "LOCK": "Khóa", "REJECT": "Từ chối", "CANCEL": "Hủy"}
_TERMS: dict[str, str] | None = None


def term(code) -> str:
    """Mã trạng thái / loại (OPEN, APPROVED, REGISTRATION...) -> nhãn tiếng Việt; mã lạ giữ nguyên."""
    global _TERMS
    if code is None or code == "":
        return ""
    if _TERMS is None:
        from .. import models

        merged: dict[str, str] = {}
        for name in dir(models):
            labels = getattr(getattr(models, name), "LABELS", None)
            if isinstance(labels, dict) and name.endswith(("Status", "Type", "Kind", "Source", "Method")):
                for k, v in labels.items():
                    merged.setdefault(str(k), str(v))
        merged.update({k: v for k, v in ACTION_TERMS.items() if k not in merged})
        merged.setdefault("ACTIVE", "Đang hoạt động")
        merged.setdefault("INACTIVE", "Ngừng hoạt động")
        merged.setdefault("MAINTENANCE", "Đang bảo trì")
        _TERMS = merged
    return _TERMS.get(str(code), str(code))


def human_value(v) -> str:
    if v is None or v == "":
        return "—"
    if isinstance(v, bool):
        return "Có" if v else "Không"
    if isinstance(v, (list, tuple)):
        return ", ".join(human_value(x) for x in v) or "—"
    if isinstance(v, dict):
        return "; ".join(f"{FIELD_LABELS.get(k, k)}: {human_value(x)}" for k, x in v.items())
    sv = str(v)
    if sv.isupper() and sv.replace("_", "").isalpha():
        return term(sv)
    return sv


def human_dict(d) -> list[tuple[str, str]]:
    """{'status': 'APPROVED', 'amount': '150000'} -> [('Trạng thái', 'Đã duyệt'), ('Số tiền', '150000')]"""
    if not isinstance(d, dict):
        return [("", human_value(d))] if d not in (None, "") else []
    return [(FIELD_LABELS.get(k, k.replace("_id", "").replace("_", " ").capitalize()), human_value(v))
            for k, v in d.items()]
