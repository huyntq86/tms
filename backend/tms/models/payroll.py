from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Model, TimestampMixin, utcnow
from .catalog import MONEY


class PeriodStatus:
    OPEN = "OPEN"
    REVIEWING = "REVIEWING"
    APPROVED = "APPROVED"
    CLOSED = "CLOSED"
    LABELS = {OPEN: "Đang mở", REVIEWING: "Đang đối soát", APPROVED: "Đã xác nhận", CLOSED: "Đã chốt"}


class PayrollPeriod(TimestampMixin, Model):
    __tablename__ = "payroll_periods"
    __table_args__ = (
        UniqueConstraint("year", "month"),
        CheckConstraint("month BETWEEN 1 AND 12", name="month_range"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    year: Mapped[int] = mapped_column(Integer)
    month: Mapped[int] = mapped_column(Integer)
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)  # exclusive
    status: Mapped[str] = mapped_column(String(10), default=PeriodStatus.OPEN)
    # QTY = tiền công theo sản lượng tự khai (v0.1); TRIP = lương đầy đủ theo chuyến + ca (v0.2)
    mode: Mapped[str] = mapped_column(String(5), default="QTY")
    version: Mapped[int] = mapped_column(Integer, default=1)
    calc_run: Mapped[int] = mapped_column(Integer, default=0)
    needs_recalc: Mapped[bool] = mapped_column(Boolean, default=False)
    last_calculated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    @property
    def code(self) -> str:
        return f"{self.year:04d}-{self.month:02d}"


class Payroll(Model):
    """Bảng lương theo kỳ / tài xế / lần tính. Chỉ một bản is_current cho mỗi kỳ-tài xế."""

    __tablename__ = "payrolls"
    __table_args__ = (
        UniqueConstraint("period_id", "driver_id", "calc_run"),
        Index("ix_payroll_period_driver", "period_id", "driver_id"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    period_id: Mapped[int] = mapped_column(ForeignKey("payroll_periods.id"))
    driver_id: Mapped[int] = mapped_column(ForeignKey("drivers.id"))
    calc_run: Mapped[int] = mapped_column(Integer)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True)
    is_final: Mapped[bool] = mapped_column(Boolean, default=False)
    working_days: Mapped[int] = mapped_column(Integer, default=0)
    total_quantity: Mapped[int] = mapped_column(Integer, default=0)
    work_amount: Mapped[Decimal] = mapped_column(MONEY, default=0)
    adjustment_amount: Mapped[Decimal] = mapped_column(MONEY, default=0)
    total_amount: Mapped[Decimal] = mapped_column(MONEY, default=0)
    # v0.2: lương đầy đủ (total_amount = thực nhận)
    gross_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    deduction_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    employer_insurance: Mapped[Decimal] = mapped_column(MONEY, default=0, server_default="0")
    trip_count: Mapped[int | None] = mapped_column(Integer)
    warnings: Mapped[list | None] = mapped_column(JSON)
    # Snapshot thông tin tài xế
    driver_code: Mapped[str] = mapped_column(String(30))
    driver_name: Mapped[str] = mapped_column(String(120))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    period = relationship("PayrollPeriod")
    details = relationship("PayrollDetail", cascade="all, delete-orphan", order_by="PayrollDetail.work_date")
    lines = relationship("PayrollLine", cascade="all, delete-orphan", order_by="PayrollLine.seq")


class PayrollDetail(Model):
    __tablename__ = "payroll_details"
    __table_args__ = (UniqueConstraint("payroll_id", "source_detail_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    payroll_id: Mapped[int] = mapped_column(ForeignKey("payrolls.id", ondelete="CASCADE"), index=True)
    source_detail_id: Mapped[int] = mapped_column(ForeignKey("attendance_details.id"))
    attendance_id: Mapped[int] = mapped_column(ForeignKey("attendances.id"))
    work_date: Mapped[date] = mapped_column(Date)
    plate: Mapped[str] = mapped_column(String(20))
    work_type_code: Mapped[str] = mapped_column(String(30))
    work_type_name: Mapped[str] = mapped_column(String(120))
    unit: Mapped[str] = mapped_column(String(20))
    area_code: Mapped[str] = mapped_column(String(30))
    area_name: Mapped[str] = mapped_column(String(120))
    quantity: Mapped[int] = mapped_column(Integer)
    unit_price: Mapped[Decimal] = mapped_column(MONEY)
    amount: Mapped[Decimal] = mapped_column(MONEY)


class AdjStatus:
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class PayrollAdjustment(TimestampMixin, Model):
    """Điều chỉnh sau chốt (BR12): khoản có dấu, tham chiếu kỳ gốc, áp vào kỳ đích chưa chốt."""

    __tablename__ = "payroll_adjustments"
    id: Mapped[int] = mapped_column(primary_key=True)
    source_period_id: Mapped[int] = mapped_column(ForeignKey("payroll_periods.id"))
    target_period_id: Mapped[int] = mapped_column(ForeignKey("payroll_periods.id"), index=True)
    driver_id: Mapped[int] = mapped_column(ForeignKey("drivers.id"))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    reason: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(10), default=AdjStatus.PENDING)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(String(500))

    driver = relationship("Driver")
    source_period = relationship("PayrollPeriod", foreign_keys=[source_period_id])
    target_period = relationship("PayrollPeriod", foreign_keys=[target_period_id])
