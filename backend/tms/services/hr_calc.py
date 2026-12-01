"""Công thức dùng chung cho lương tài xế và lương nhân viên: bảo hiểm bắt buộc, thuế TNCN, làm thêm giờ.

Mọi tỷ lệ / mức trần / giảm trừ lấy từ Cấu hình (nhóm "Bảo hiểm & thuế"), mặc định theo quy định năm 2026.
"""

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from . import settings_service as cfg

ZERO = Decimal(0)
Q0 = Decimal(1)


def _vn(v) -> str:
    """Định dạng tiền kiểu Việt Nam: 1.234.567."""
    return f"{Decimal(v or 0):,.0f}".replace(",", ".")


def _r(v: Decimal) -> Decimal:
    return Decimal(v).quantize(Q0, rounding=ROUND_HALF_UP)


@dataclass
class Insurance:
    salary: Decimal = ZERO          # lương đóng sau sàn / trần BHXH
    salary_bhtn: Decimal = ZERO     # lương đóng BHTN (trần riêng)
    emp: dict = field(default_factory=dict)   # {"BHXH": x, "BHYT": y, "BHTN": z, "CĐ": t}
    co: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)

    @property
    def emp_total(self) -> Decimal:
        return sum(self.emp.values(), ZERO)

    @property
    def co_total(self) -> Decimal:
        return sum(self.co.values(), ZERO)

    @property
    def emp_insurance_only(self) -> Decimal:
        """Phần bảo hiểm NLĐ được trừ khi tính thuế (không gồm đoàn phí)."""
        return sum((v for k, v in self.emp.items() if k != "CĐ"), ZERO)


def insurance(declared: Decimal, *, unpaid_days: Decimal = ZERO, enabled: bool = True) -> Insurance:
    out = Insurance()
    declared = Decimal(declared or 0)
    if not enabled or declared <= 0:
        return out
    limit = int(cfg.get("ins.unpaid_days_no_insurance"))
    if limit and unpaid_days >= limit:
        out.warnings.append(f"Nghỉ không lương {unpaid_days.normalize()} ngày (≥ {limit}): không đóng bảo hiểm tháng này")
        return out
    mult = int(cfg.get("ins.cap_multiple"))
    region = cfg.get_decimal("ins.region_min_wage")
    cap = cfg.get_decimal("ins.reference_salary") * mult
    cap_bhtn = region * mult
    base = declared
    if region and base < region:
        out.warnings.append(f"Lương đóng BH {_vn(declared)} thấp hơn lương tối thiểu vùng {_vn(region)}: "
                            "tạm tính theo lương vùng")
        base = region
    out.salary = min(base, cap) if cap else base
    out.salary_bhtn = min(base, cap_bhtn) if cap_bhtn else base
    pct = lambda k: cfg.get_decimal(k) / 100  # noqa: E731
    out.emp = {"BHXH": _r(out.salary * pct("ins.emp_bhxh")), "BHYT": _r(out.salary * pct("ins.emp_bhyt")),
               "BHTN": _r(out.salary_bhtn * pct("ins.emp_bhtn"))}
    if cfg.get_decimal("ins.emp_union"):
        out.emp["CĐ"] = _r(out.salary * pct("ins.emp_union"))
    out.co = {"BHXH": _r(out.salary * pct("ins.co_bhxh")), "TNLĐ": _r(out.salary * pct("ins.co_tnld")),
              "BHYT": _r(out.salary * pct("ins.co_bhyt")), "BHTN": _r(out.salary_bhtn * pct("ins.co_bhtn"))}
    if cfg.get_decimal("ins.co_union"):
        out.co["KPCĐ"] = _r(out.salary * pct("ins.co_union"))
    out.emp = {k: v for k, v in out.emp.items() if v}
    out.co = {k: v for k, v in out.co.items() if v}
    return out


def pit_progressive(taxable: Decimal) -> Decimal:
    """Thuế lũy tiến từng phần theo biểu cấu hình: [[mức trên, %], ...]; mức trên 0 = bậc cuối."""
    if taxable <= 0:
        return ZERO
    tax, lower = ZERO, ZERO
    for upper, rate in cfg.get("payroll.pit_brackets"):
        upper, rate = Decimal(upper), Decimal(rate)
        top = taxable if upper == 0 else min(taxable, upper)
        if top > lower:
            tax += (top - lower) * rate / 100
        if upper == 0 or taxable <= upper:
            break
        lower = upper
    return _r(tax)


@dataclass
class Pit:
    method: str = "NONE"   # PROGRESSIVE / FLAT / NON_RESIDENT / NONE
    taxable: Decimal = ZERO
    tax: Decimal = ZERO
    deductions: Decimal = ZERO
    note: str = ""


def pit(*, income: Decimal, exempt: Decimal, insurance_deduct: Decimal, dependants: int, method: str) -> Pit:
    """income: tổng thu nhập; exempt: phần miễn / không chịu thuế (phụ cấp không chịu thuế, phần chênh làm thêm...)."""
    assessable = max(Decimal(income) - Decimal(exempt), ZERO)
    if method == "NON_RESIDENT":
        rate = cfg.get_decimal("pit.non_resident_rate")
        return Pit(method, assessable, _r(assessable * rate / 100), ZERO, f"Không cư trú {rate.normalize()}%")
    if method == "FLAT":
        rate = cfg.get_decimal("pit.flat_rate")
        if assessable < cfg.get_decimal("pit.flat_threshold"):
            return Pit(method, assessable, ZERO, ZERO, "Dưới ngưỡng khấu trừ")
        return Pit(method, assessable, _r(assessable * rate / 100), ZERO, f"Khấu trừ {rate.normalize()}%")
    ded = cfg.get_decimal("payroll.pit_personal_deduction") + \
        cfg.get_decimal("payroll.pit_dependant_deduction") * int(dependants or 0)
    taxable = max(assessable - Decimal(insurance_deduct) - ded, ZERO)
    return Pit("PROGRESSIVE", taxable, pit_progressive(taxable), ded,
               f"Giảm trừ gia cảnh {_vn(ded)} ({int(dependants or 0)} NPT)")


def ot_pay(hourly: Decimal, normal: Decimal, weekend: Decimal, holiday: Decimal) -> tuple[Decimal, Decimal, list]:
    """Trả (tổng tiền làm thêm, phần chênh lệch miễn thuế, chi tiết từng loại)."""
    total, exempt, rows = ZERO, ZERO, []
    for label, hours, key in (("ngày thường", normal, "hr.ot_normal_pct"), ("ngày nghỉ", weekend, "hr.ot_weekend_pct"),
                              ("ngày lễ", holiday, "hr.ot_holiday_pct")):
        hours = Decimal(hours or 0)
        if hours <= 0:
            continue
        pct = cfg.get_decimal(key)
        amount = _r(hourly * hours * pct / 100)
        total += amount
        exempt += _r(hourly * hours * max(pct - 100, ZERO) / 100)
        rows.append((f"Làm thêm {label} {hours.normalize()} giờ x {pct.normalize()}%", hours, amount))
    return total, exempt, rows
