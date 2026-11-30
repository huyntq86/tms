from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Model, TimestampMixin, utcnow
from .catalog import MONEY


class AttStatus:
    DRAFT = "DRAFT"
    SUBMITTED = "SUBMITTED"
    RETURNED = "RETURNED"
    APPROVED = "APPROVED"
    LOCKED = "LOCKED"
    EDITABLE = (DRAFT, RETURNED)
    PENDING = (DRAFT, SUBMITTED, RETURNED)
    LABELS = {
        DRAFT: "Nháp",
        SUBMITTED: "Chờ duyệt",
        RETURNED: "Trả lại",
        APPROVED: "Đã duyệt",
        LOCKED: "Đã khóa",
    }


class Attendance(TimestampMixin, Model):
    """Phiên chấm công: MVP 1 phiên / tài xế / ngày nghiệp vụ (BR02)."""

    __tablename__ = "attendances"
    __table_args__ = (
        UniqueConstraint("driver_id", "work_date"),
        Index("ix_att_period_status_driver", "period_id", "status", "driver_id"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    driver_id: Mapped[int] = mapped_column(ForeignKey("drivers.id"))
    period_id: Mapped[int] = mapped_column(ForeignKey("payroll_periods.id"))
    work_date: Mapped[date] = mapped_column(Date)
    checkin_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    status: Mapped[str] = mapped_column(String(12), default=AttStatus.DRAFT)
    version: Mapped[int] = mapped_column(Integer, default=1)

    default_vehicle_id: Mapped[int | None] = mapped_column(ForeignKey("vehicles.id"))
    actual_vehicle_id: Mapped[int] = mapped_column(ForeignKey("vehicles.id"))
    default_plate: Mapped[str | None] = mapped_column(String(20))
    actual_plate: Mapped[str] = mapped_column(String(20))
    vehicle_change_reason: Mapped[str | None] = mapped_column(String(255))

    note: Mapped[str | None] = mapped_column(Text)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    last_return_reason: Mapped[str | None] = mapped_column(String(500))

    driver = relationship("Driver")
    period = relationship("PayrollPeriod")
    details = relationship(
        "AttendanceDetail", back_populates="attendance", cascade="all, delete-orphan", order_by="AttendanceDetail.id"
    )
    approvals = relationship("AttendanceApproval", order_by="AttendanceApproval.id")

    @property
    def total_amount(self) -> Decimal:
        return sum((d.amount or Decimal(0) for d in self.details), Decimal(0))

    @property
    def total_quantity(self) -> int:
        return sum(d.quantity for d in self.details)

    @property
    def vehicle_changed(self) -> bool:
        return self.default_vehicle_id is not None and self.default_vehicle_id != self.actual_vehicle_id


class AttendanceDetail(TimestampMixin, Model):
    __tablename__ = "attendance_details"
    __table_args__ = (CheckConstraint("quantity > 0", name="qty_positive"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    attendance_id: Mapped[int] = mapped_column(ForeignKey("attendances.id", ondelete="CASCADE"), index=True)
    work_type_id: Mapped[int] = mapped_column(ForeignKey("work_types.id"))
    area_id: Mapped[int] = mapped_column(ForeignKey("working_areas.id"))
    quantity: Mapped[int] = mapped_column(Integer)
    # Snapshot tại thời điểm ghi nhận (BR08)
    pricing_rule_id: Mapped[int | None] = mapped_column(ForeignKey("pricing_rules.id"), index=True)
    unit_price: Mapped[Decimal | None] = mapped_column(MONEY)
    amount: Mapped[Decimal | None] = mapped_column(MONEY)
    work_type_code: Mapped[str] = mapped_column(String(30))
    work_type_name: Mapped[str] = mapped_column(String(120))
    unit: Mapped[str] = mapped_column(String(20))
    area_code: Mapped[str] = mapped_column(String(30))
    area_name: Mapped[str] = mapped_column(String(120))
    note: Mapped[str | None] = mapped_column(String(255))

    attendance = relationship("Attendance", back_populates="details")

    @property
    def price_missing(self) -> bool:
        return self.pricing_rule_id is None


class VehicleChangeLog(Model):
    __tablename__ = "vehicle_change_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    attendance_id: Mapped[int] = mapped_column(ForeignKey("attendances.id", ondelete="CASCADE"), index=True)
    default_plate: Mapped[str | None] = mapped_column(String(20))
    actual_plate: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str] = mapped_column(String(255))
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AttendanceApproval(Model):
    """Lịch sử trạng thái - append-only."""

    __tablename__ = "attendance_approvals"
    id: Mapped[int] = mapped_column(primary_key=True)
    attendance_id: Mapped[int] = mapped_column(ForeignKey("attendances.id", ondelete="CASCADE"), index=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(12))  # SUBMIT / APPROVE / RETURN / REVOKE / LOCK
    from_status: Mapped[str] = mapped_column(String(12))
    to_status: Mapped[str] = mapped_column(String(12))
    reason: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    actor = relationship("User")
