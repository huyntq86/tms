from datetime import date, datetime

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Model, TimestampMixin


class DriverStatus:
    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"


class Driver(TimestampMixin, Model):
    __tablename__ = "drivers"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), unique=True)
    driver_code: Mapped[str] = mapped_column(String(30), unique=True)
    full_name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(20))
    team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id"), index=True)
    status: Mapped[str] = mapped_column(String(10), default=DriverStatus.ACTIVE)
    id_number: Mapped[str | None] = mapped_column(String(20))
    bank_name: Mapped[str | None] = mapped_column(String(100))
    bank_account: Mapped[str | None] = mapped_column(String(30))
    bank_holder: Mapped[str | None] = mapped_column(String(120))
    location_consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user = relationship("User")
    team = relationship("Team")


class Vehicle(TimestampMixin, Model):
    __tablename__ = "vehicles"
    id: Mapped[int] = mapped_column(primary_key=True)
    license_plate: Mapped[str] = mapped_column(String(20))
    plate_normalized: Mapped[str] = mapped_column(String(20), unique=True)
    vehicle_type: Mapped[str | None] = mapped_column(String(50))
    status: Mapped[str] = mapped_column(String(10), default="ACTIVE")
    odometer_km: Mapped[int | None] = mapped_column(Integer)
    maint_interval_km: Mapped[int | None] = mapped_column(Integer)
    maint_interval_days: Mapped[int | None] = mapped_column(Integer)
    last_maint_km: Mapped[int | None] = mapped_column(Integer)
    last_maint_date: Mapped[date | None] = mapped_column(Date)


class VehicleAssignment(TimestampMixin, Model):
    """Phân bổ xe mặc định, hiệu lực [valid_from, valid_to)."""

    __tablename__ = "vehicle_assignments"
    __table_args__ = (
        CheckConstraint("valid_to IS NULL OR valid_to > valid_from", name="valid_range"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    driver_id: Mapped[int] = mapped_column(ForeignKey("drivers.id"), index=True)
    vehicle_id: Mapped[int] = mapped_column(ForeignKey("vehicles.id"), index=True)
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(String(255))

    driver = relationship("Driver")
    vehicle = relationship("Vehicle")
