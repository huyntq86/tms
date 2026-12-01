"""Cấu hình nghiệp vụ – mọi lựa chọn còn chờ khách hàng xác nhận đều là một khóa ở đây.

Kế toán / Admin chỉnh trên Web Admin (menu Cấu hình), không cần sửa code.
"""

from decimal import Decimal

from ..common.audit import audit
from ..common.errors import Unprocessable
from ..extensions import db
from ..models import Setting

# key -> (mặc định, kiểu, nhóm, mô tả, lựa chọn)
SPEC: dict[str, tuple] = {
    # ---- Tính tiền chuyến (Q13, Q14, Q15) ----
    "pay.scope": ("TRIP", "choice", "Tiền chuyến",
                  "Tính tiền chuyến theo cả chuyến (TRIP) hay cộng từng chặng (LEG)", ["TRIP", "LEG"]),
    "pay.require_rate": (True, "bool", "Tiền chuyến",
                         "Bắt buộc có đơn giá mới duyệt chuyến (nếu tắt: thiếu giá tính 0 và cảnh báo)", None),
    "pay.split_by_legs": (True, "bool", "Tiền chuyến",
                          "Chuyến đổi tài xế giữa đường: chia tiền theo số chặng mỗi người làm", None),
    "pay.surcharge_enabled": (True, "bool", "Tiền chuyến", "Tự tính phụ phí (chờ, đêm, cont nặng, CN)", None),
    "revenue.enabled": (False, "bool", "Doanh thu", "Tính giá bán cho khách theo bảng giá REVENUE", None),
    # ---- Điều độ ----
    "dispatch.require_open_shift": (True, "bool", "Điều độ", "Chỉ giao chuyến cho tài xế đang trong ca", False),
    "dispatch.accept_timeout_min": (15, "int", "Điều độ", "Phút chờ tài xế nhận lệnh trước khi báo điều độ", None),
    "dispatch.idle_alert_hours": (6, "int", "Điều độ", "Cảnh báo chuyến không có mốc mới quá X giờ", None),
    "dispatch.cutoff_alert_hours": (24, "int", "Điều độ", "Cảnh báo trước cắt máng X giờ", None),
    "dispatch.max_active_trips": (3, "int", "Điều độ",
                                  "Số lệnh chưa xong tối đa của một tài xế (0 = không giới hạn); vượt thì không giao", None),
    "dispatch.auto_unassign_min": (0, "int", "Điều độ",
                                   "Tự thu hồi lệnh tài xế chưa nhận sau X phút (0 = chỉ cảnh báo)", None),
    "dispatch.require_shift_to_accept": (True, "bool", "Điều độ", "Tài xế phải đang trong ca mới nhận lệnh", None),
    "dispatch.unassigned_alert_hours": (4, "int", "Điều độ",
                                        "Cảnh báo chuyến chưa giao khi còn X giờ tới giờ bắt đầu dự kiến", None),
    "dispatch.late_start_minutes": (60, "int", "Điều độ",
                                    "Cảnh báo chuyến quá giờ bắt đầu dự kiến X phút mà chưa có mốc", None),
    "trip.leg_radius_m": (1000, "int", "Điều độ",
                          "Báo mốc cách địa điểm chặng xa hơn X mét thì đánh dấu 'sai vị trí' để kiểm tra", None),
    "order.deadline_alert_days": (2, "int", "Điều độ",
                                  "Cảnh báo trước hạn lưu bãi / hạn trả rỗng của container chưa xong X ngày", None),
    "trip.photo_required_legs": (["PICKUP_EMPTY", "DROP_FULL", "PICKUP_FULL", "RETURN_EMPTY"], "list", "Điều độ",
                                 "Loại chặng bắt buộc chụp ảnh khi bấm Xong", None),
    "trip.late_sync_minutes": (10, "int", "Điều độ", "Mốc gửi trễ hơn X phút được đánh dấu 'gửi trễ'", None),
    # ---- Ca làm việc (Q16, Q21) ----
    "shift.require_zone": (True, "bool", "Ca làm việc",
                           "Check-in ngoài điểm cho phép thì ca cần trưởng ca duyệt", None),
    "shift.max_hours": (16, "int", "Ca làm việc", "Ca dài hơn X giờ cần duyệt", None),
    "shift.max_accuracy_m": (200, "int", "Ca làm việc",
                             "Sai số GPS lúc check-in lớn hơn X mét thì ca cần trưởng ca xem", None),
    "shift.checkout_require_zone": (False, "bool", "Ca làm việc",
                                    "Check-out ngoài điểm cho phép thì ca cần trưởng ca xem", None),
    "shift.odo_jump_km": (1500, "int", "Ca làm việc",
                          "Km đầu ca chênh với km cuối ca trước của xe quá X km thì cần xem", None),
    "shift.forgot_checkout_hours": (14, "int", "Ca làm việc", "Nhắc quên check-out sau X giờ", None),
    "shift.ping_minutes": (3, "int", "Ca làm việc", "App gửi vị trí mỗi X phút khi đang chạy chuyến", None),
    "shift.location_retention_days": (90, "int", "Ca làm việc", "Số ngày giữ dữ liệu vị trí", None),
    # ---- Lương (Q25, Q26) ----
    "payroll.default_mode": ("QTY", "choice", "Lương",
                             "Cách tính cho kỳ mới tạo: QTY = tự khai sản lượng (v0.1) / TRIP = theo chuyến + ca (v0.2)",
                             ["QTY", "TRIP"]),
    "payroll.cap_base_at_standard": (True, "bool", "Lương", "Lương cơ bản không vượt mức khi công > công chuẩn",
                                     None),
    "payroll.count_paid_leave": (True, "bool", "Lương", "Ngày nghỉ có lương được tính công", None),
    "payroll.rounding": (1, "int", "Lương", "Làm tròn thực nhận đến (1 / 100 / 1000 đồng)", None),
    "payroll.insurance_rate": ("10.5", "decimal", "Lương",
                               "Tỷ lệ % bảo hiểm người lao động trên lương đóng BH (kế toán xác nhận)", None),
    "payroll.insurance_cap": ("0", "decimal", "Lương", "Trần lương đóng BH (0 = không trần)", None),
    "payroll.pit_enabled": (False, "bool", "Lương", "Tính thuế TNCN trong hệ thống", None),
    "payroll.pit_personal_deduction": ("0", "decimal", "Lương", "Giảm trừ bản thân / tháng", None),
    "payroll.pit_dependant_deduction": ("0", "decimal", "Lương", "Giảm trừ mỗi người phụ thuộc / tháng", None),
    "payroll.pit_brackets": ([], "brackets", "Lương",
                             "Biểu thuế lũy tiến: danh sách [mức trên của bậc, thuế suất %]; bậc cuối mức trên = 0",
                             None),
    "payroll.salary_advance_deduct": (True, "bool", "Lương", "Tự trừ ứng lương đã chi trong kỳ", None),
    # ---- Tạm ứng (Q27) ----
    "advance.limit_lead": ("2000000", "decimal", "Tạm ứng", "Trưởng ca duyệt tối đa / lần", None),
    "advance.limit_manager": ("10000000", "decimal", "Tạm ứng", "Quản lý duyệt tối đa / lần (lớn hơn: người duyệt)",
                              None),
    "advance.max_outstanding": ("0", "decimal", "Tạm ứng", "Dư nợ tạm ứng tối đa / tài xế (0 = không giới hạn)", None),
    "advance.settle_days": (7, "int", "Tạm ứng", "Số ngày phải giải trừ sau khi chi", None),
    # ---- Chi phí (Q28) ----
    "expense.require_photo": (True, "bool", "Chi phí", "Chi phí tài xế báo phải có ảnh", None),
}


def _coerce(key: str, value):
    default, kind, *_ = SPEC[key]
    try:
        if kind == "bool":
            if isinstance(value, str):
                return value.lower() in ("1", "true", "on", "yes")
            return bool(value)
        if kind == "int":
            return int(value)
        if kind == "decimal":
            return str(Decimal(str(value)))
        if kind == "choice":
            if value not in SPEC[key][4]:
                raise ValueError
            return value
        if kind == "list":
            if isinstance(value, str):
                return [v.strip() for v in value.split(",") if v.strip()]
            return list(value)
        if kind == "brackets":
            if isinstance(value, str):
                rows = []
                for line in value.strip().splitlines():
                    if line.strip():
                        upper, rate = (x.strip() for x in line.split(","))
                        rows.append([str(Decimal(upper)), str(Decimal(rate))])
                return rows
            return [[str(Decimal(str(a))), str(Decimal(str(b)))] for a, b in value]
    except Exception as exc:
        raise Unprocessable(f"Giá trị không hợp lệ cho {key}", field_errors={key: ["Không hợp lệ"]}) from exc
    return value


def get(key: str):
    row = db.session.get(Setting, key)
    if row is None:
        return SPEC[key][0]
    return row.value


def get_decimal(key: str) -> Decimal:
    return Decimal(str(get(key)))


def set_value(key: str, value, actor_id: int | None = None):
    if key not in SPEC:
        raise Unprocessable(f"Khóa cấu hình không tồn tại: {key}")
    value = _coerce(key, value)
    row = db.session.get(Setting, key)
    before = row.value if row else SPEC[key][0]
    if row is None:
        row = Setting(key=key)
        db.session.add(row)
    row.value = value
    row.updated_by = actor_id
    audit("setting.update", "setting", key, before={"value": before}, after={"value": value}, actor_id=actor_id)
    return value


def all_settings() -> list[dict]:
    out = []
    for key, (default, kind, group, desc, choices) in SPEC.items():
        out.append({"key": key, "value": get(key), "default": default, "kind": kind, "group": group,
                    "description": desc, "choices": choices})
    return out
