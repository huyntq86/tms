"""v0.2 – danh mục mở rộng: khách hàng, đối tác, hãng tàu, địa điểm, romooc, giấy tờ, bảo trì, cấu hình."""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import JSON, Date, DateTime, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Model, TimestampMixin, utcnow
from .catalog import MONEY


class Customer(TimestampMixin, Model):
    __tablename__ = "customers"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(30), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    tax_code: Mapped[str | None] = mapped_column(String(20))
    address: Mapped[str | None] = mapped_column(String(255))
    contact: Mapped[str | None] = mapped_column(String(120))
    active: Mapped[bool] = mapped_column(default=True)


class Partner(TimestampMixin, Model):
    """Xe vệ tinh / đối tác vận tải (ủy quyền)."""

    __tablename__ = "partners"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(30), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    tax_code: Mapped[str | None] = mapped_column(String(20))
    phone: Mapped[str | None] = mapped_column(String(30))
    active: Mapped[bool] = mapped_column(default=True)


class ShippingLine(TimestampMixin, Model):
    __tablename__ = "shipping_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(30), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    active: Mapped[bool] = mapped_column(default=True)


class LocKind:
    PORT = "PORT"          # cảng
    DEPOT = "DEPOT"        # depot rỗng
    WAREHOUSE = "WAREHOUSE"  # kho / nơi đóng-rút hàng
    YARD = "YARD"          # bãi xe công ty
    OTHER = "OTHER"
    ALL = (PORT, DEPOT, WAREHOUSE, YARD, OTHER)
    LABELS = {PORT: "Cảng", DEPOT: "Depot", WAREHOUSE: "Kho khách", YARD: "Bãi xe", OTHER: "Khác"}


class Location(TimestampMixin, Model):
    __tablename__ = "locations"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(30), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(12), default=LocKind.OTHER)
    address: Mapped[str | None] = mapped_column(String(255))
    area_id: Mapped[int | None] = mapped_column(ForeignKey("working_areas.id"))  # vùng tính giá
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id"))
    lat: Mapped[float | None] = mapped_column(Float)
    lng: Mapped[float | None] = mapped_column(Float)
    radius_m: Mapped[int] = mapped_column(Integer, default=300)
    allow_checkin: Mapped[bool] = mapped_column(default=False)  # điểm được phép vào ca
    active: Mapped[bool] = mapped_column(default=True)

    area = relationship("WorkingArea")


class Trailer(TimestampMixin, Model):
    """Romooc."""

    __tablename__ = "trailers"
    id: Mapped[int] = mapped_column(primary_key=True)
    plate: Mapped[str] = mapped_column(String(20))
    plate_normalized: Mapped[str] = mapped_column(String(20), unique=True)
    trailer_type: Mapped[str | None] = mapped_column(String(50))
    payload_kg: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(10), default="ACTIVE")


class DocType:
    INSPECTION = "INSPECTION"   # đăng kiểm
    BADGE = "BADGE"             # phù hiệu
    INSURANCE = "INSURANCE"     # bảo hiểm
    REGISTRATION = "REGISTRATION"  # đăng ký xe
    LICENSE = "LICENSE"         # GPLX
    OTHER = "OTHER"
    ALL = (INSPECTION, BADGE, INSURANCE, REGISTRATION, LICENSE, OTHER)
    LABELS = {INSPECTION: "Đăng kiểm", BADGE: "Phù hiệu", INSURANCE: "Bảo hiểm", REGISTRATION: "Đăng ký",
              LICENSE: "GPLX", OTHER: "Khác"}
    # Hết hạn thì chặn điều độ
    BLOCKING = (INSPECTION, BADGE, INSURANCE, LICENSE)


class Document(TimestampMixin, Model):
    """Giấy tờ của xe / romooc / tài xế."""

    __tablename__ = "documents"
    __table_args__ = (Index("ix_doc_owner", "owner_type", "owner_id"), Index("ix_doc_expiry", "expires_on"))
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_type: Mapped[str] = mapped_column(String(10))  # VEHICLE / TRAILER / DRIVER
    owner_id: Mapped[int] = mapped_column(Integer)
    doc_type: Mapped[str] = mapped_column(String(15))
    number: Mapped[str | None] = mapped_column(String(60))
    license_class: Mapped[str | None] = mapped_column(String(10))
    issued_on: Mapped[date | None] = mapped_column(Date)
    expires_on: Mapped[date | None] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(String(255))
    attachment_id: Mapped[int | None] = mapped_column(ForeignKey("attachments.id"))


class Maintenance(TimestampMixin, Model):
    """Bảo trì định kỳ / sửa chữa. Phiếu OPEN => xe không được điều độ."""

    __tablename__ = "maintenances"
    id: Mapped[int] = mapped_column(primary_key=True)
    vehicle_id: Mapped[int | None] = mapped_column(ForeignKey("vehicles.id"), index=True)
    trailer_id: Mapped[int | None] = mapped_column(ForeignKey("trailers.id"), index=True)
    kind: Mapped[str] = mapped_column(String(10), default="REPAIR")  # PLANNED / REPAIR
    opened_on: Mapped[date] = mapped_column(Date)
    closed_on: Mapped[date | None] = mapped_column(Date)
    odometer_km: Mapped[int | None] = mapped_column(Integer)
    description: Mapped[str] = mapped_column(String(500))
    vendor: Mapped[str | None] = mapped_column(String(200))
    cost: Mapped[Decimal | None] = mapped_column(MONEY)
    status: Mapped[str] = mapped_column(String(6), default="OPEN")  # OPEN / DONE


class ExpenseCategory(TimestampMixin, Model):
    __tablename__ = "expense_categories"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(30), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    requires_invoice: Mapped[bool] = mapped_column(default=False)
    report_group: Mapped[str | None] = mapped_column(String(20))  # LIFT_ON / LIFT_OFF / TOLL / FUEL / ...
    max_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    active: Mapped[bool] = mapped_column(default=True)


class AllowanceType(TimestampMixin, Model):
    __tablename__ = "allowance_types"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(30), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    taxable: Mapped[bool] = mapped_column(default=True)
    active: Mapped[bool] = mapped_column(default=True)


class Setting(Model):
    """Cấu hình nghiệp vụ dạng key/value (JSON). Xem tms/services/settings_service.py để biết danh sách khóa."""

    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[dict | list | str | int | float | bool | None] = mapped_column(JSON)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Attachment(Model):
    __tablename__ = "attachments"
    __table_args__ = (Index("ix_attach_owner", "owner_type", "owner_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_type: Mapped[str | None] = mapped_column(String(20))  # TRIP_EVENT / EXPENSE / SHIFT / DOCUMENT / ...
    owner_id: Mapped[int | None] = mapped_column(Integer)
    path: Mapped[str] = mapped_column(String(255))
    filename: Mapped[str] = mapped_column(String(200))
    mime: Mapped[str] = mapped_column(String(60))
    size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    uploaded_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Notification(Model):
    __tablename__ = "notifications"
    __table_args__ = (Index("ix_notif_user_read", "user_id", "read_at"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str | None] = mapped_column(Text)
    link: Mapped[str | None] = mapped_column(String(255))
    dedup_key: Mapped[str | None] = mapped_column(String(120), index=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class DutyShift(TimestampMixin, Model):
    """Ca trực điều độ: trưởng ca + biên bản giao ca."""

    __tablename__ = "duty_shifts"
    id: Mapped[int] = mapped_column(primary_key=True)
    work_date: Mapped[date] = mapped_column(Date, index=True)
    name: Mapped[str] = mapped_column(String(40))  # Ca ngày / Ca đêm
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id"))
    lead_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    handover_note: Mapped[str | None] = mapped_column(Text)
    handover_to: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(8), default="OPEN")  # OPEN / CLOSED

    lead = relationship("User", foreign_keys=[lead_user_id])
    team = relationship("Team")


__all__ = [
    "AllowanceType", "Attachment", "Customer", "DocType", "Document", "DutyShift", "ExpenseCategory", "LocKind",
    "Location", "Maintenance", "Notification", "Partner", "Setting", "ShippingLine", "Trailer",
]


class PushDevice(Model):
    """Điện thoại nhận thông báo đẩy (Firebase Cloud Messaging) của một người dùng."""

    __tablename__ = "push_devices"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token: Mapped[str] = mapped_column(String(512), unique=True)
    platform: Mapped[str] = mapped_column(String(16), default="android")
    app_version: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

