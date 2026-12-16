"""Cấu hình nghiệp vụ – mọi lựa chọn còn chờ khách hàng xác nhận đều là một khóa ở đây.

Kế toán / Admin chỉnh trên Web Admin (menu Cấu hình), không cần sửa code.
"""

import re
from decimal import Decimal

from ..common.audit import audit
from ..common.errors import Unprocessable
from ..extensions import db
from ..models import Setting

# key -> (mặc định, kiểu, nhóm, mô tả, lựa chọn)
SPEC: dict[str, tuple] = {
    # ---- Tính tiền chuyến (Q13, Q14, Q15) ----
    "pay.scope": ("TRIP", "choice", "Tiền chuyến",
                  "Tính tiền chuyến theo cả chuyến hay cộng tiền từng chặng", ["TRIP", "LEG"]),
    "pay.require_rate": (True, "bool", "Tiền chuyến",
                         "Bắt buộc có đơn giá mới duyệt chuyến (nếu tắt: thiếu giá tính 0 và cảnh báo)", None),
    "pay.split_by_legs": (True, "bool", "Tiền chuyến",
                          "Chuyến đổi tài xế giữa đường: chia tiền theo số chặng mỗi người làm", None),
    "pay.surcharge_enabled": (True, "bool", "Tiền chuyến", "Tự tính phụ phí (chờ, đêm, cont nặng, CN)", None),
    "revenue.enabled": (False, "bool", "Doanh thu", "Tính doanh thu (giá bán cho khách) theo bảng giá bán", None),
    "route.auto_distance": (True, "bool", "Tiền chuyến",
                            "Chuyến chưa nhập km: tự ước tính quãng đường từ tọa độ các điểm (đường chim bay × hệ số)",
                            None),
    "route.road_factor": ("1.3", "decimal", "Tiền chuyến", "Hệ số quy đổi đường chim bay ra đường bộ (1.2 – 1.5)", None),
    # ---- Điều độ ----
    "dispatch.mode": ("TRIP", "choice", "Điều độ",
                      "Cách giao việc cho tài xế: theo chuyến (không bắt buộc vào ca) hoặc theo ca "
                      "(tài xế phải vào ca mới được giao, nhận lệnh, báo mốc)", ["TRIP", "SHIFT"]),
    "dispatch.require_open_shift": (True, "bool", "Điều độ", "Chế độ theo ca: chỉ giao chuyến cho tài xế đang trong ca", False),
    "dispatch.accept_timeout_min": (15, "int", "Điều độ", "Phút chờ tài xế nhận lệnh trước khi báo điều độ", None),
    "dispatch.idle_alert_hours": (6, "int", "Điều độ", "Cảnh báo chuyến không có mốc mới quá X giờ", None),
    "dispatch.cutoff_alert_hours": (24, "int", "Điều độ", "Cảnh báo trước cắt máng X giờ", None),
    "dispatch.max_active_trips": (3, "int", "Điều độ",
                                  "Số lệnh chưa xong tối đa của một tài xế (0 = không giới hạn); vượt thì không giao", None),
    "dispatch.auto_unassign_min": (0, "int", "Điều độ",
                                   "Tự thu hồi lệnh tài xế chưa nhận sau X phút (0 = chỉ nhắc điều độ)", None),
    "dispatch.require_shift_to_accept": (True, "bool", "Điều độ", "Chế độ theo ca: tài xế phải đang trong ca mới nhận lệnh", None),
    "dispatch.unassigned_alert_hours": (4, "int", "Điều độ",
                                        "Cảnh báo chuyến chưa giao khi còn X giờ tới giờ bắt đầu dự kiến", None),
    "dispatch.late_start_minutes": (60, "int", "Điều độ",
                                    "Cảnh báo chuyến quá giờ bắt đầu dự kiến X phút mà chưa có mốc", None),
    "trip.leg_radius_m": (1000, "int", "Điều độ",
                          "Báo mốc cách địa điểm của chặng xa hơn X mét thì đánh dấu 'sai vị trí' để kiểm tra", None),
    "order.deadline_alert_days": (2, "int", "Điều độ",
                                  "Cảnh báo trước hạn lưu bãi / hạn trả rỗng của container chưa xong X ngày", None),
    "trip.photo_required_legs": (["PICKUP_EMPTY", "DROP_FULL", "PICKUP_FULL", "RETURN_EMPTY"], "list", "Điều độ",
                                 "Loại chặng bắt buộc chụp ảnh khi bấm Xong", None),
    "trip.late_sync_minutes": (10, "int", "Điều độ", "Mốc gửi lên trễ hơn X phút (do mất sóng) được đánh dấu 'gửi trễ'", None),
    # ---- Ca làm việc (Q16, Q21) ----
    "shift.require_zone": (True, "bool", "Ca làm việc",
                           "Vào ca ngoài điểm cho phép (bãi xe, depot) thì ca cần trưởng ca duyệt", None),
    "shift.max_hours": (16, "int", "Ca làm việc", "Ca dài hơn X giờ cần duyệt", None),
    "shift.max_accuracy_m": (200, "int", "Ca làm việc",
                             "Định vị lúc vào ca sai lệch hơn X mét thì ca cần trưởng ca xem", None),
    "shift.checkout_require_zone": (False, "bool", "Ca làm việc",
                                    "Kết thúc ca ngoài điểm cho phép thì ca cần trưởng ca xem", None),
    "shift.odo_jump_km": (1500, "int", "Ca làm việc",
                          "Km đầu ca chênh với km cuối ca trước của xe quá X km thì cần xem", None),
    "shift.forgot_checkout_hours": (14, "int", "Ca làm việc", "Nhắc tài xế quên kết thúc ca sau X giờ", None),
    "driver.web_login": (True, "bool", "Ca làm việc",
                         "Cho phép tài xế đăng nhập trang web (cổng tài xế: ca, chuyến, chi phí, giải trừ)", None),
    "dispatch.duty_enabled": (False, "bool", "Điều độ",
                              "Điều độ làm việc theo ca trực (mở ca trực, giao ca cho người sau)", None),
    "quote.public_enabled": (True, "bool", "Báo giá",
                             "Cho khách gửi yêu cầu báo giá qua cổng dịch vụ (đường dẫn /bao-gia)", None),
    "quote.price_per_km_20": (0, "money", "Báo giá",
                              "Giá đề xuất mỗi km cho cont 20' (dùng khi chưa có bảng giá bán cho tuyến; 0 = không)", None),
    "quote.price_per_km_40": (0, "money", "Báo giá",
                              "Giá đề xuất mỗi km cho cont 40' / 45' (dùng khi chưa có bảng giá bán cho tuyến; 0 = không)",
                              None),
    "quote.min_price": (0, "money", "Báo giá", "Giá tối thiểu mỗi container khi đề xuất theo km", None),
    "quote.round_to": (10000, "money", "Báo giá", "Làm tròn giá đề xuất đến (đồng)", None),
    "quote.valid_days": (7, "int", "Báo giá", "Số ngày báo giá có hiệu lực kể từ khi duyệt", None),
    "doc.ai_enabled": (False, "bool", "Đọc chứng từ",
                       "Dùng AI đọc ảnh chụp / PDF hóa đơn, booking để tự điền (tính phí theo số chứng từ đọc)", None),
    "shift.ping_minutes": (3, "int", "Ca làm việc", "App gửi vị trí mỗi X phút khi đang chạy chuyến", None),
    "shift.location_retention_days": (90, "int", "Ca làm việc", "Số ngày giữ dữ liệu vị trí", None),
    # ---- Lương (Q25, Q26) ----
    "payroll.default_mode": ("QTY", "choice", "Lương",
                             "Cách tính lương cho kỳ mới tạo",
                             ["QTY", "TRIP"]),
    "payroll.cap_base_at_standard": (True, "bool", "Lương", "Lương cơ bản không vượt mức khi công > công chuẩn",
                                     None),
    "payroll.count_paid_leave": (True, "bool", "Lương", "Ngày nghỉ có lương được tính công", None),
    "payroll.rounding": (1, "int", "Lương", "Làm tròn thực nhận đến (1 / 100 / 1000 đồng)", None),
    "payroll.pit_enabled": (False, "bool", "Lương", "Tính thuế TNCN cho bảng lương tài xế", None),
    "payroll.pit_personal_deduction": ("15500000", "money", "Bảo hiểm & thuế",
                                       "Giảm trừ gia cảnh bản thân / tháng (NQ 110/2025: 15.500.000 từ kỳ thuế 2026)",
                                       None),
    "payroll.pit_dependant_deduction": ("6200000", "money", "Bảo hiểm & thuế",
                                        "Giảm trừ mỗi người phụ thuộc / tháng (6.200.000 từ kỳ thuế 2026)", None),
    "payroll.pit_brackets": ([["10000000", "5"], ["30000000", "10"], ["60000000", "20"], ["100000000", "30"],
                              ["0", "35"]], "brackets", "Bảo hiểm & thuế",
                             "Biểu thuế lũy tiến tháng: mỗi dòng 'mức trên, thuế suất %'; bậc cuối mức trên = 0 "
                             "(mặc định: biểu 5 bậc Luật Thuế TNCN 2025)", None),
    "pit.flat_rate": ("10", "decimal", "Bảo hiểm & thuế",
                      "% khấu trừ thuế cố định cho hợp đồng dịch vụ / thử việc / dưới 3 tháng", None),
    "pit.flat_threshold": ("2000000", "money", "Bảo hiểm & thuế",
                           "Chỉ khấu trừ cố định khi thu nhập lần chi từ mức này", None),
    "pit.non_resident_rate": ("20", "decimal", "Bảo hiểm & thuế", "% thuế cá nhân không cư trú", None),
    "ins.emp_bhxh": ("8", "decimal", "Bảo hiểm & thuế", "Người lao động đóng BHXH (%)", None),
    "ins.emp_bhyt": ("1.5", "decimal", "Bảo hiểm & thuế", "Người lao động đóng BHYT (%)", None),
    "ins.emp_bhtn": ("1", "decimal", "Bảo hiểm & thuế", "Người lao động đóng BHTN (%)", None),
    "ins.emp_union": ("0", "decimal", "Bảo hiểm & thuế", "Đoàn phí công đoàn người lao động (%, 0 = không thu qua lương)",
                      None),
    "ins.co_bhxh": ("17", "decimal", "Bảo hiểm & thuế", "Công ty đóng BHXH % (hưu trí-tử tuất 14 + ốm đau-thai sản 3)",
                    None),
    "ins.co_tnld": ("0.5", "decimal", "Bảo hiểm & thuế", "Công ty đóng BH TNLĐ-BNN %", None),
    "ins.co_bhyt": ("3", "decimal", "Bảo hiểm & thuế", "Công ty đóng BHYT %", None),
    "ins.co_bhtn": ("1", "decimal", "Bảo hiểm & thuế", "Công ty đóng BHTN %", None),
    "ins.co_union": ("2", "decimal", "Bảo hiểm & thuế", "Kinh phí công đoàn công ty đóng % (0 = không tính)", None),
    "ins.reference_salary": ("2530000", "money", "Bảo hiểm & thuế",
                             "Mức tham chiếu / lương cơ sở (trần BHXH, BHYT = 20 lần)", None),
    "ins.region_min_wage": ("5310000", "money", "Bảo hiểm & thuế",
                            "Lương tối thiểu vùng nơi đăng ký đóng (vùng I 5.310.000 – 2026; trần BHTN = 20 lần, "
                            "sàn lương đóng BH)", None),
    "ins.cap_multiple": (20, "int", "Bảo hiểm & thuế", "Trần lương đóng = X lần mức tham chiếu / lương vùng", None),
    "ins.unpaid_days_no_insurance": (14, "int", "Bảo hiểm & thuế",
                                     "Nghỉ không lương từ X ngày trong tháng thì không đóng BH tháng đó", None),
    "payroll.salary_advance_deduct": (True, "bool", "Lương", "Tự trừ ứng lương đã chi trong kỳ", None),
    # ---- Nhân sự (v0.3) ----
    "hr.standard_days": ("26", "decimal", "Nhân sự", "Công chuẩn tháng mặc định (khi hợp đồng không ghi)", None),
    "hr.hours_per_day": ("8", "decimal", "Nhân sự", "Số giờ một ngày công (tính đơn giá giờ làm thêm)", None),
    "hr.ot_normal_pct": ("150", "decimal", "Nhân sự", "% lương làm thêm ngày thường", None),
    "hr.ot_weekend_pct": ("200", "decimal", "Nhân sự", "% lương làm thêm ngày nghỉ hằng tuần", None),
    "hr.ot_holiday_pct": ("300", "decimal", "Nhân sự", "% lương làm thêm ngày lễ, Tết", None),
    "hr.full_month_without_timesheet": (True, "bool", "Nhân sự",
                                        "Chưa nhập bảng công thì tạm tính đủ công chuẩn (có cảnh báo)", None),
    "hr.prorate_allowances": (False, "bool", "Nhân sự", "Phụ cấp tính theo tỷ lệ ngày công", None),
    "hr.contract_alert_days": ([30, 15, 7, 0], "list", "Nhân sự", "Nhắc hết hạn hợp đồng / thử việc trước X ngày",
                               None),
    # ---- Kế hoạch & công việc (v0.3) ----
    "task.default_remind_minutes": (60, "int", "Kế hoạch", "Nhắc việc trước hạn mặc định (phút)", None),
    "plan.horizon_days": (14, "int", "Kế hoạch", "Trang Kế hoạch hiển thị các mốc trong X ngày tới", None),
    "payroll.period_end_alert_days": (3, "int", "Kế hoạch", "Nhắc chốt công / tính lương trước cuối kỳ X ngày", None),
    # ---- Tạm ứng (Q27) ----
    "advance.limit_lead": ("2000000", "money", "Tạm ứng", "Trưởng ca duyệt tối đa / lần", None),
    "advance.limit_manager": ("10000000", "money", "Tạm ứng", "Quản lý duyệt tối đa / lần (lớn hơn: người duyệt)",
                              None),
    "advance.max_outstanding": ("0", "money", "Tạm ứng", "Dư nợ tạm ứng tối đa / tài xế (0 = không giới hạn)", None),
    "advance.settle_days": (7, "int", "Tạm ứng", "Số ngày phải giải trừ sau khi chi", None),
    # ---- Giao diện & thông báo hệ thống (trang riêng: Hệ thống → Giao diện & thông báo) ----
    "brand.name": ("", "str", "Giao diện", "Tên hiển thị trên web / app (trống = tên công ty)", None),
    "brand.slogan": ("", "str", "Giao diện", "Dòng giới thiệu trên trang đăng nhập", None),
    "brand.primary": ("#0f5c4c", "color", "Giao diện", "Màu chủ đạo", None),
    "brand.accent": ("#d97a17", "color", "Giao diện", "Màu nhấn (nút cảnh báo, điểm nhấn)", None),
    "brand.sidebar": ("light", "choice", "Giao diện", "Kiểu thanh menu", ["dark", "brand", "light"]),
    "brand.logo_ver": (0, "int", "Giao diện", "Phiên bản logo (tự tăng khi tải logo mới)", None),
    "notice.enabled": (False, "bool", "Thông báo hệ thống", "Hiện thanh thông báo", None),
    "notice.text": ("", "str", "Thông báo hệ thống", "Nội dung thông báo", None),
    "notice.level": ("info", "choice", "Thông báo hệ thống", "Mức độ", ["info", "success", "warning", "danger"]),
    "notice.audience": ("all", "choice", "Thông báo hệ thống", "Hiện cho",
                        ["all", "web", "app", "drivers", "staff"]),
    "notice.until": ("", "str", "Thông báo hệ thống", "Hiện đến (trống = đến khi tắt)", None),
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
        if kind in ("decimal", "money"):
            from ..common.wording import parse_money_text

            return str(Decimal(parse_money_text(str(value))))
        if kind == "color":
            v = str(value).strip().lower()
            if not re.fullmatch(r"#[0-9a-f]{6}", v):
                raise ValueError
            return v
        if kind == "str":
            return str(value or "").strip()[:500]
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
        raise Unprocessable(f"Giá trị không hợp lệ: {SPEC[key][3]}", field_errors={key: ["Không hợp lệ"]}) from exc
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


UI_GROUPS = ("Giao diện", "Thông báo hệ thống")  # chỉnh ở trang riêng, ẩn khỏi trang Cấu hình chung


def all_settings() -> list[dict]:
    out = []
    for key, (default, kind, group, desc, choices) in SPEC.items():
        out.append({"key": key, "value": get(key), "default": default, "kind": kind, "group": group,
                    "description": desc, "choices": choices})
    return out
