"""v0.2 – tiền: bảng giá chuyến, phụ phí, hồ sơ lương, thưởng/phạt, tạm ứng, chi phí, giải trừ, sổ công nợ."""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Model, TimestampMixin, utcnow
from .catalog import MONEY


class RateBasis:
    FLAT = "FLAT"      # áp mọi tuyến
    ZONE = "ZONE"      # theo vùng của điểm đến
    ROUTE = "ROUTE"    # theo cặp điểm đi - điểm đến
    KM = "KM"          # theo km
    ALL = (FLAT, ZONE, ROUTE, KM)
    LABELS = {FLAT: "Đồng giá", ZONE: "Theo vùng", ROUTE: "Theo tuyến", KM: "Theo km"}


class RateUnit:
    PER_TRIP = "PER_TRIP"
    PER_CONTAINER = "PER_CONTAINER"
    PER_KM = "PER_KM"
    PER_TON = "PER_TON"
    ALL = (PER_TRIP, PER_CONTAINER, PER_KM, PER_TON)
    LABELS = {PER_TRIP: "/ chuyến (chặng)", PER_CONTAINER: "/ container", PER_KM: "/ km", PER_TON: "/ tấn hàng"}


class TripRate(TimestampMixin, Model):
    """Bảng giá chuyến cấu hình được.

    rate_kind PAY = tiền trả tài xế; REVENUE = giá bán cho khách.
    scope TRIP = tính một lần cho cả chuyến (job_type = loại đơn EXPORT/IMPORT/DOMESTIC/ANY);
    scope LEG  = tính cho từng chặng (job_type = loại chặng PICKUP_EMPTY/... hoặc ANY).
    Quy tắc khớp cụ thể nhất được chọn (khách > tuyến > vùng > km > đồng giá; cỡ cont và loại việc cụ thể > ANY).
    """

    __tablename__ = "trip_rates"
    __table_args__ = (
        CheckConstraint("price >= 0", name="price_non_negative"),
        CheckConstraint("valid_to IS NULL OR valid_to > valid_from", name="valid_range"),
        Index("ix_trip_rate_lookup", "rate_kind", "scope", "job_type", "valid_from"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    rate_kind: Mapped[str] = mapped_column(String(8), default="PAY")
    scope: Mapped[str] = mapped_column(String(5), default="TRIP")
    job_type: Mapped[str] = mapped_column(String(14), default="ANY")
    size_group: Mapped[str | None] = mapped_column(String(2))  # 20 / 40 / 45 / NULL = mọi cỡ
    basis: Mapped[str] = mapped_column(String(6), default=RateBasis.FLAT)
    from_location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id"))
    to_location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id"))
    area_id: Mapped[int | None] = mapped_column(ForeignKey("working_areas.id"))
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id"))
    unit: Mapped[str] = mapped_column(String(14), default=RateUnit.PER_TRIP)
    price: Mapped[Decimal] = mapped_column(MONEY)
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)
    # Bậc quãng đường / tải trọng (để trống = không giới hạn): khớp khi từ <= giá trị < đến
    km_from: Mapped[float | None] = mapped_column(Float)
    km_to: Mapped[float | None] = mapped_column(Float)
    weight_from_kg: Mapped[int | None] = mapped_column(Integer)
    weight_to_kg: Mapped[int | None] = mapped_column(Integer)
    note: Mapped[str | None] = mapped_column(String(255))
    active: Mapped[bool] = mapped_column(default=True)

    from_location = relationship("Location", foreign_keys=[from_location_id])
    to_location = relationship("Location", foreign_keys=[to_location_id])
    area = relationship("WorkingArea")
    customer = relationship("Customer")


class SurchargeKind:
    WAIT = "WAIT"      # chờ quá ngưỡng tại một chặng
    NIGHT = "NIGHT"    # có mốc trong khung giờ đêm
    HEAVY = "HEAVY"    # cont nặng hơn ngưỡng
    SUNDAY = "SUNDAY"  # chạy ngày chủ nhật
    ALL = (WAIT, NIGHT, HEAVY, SUNDAY)
    LABELS = {WAIT: "Chờ quá giờ", NIGHT: "Chạy đêm", HEAVY: "Cont nặng", SUNDAY: "Chủ nhật"}


class SurchargeRule(TimestampMixin, Model):
    __tablename__ = "surcharge_rules"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(30), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(8))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    # WAIT: threshold_minutes + block_minutes (tính mỗi block vượt ngưỡng)
    threshold_minutes: Mapped[int | None] = mapped_column(Integer)
    block_minutes: Mapped[int | None] = mapped_column(Integer)
    # NIGHT: "22:00" -> "05:00"
    start_time: Mapped[str | None] = mapped_column(String(5))
    end_time: Mapped[str | None] = mapped_column(String(5))
    # HEAVY
    min_weight_kg: Mapped[int | None] = mapped_column(Integer)
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)
    active: Mapped[bool] = mapped_column(default=True)


class TripPayLine(Model):
    """Snapshot tiền chuyến của từng tài xế: BASE / SURCHARGE / MANUAL / OVERRIDE."""

    __tablename__ = "trip_pay_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    trip_id: Mapped[int] = mapped_column(ForeignKey("trips.id", ondelete="CASCADE"), index=True)
    driver_id: Mapped[int] = mapped_column(ForeignKey("drivers.id"), index=True)
    kind: Mapped[str] = mapped_column(String(10))
    rate_id: Mapped[int | None] = mapped_column(ForeignKey("trip_rates.id"))
    surcharge_rule_id: Mapped[int | None] = mapped_column(ForeignKey("surcharge_rules.id"))
    leg_id: Mapped[int | None] = mapped_column(ForeignKey("trip_legs.id", ondelete="SET NULL"))
    description: Mapped[str] = mapped_column(String(255))
    quantity: Mapped[float] = mapped_column(Float, default=1)
    unit_price: Mapped[Decimal | None] = mapped_column(MONEY)
    amount: Mapped[Decimal] = mapped_column(MONEY)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SalaryProfile(TimestampMixin, Model):
    """Hồ sơ lương có hiệu lực theo ngày."""

    __tablename__ = "salary_profiles"
    id: Mapped[int] = mapped_column(primary_key=True)
    driver_id: Mapped[int] = mapped_column(ForeignKey("drivers.id"), index=True)
    valid_from: Mapped[date] = mapped_column(Date)
    base_salary: Mapped[Decimal] = mapped_column(MONEY, default=0)
    standard_days: Mapped[float] = mapped_column(Float, default=26)
    insurance_salary: Mapped[Decimal] = mapped_column(MONEY, default=0)
    dependants: Mapped[int] = mapped_column(Integer, default=0)
    note: Mapped[str | None] = mapped_column(String(255))


class DriverAllowance(TimestampMixin, Model):
    __tablename__ = "driver_allowances"
    id: Mapped[int] = mapped_column(primary_key=True)
    driver_id: Mapped[int] = mapped_column(ForeignKey("drivers.id"), index=True)
    allowance_type_id: Mapped[int] = mapped_column(ForeignKey("allowance_types.id"))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)

    allowance_type = relationship("AllowanceType")


class PayItem(TimestampMixin, Model):
    """Thưởng / phạt / khoản cộng trừ khác trong kỳ, phải được duyệt."""

    __tablename__ = "pay_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    driver_id: Mapped[int] = mapped_column(ForeignKey("drivers.id"), index=True)
    period_id: Mapped[int] = mapped_column(ForeignKey("payroll_periods.id"), index=True)
    kind: Mapped[str] = mapped_column(String(10))  # BONUS / PENALTY / ADD / DEDUCT
    amount: Mapped[Decimal] = mapped_column(MONEY)  # luôn dương; dấu theo kind
    taxable: Mapped[bool] = mapped_column(default=True)
    reason: Mapped[str] = mapped_column(String(500))
    trip_id: Mapped[int | None] = mapped_column(ForeignKey("trips.id"))
    status: Mapped[str] = mapped_column(String(10), default="PENDING")
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    driver = relationship("Driver")

    @property
    def signed_amount(self) -> Decimal:
        return self.amount if self.kind in ("BONUS", "ADD") else -self.amount


class AdvStatus:
    REQUESTED = "REQUESTED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    PAID = "PAID"
    CANCELLED = "CANCELLED"
    LABELS = {REQUESTED: "Chờ duyệt", APPROVED: "Đã duyệt, chờ chi", REJECTED: "Từ chối", PAID: "Đã chi",
              CANCELLED: "Đã hủy"}


class Advance(TimestampMixin, Model):
    __tablename__ = "advances"
    __table_args__ = (CheckConstraint("amount > 0", name="amount_positive"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)
    driver_id: Mapped[int] = mapped_column(ForeignKey("drivers.id"), index=True)
    purpose: Mapped[str] = mapped_column(String(10))  # TRIP_COST / SALARY
    amount: Mapped[Decimal] = mapped_column(MONEY)
    trip_id: Mapped[int | None] = mapped_column(ForeignKey("trips.id"))
    reason: Mapped[str | None] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(10), default=AdvStatus.REQUESTED, index=True)
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(String(255))
    paid_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pay_method: Mapped[str | None] = mapped_column(String(10))  # CASH / TRANSFER
    pay_ref: Mapped[str | None] = mapped_column(String(60))
    deduct_period_id: Mapped[int | None] = mapped_column(ForeignKey("payroll_periods.id"))  # ứng lương
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))

    driver = relationship("Driver")
    trip = relationship("Trip")


class ExpStatus:
    SUBMITTED = "SUBMITTED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    SETTLED = "SETTLED"
    LABELS = {SUBMITTED: "Chờ kiểm tra", APPROVED: "Hợp lệ", REJECTED: "Không hợp lệ", SETTLED: "Đã giải trừ"}


class Expense(TimestampMixin, Model):
    __tablename__ = "expenses"
    id: Mapped[int] = mapped_column(primary_key=True)
    driver_id: Mapped[int | None] = mapped_column(ForeignKey("drivers.id"), index=True)
    partner_id: Mapped[int | None] = mapped_column(ForeignKey("partners.id"))
    trip_id: Mapped[int | None] = mapped_column(ForeignKey("trips.id"), index=True)
    container_id: Mapped[int | None] = mapped_column(ForeignKey("containers.id"), index=True)
    vehicle_id: Mapped[int | None] = mapped_column(ForeignKey("vehicles.id"))
    category_id: Mapped[int] = mapped_column(ForeignKey("expense_categories.id"))
    spent_on: Mapped[date] = mapped_column(Date)
    amount_before_vat: Mapped[Decimal] = mapped_column(MONEY)
    vat_rate: Mapped[Decimal] = mapped_column(MONEY, default=0)  # %, vd 8 / 10
    vat_amount: Mapped[Decimal] = mapped_column(MONEY, default=0)
    total: Mapped[Decimal] = mapped_column(MONEY)
    invoice_no: Mapped[str | None] = mapped_column(String(40))
    invoice_date: Mapped[date | None] = mapped_column(Date)
    supplier_name: Mapped[str | None] = mapped_column(String(200))
    supplier_tax_code: Mapped[str | None] = mapped_column(String(20))
    payment_source: Mapped[str] = mapped_column(String(12), default="ADVANCE")  # ADVANCE / DRIVER_OWN / COMPANY
    status: Mapped[str] = mapped_column(String(10), default=ExpStatus.SUBMITTED, index=True)
    note: Mapped[str | None] = mapped_column(String(500))
    review_note: Mapped[str | None] = mapped_column(String(255))
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    settlement_id: Mapped[int | None] = mapped_column(ForeignKey("settlements.id"))
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    # Có hóa đơn (đối chiếu hóa đơn) / ngoài hóa đơn (phải được quản lý duyệt trước khi kế toán xét, giải trừ)
    has_invoice: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    mgr_status: Mapped[str | None] = mapped_column(String(10))  # PENDING / APPROVED / REJECTED
    mgr_note: Mapped[str | None] = mapped_column(String(255))
    mgr_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    mgr_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    request_id: Mapped[int | None] = mapped_column(ForeignKey("settlement_requests.id"), index=True)

    category = relationship("ExpenseCategory")
    driver = relationship("Driver")
    trip = relationship("Trip")
    container = relationship("Container")
    request = relationship("SettlementRequest", back_populates="expenses")

    @property
    def doc_label(self) -> str:
        return "Có hóa đơn" if self.has_invoice else "Ngoài hóa đơn"


class MgrStatus:
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    LABELS = {PENDING: "Chờ quản lý duyệt", APPROVED: "Quản lý đã duyệt", REJECTED: "Quản lý không duyệt"}


class ReqStatus:
    SUBMITTED = "SUBMITTED"
    SETTLED = "SETTLED"
    RETURNED = "RETURNED"
    CANCELLED = "CANCELLED"
    LABELS = {SUBMITTED: "Chờ kế toán đối chiếu", SETTLED: "Đã giải trừ", RETURNED: "Trả lại", CANCELLED: "Đã hủy"}


class SettlementRequest(TimestampMixin, Model):
    """Phiếu đề nghị giải trừ chi phí do tài xế lập: số tiền đề nghị, số cont, các khoản chi phí và chứng từ."""

    __tablename__ = "settlement_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)
    driver_id: Mapped[int] = mapped_column(ForeignKey("drivers.id"), index=True)
    trip_id: Mapped[int | None] = mapped_column(ForeignKey("trips.id"), index=True)
    container_nos: Mapped[str | None] = mapped_column(String(300))
    requested_total: Mapped[Decimal] = mapped_column(MONEY)
    status: Mapped[str] = mapped_column(String(10), default=ReqStatus.SUBMITTED, index=True)
    note: Mapped[str | None] = mapped_column(String(500))
    review_note: Mapped[str | None] = mapped_column(String(255))
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    settlement_id: Mapped[int | None] = mapped_column(ForeignKey("settlements.id"))
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))

    driver = relationship("Driver")
    trip = relationship("Trip")
    settlement = relationship("Settlement")
    expenses = relationship("Expense", back_populates="request", order_by="Expense.id")

    @property
    def declared_total(self) -> Decimal:
        """Tổng các khoản chi phí còn hiệu lực trong phiếu (không tính khoản bị loại)."""
        return sum((e.total for e in self.expenses if e.status != ExpStatus.REJECTED), Decimal(0))

    @property
    def approved_total(self) -> Decimal:
        return sum((e.total for e in self.expenses if e.status in (ExpStatus.APPROVED, ExpStatus.SETTLED)),
                   Decimal(0))


class Settlement(TimestampMixin, Model):
    """Phiếu giải trừ: chi phí hợp lệ trừ vào tạm ứng của tài xế."""

    __tablename__ = "settlements"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)
    driver_id: Mapped[int] = mapped_column(ForeignKey("drivers.id"), index=True)
    settle_date: Mapped[date] = mapped_column(Date)
    expense_total: Mapped[Decimal] = mapped_column(MONEY, default=0)
    balance_before: Mapped[Decimal] = mapped_column(MONEY, default=0)
    balance_after: Mapped[Decimal] = mapped_column(MONEY, default=0)  # >0 tài xế còn nợ; <0 công ty nợ
    resolution: Mapped[str] = mapped_column(String(8), default="CARRY")  # CARRY / CASH / PAYROLL
    payroll_period_id: Mapped[int | None] = mapped_column(ForeignKey("payroll_periods.id"))
    status: Mapped[str] = mapped_column(String(10), default="CONFIRMED")
    note: Mapped[str | None] = mapped_column(String(255))
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))

    driver = relationship("Driver")
    expenses = relationship("Expense", order_by="Expense.id")


class LedgerEntry(Model):
    """Sổ công nợ tạm ứng của tài xế. Dương = tài xế nợ công ty."""

    __tablename__ = "ledger_entries"
    __table_args__ = (Index("ix_ledger_driver_date", "driver_id", "entry_date"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    driver_id: Mapped[int] = mapped_column(ForeignKey("drivers.id"))
    entry_date: Mapped[date] = mapped_column(Date)
    kind: Mapped[str] = mapped_column(String(16))  # ADVANCE_PAID / EXPENSE_SETTLED / CASH_REFUND / CASH_PAYOUT / PAYROLL
    amount: Mapped[Decimal] = mapped_column(MONEY)
    ref_type: Mapped[str | None] = mapped_column(String(20))
    ref_id: Mapped[int | None] = mapped_column(Integer)
    description: Mapped[str] = mapped_column(String(255))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PayrollLine(Model):
    """Dòng chi tiết bảng lương v2 (một dòng mỗi khoản)."""

    __tablename__ = "payroll_lines"
    __table_args__ = (UniqueConstraint("payroll_id", "seq"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    payroll_id: Mapped[int] = mapped_column(ForeignKey("payrolls.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    group: Mapped[str] = mapped_column(String(12))  # BASE / TRIP / SURCHARGE / ALLOWANCE / ITEM / INSURANCE / TAX / ADVANCE / LEDGER / ADJUST
    description: Mapped[str] = mapped_column(String(255))
    quantity: Mapped[float | None] = mapped_column(Float)
    amount: Mapped[Decimal] = mapped_column(MONEY)  # có dấu
    ref_type: Mapped[str | None] = mapped_column(String(20))
    ref_id: Mapped[int | None] = mapped_column(Integer)
    data: Mapped[dict | None] = mapped_column(JSON)


__all__ = [
    "AdvStatus", "Advance", "DriverAllowance", "ExpStatus", "Expense", "LedgerEntry", "PayItem", "PayrollLine",
    "RateBasis", "RateUnit", "SalaryProfile", "Settlement", "SurchargeKind", "SurchargeRule", "TripPayLine",
    "TripRate",
]
