from datetime import date
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, ForeignKey, Index, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Model, TimestampMixin

MONEY = Numeric(15, 2)


class WorkType(TimestampMixin, Model):
    __tablename__ = "work_types"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(30), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    unit: Mapped[str] = mapped_column(String(20), default="container")
    active: Mapped[bool] = mapped_column(default=True)


class WorkingArea(TimestampMixin, Model):
    __tablename__ = "working_areas"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(30), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    active: Mapped[bool] = mapped_column(default=True)


class PricingRule(TimestampMixin, Model):
    """Đơn giá theo loại công + khu vực, hiệu lực [valid_from, valid_to).

    Ràng buộc không chồng lấn được kiểm tra trong service (khóa dòng) và
    bằng exclusion constraint PostgreSQL trong migration.
    """

    __tablename__ = "pricing_rules"
    __table_args__ = (
        CheckConstraint("price >= 0", name="price_non_negative"),
        CheckConstraint("valid_to IS NULL OR valid_to > valid_from", name="valid_range"),
        Index("ix_pricing_lookup", "work_type_id", "area_id", "valid_from"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    work_type_id: Mapped[int] = mapped_column(ForeignKey("work_types.id"))
    area_id: Mapped[int] = mapped_column(ForeignKey("working_areas.id"))
    price: Mapped[Decimal] = mapped_column(MONEY)
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(String(255))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))

    work_type = relationship("WorkType")
    area = relationship("WorkingArea")
