"""v0.2 – vận hành: đơn hàng, container, chuyến, chặng, sự kiện, ca tài xế, vị trí, nghỉ phép."""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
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


class OrderKind:
    EXPORT = "EXPORT"
    IMPORT = "IMPORT"
    DOMESTIC = "DOMESTIC"
    ALL = (EXPORT, IMPORT, DOMESTIC)
    LABELS = {EXPORT: "Xuất (Booking)", IMPORT: "Nhập (Bill)", DOMESTIC: "Nội địa / việc khác"}


class OrderStatus:
    NEW = "NEW"
    IN_PROGRESS = "IN_PROGRESS"
    DONE = "DONE"
    CANCELLED = "CANCELLED"
    LABELS = {NEW: "Khởi tạo", IN_PROGRESS: "Đang xử lý", DONE: "Hoàn thành", CANCELLED: "Đã hủy"}


class Order(TimestampMixin, Model):
    __tablename__ = "orders"
    __table_args__ = (UniqueConstraint("ref_no", "shipping_line_id", "kind"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))
    ref_no: Mapped[str] = mapped_column(String(60))  # số booking / bill / mã việc
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), index=True)
    shipping_line_id: Mapped[int | None] = mapped_column(ForeignKey("shipping_lines.id"))
    source: Mapped[str] = mapped_column(String(10), default="MANUAL")  # MANUAL / EXCEL / PARTNER
    source_partner_id: Mapped[int | None] = mapped_column(ForeignKey("partners.id"))
    vessel: Mapped[str | None] = mapped_column(String(120))
    cutoff_si: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cutoff_cy: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # cắt máng
    storage_deadline: Mapped[date | None] = mapped_column(Date)  # hạn lưu cont
    empty_return_deadline: Mapped[date | None] = mapped_column(Date)  # hạn trả rỗng
    do_received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(12), default=OrderStatus.NEW, index=True)
    note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))

    customer = relationship("Customer")
    shipping_line = relationship("ShippingLine")
    containers = relationship("Container", back_populates="order", order_by="Container.id")


class Container(TimestampMixin, Model):
    __tablename__ = "containers"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    container_no: Mapped[str | None] = mapped_column(String(11), index=True)
    seal_no: Mapped[str | None] = mapped_column(String(30))
    size_type: Mapped[str] = mapped_column(String(6))  # 20DC / 40DC / 40HC / 45HC / 20RF ...
    weight_kg: Mapped[int | None] = mapped_column(Integer)
    # Địa điểm theo loại đơn: xuất = depot rỗng -> kho -> cảng; nhập = cảng -> kho -> depot
    loc_a_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id"))
    loc_b_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id"))
    loc_c_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id"))
    status: Mapped[str] = mapped_column(String(12), default="NEW")  # NEW / IN_PROGRESS / DONE / CANCELLED
    note: Mapped[str | None] = mapped_column(String(255))

    order = relationship("Order", back_populates="containers")
    loc_a = relationship("Location", foreign_keys=[loc_a_id])
    loc_b = relationship("Location", foreign_keys=[loc_b_id])
    loc_c = relationship("Location", foreign_keys=[loc_c_id])

    @property
    def size_group(self) -> str:
        return (self.size_type or "")[:2]  # "20" / "40" / "45"


class LegType:
    PICKUP_EMPTY = "PICKUP_EMPTY"   # lấy rỗng
    STUFFING = "STUFFING"           # đóng hàng tại kho
    DROP_FULL = "DROP_FULL"         # hạ bãi / cảng (xuất)
    PICKUP_FULL = "PICKUP_FULL"     # lấy hàng tại cảng (nhập)
    DELIVERY = "DELIVERY"           # giao hàng / rút hàng tại kho
    RETURN_EMPTY = "RETURN_EMPTY"   # trả rỗng
    PICKUP = "PICKUP"               # nội địa: nhận
    DROP = "DROP"                   # nội địa: giao
    CUSTOM = "CUSTOM"
    ALL = (PICKUP_EMPTY, STUFFING, DROP_FULL, PICKUP_FULL, DELIVERY, RETURN_EMPTY, PICKUP, DROP, CUSTOM)
    LABELS = {
        PICKUP_EMPTY: "Lấy rỗng", STUFFING: "Đóng hàng", DROP_FULL: "Hạ bãi/cảng", PICKUP_FULL: "Lấy hàng",
        DELIVERY: "Rút hàng / giao hàng", RETURN_EMPTY: "Trả rỗng", PICKUP: "Nhận hàng", DROP: "Giao hàng", CUSTOM: "Khác",
    }
    TEMPLATE = {
        "EXPORT": [(PICKUP_EMPTY, "loc_a"), (STUFFING, "loc_b"), (DROP_FULL, "loc_c")],
        "IMPORT": [(PICKUP_FULL, "loc_a"), (DELIVERY, "loc_b"), (RETURN_EMPTY, "loc_c")],
        "DOMESTIC": [(PICKUP, "loc_a"), (DROP, "loc_b")],
    }
    # Chặng diễn ra tại địa điểm khách: dùng làm "điểm đến" của tuyến khi tính giá theo chuyến
    CUSTOMER_SITE = (STUFFING, DELIVERY, DROP)
    # Chặng cần lệnh của hãng tàu / cảng: lấy cont (lệnh cấp rỗng, EDO) và hạ cont (lệnh hạ hàng, lệnh hạ rỗng)
    PICKUP_ORDER = (PICKUP_EMPTY, PICKUP_FULL)
    DROP_ORDER = (DROP_FULL, RETURN_EMPTY)
    ORDER_LABELS = {PICKUP_EMPTY: "Lệnh cấp rỗng", PICKUP_FULL: "Lệnh giao hàng / EDO",
                    DROP_FULL: "Lệnh hạ hàng", RETURN_EMPTY: "Lệnh hạ rỗng"}


class TripStatus:
    PLANNED = "PLANNED"        # đã tạo, chưa giao
    ASSIGNED = "ASSIGNED"      # đã giao tài xế, chờ nhận
    ACCEPTED = "ACCEPTED"      # tài xế đã nhận
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"    # đủ mốc, chờ trưởng ca duyệt
    APPROVED = "APPROVED"      # được tính công
    LOCKED = "LOCKED"          # kỳ lương đã chốt
    CANCELLED = "CANCELLED"
    LABELS = {
        PLANNED: "Chờ giao", ASSIGNED: "Đã giao", ACCEPTED: "Đã nhận", IN_PROGRESS: "Đang chạy",
        COMPLETED: "Hoàn thành", APPROVED: "Đã duyệt", LOCKED: "Đã khóa", CANCELLED: "Đã hủy",
    }
    ACTIVE = (ASSIGNED, ACCEPTED, IN_PROGRESS)
    OPEN = (PLANNED, ASSIGNED, ACCEPTED, IN_PROGRESS, COMPLETED)


class Trip(TimestampMixin, Model):
    __tablename__ = "trips"
    __table_args__ = (Index("ix_trip_driver_status", "driver_id", "status"), Index("ix_trip_period", "period_id"))
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    status: Mapped[str] = mapped_column(String(12), default=TripStatus.PLANNED)
    version: Mapped[int] = mapped_column(Integer, default=1)
    driver_id: Mapped[int | None] = mapped_column(ForeignKey("drivers.id"))
    vehicle_id: Mapped[int | None] = mapped_column(ForeignKey("vehicles.id"))
    trailer_id: Mapped[int | None] = mapped_column(ForeignKey("trailers.id"))
    partner_id: Mapped[int | None] = mapped_column(ForeignKey("partners.id"))  # thuê xe ngoài
    partner_cost: Mapped[Decimal | None] = mapped_column(MONEY)
    planned_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    period_id: Mapped[int | None] = mapped_column(ForeignKey("payroll_periods.id"))
    distance_km: Mapped[float | None] = mapped_column(Float)
    pay_override: Mapped[Decimal | None] = mapped_column(MONEY)  # trưởng ca đặt tay khi thiếu giá
    pay_override_reason: Mapped[str | None] = mapped_column(String(255))
    revenue_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    reject_reason: Mapped[str | None] = mapped_column(String(255))
    dispatch_note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))

    order = relationship("Order")
    driver = relationship("Driver")
    vehicle = relationship("Vehicle")
    trailer = relationship("Trailer")
    partner = relationship("Partner")
    legs = relationship("TripLeg", back_populates="trip", order_by="TripLeg.seq", cascade="all, delete-orphan")
    trip_containers = relationship("TripContainer", cascade="all, delete-orphan")
    pay_lines = relationship("TripPayLine", cascade="all, delete-orphan", order_by="TripPayLine.id")

    @property
    def containers(self):
        return [tc.container for tc in self.trip_containers]


class TripContainer(Model):
    """Một chuyến có thể chở nhiều container (vd 2 x 20')."""

    __tablename__ = "trip_containers"
    __table_args__ = (UniqueConstraint("trip_id", "container_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    trip_id: Mapped[int] = mapped_column(ForeignKey("trips.id", ondelete="CASCADE"))
    container_id: Mapped[int] = mapped_column(ForeignKey("containers.id"), index=True)
    container = relationship("Container")


class LegStatus:
    PENDING = "PENDING"
    ARRIVED = "ARRIVED"
    DONE = "DONE"
    SKIPPED = "SKIPPED"
    LABELS = {PENDING: "Chưa tới", ARRIVED: "Đã đến", DONE: "Xong", SKIPPED: "Bỏ qua"}


class TripLeg(Model):
    __tablename__ = "trip_legs"
    __table_args__ = (UniqueConstraint("trip_id", "seq"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    trip_id: Mapped[int] = mapped_column(ForeignKey("trips.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    leg_type: Mapped[str] = mapped_column(String(14))
    location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id"))
    status: Mapped[str] = mapped_column(String(8), default=LegStatus.PENDING)
    driver_id: Mapped[int | None] = mapped_column(ForeignKey("drivers.id"))  # tài xế thực hiện chặng
    # Lệnh của hãng tàu / cảng cho chặng này (lệnh cấp rỗng, EDO, lệnh hạ hàng, lệnh hạ rỗng) – điều độ nhập tay,
    # có thể bổ sung sau khi đã giao tài xế (lệnh hạ thường có muộn)
    order_no: Mapped[str | None] = mapped_column(String(60))
    order_pin: Mapped[str | None] = mapped_column(String(60))  # mã PIN / mã đăng ký ePort
    order_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    order_note: Mapped[str | None] = mapped_column(String(255))
    arrived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    note: Mapped[str | None] = mapped_column(String(255))

    trip = relationship("Trip", back_populates="legs")
    location = relationship("Location")

    @property
    def wait_minutes(self) -> int | None:
        if self.arrived_at and self.done_at:
            return max(int((self.done_at - self.arrived_at).total_seconds() // 60), 0)
        return None


class TripEvent(Model):
    """Nhật ký mốc / sự cố của chuyến (append-only)."""

    __tablename__ = "trip_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    trip_id: Mapped[int] = mapped_column(ForeignKey("trips.id", ondelete="CASCADE"), index=True)
    leg_id: Mapped[int | None] = mapped_column(ForeignKey("trip_legs.id", ondelete="CASCADE"))
    event_type: Mapped[str] = mapped_column(String(16))  # ASSIGN/ACCEPT/REJECT/ARRIVE/DONE/INCIDENT/REASSIGN/...
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)  # giờ hiệu lực
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    client_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    late_sync: Mapped[bool] = mapped_column(Boolean, default=False)
    lat: Mapped[float | None] = mapped_column(Float)
    lng: Mapped[float | None] = mapped_column(Float)
    accuracy_m: Mapped[float | None] = mapped_column(Float)
    mock_location: Mapped[bool] = mapped_column(Boolean, default=False)
    data: Mapped[dict | None] = mapped_column(JSON)
    note: Mapped[str | None] = mapped_column(String(500))
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))

    actor = relationship("User")


class ShiftStatus:
    OPEN = "OPEN"
    CLOSED = "CLOSED"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    LABELS = {OPEN: "Đang trong ca", CLOSED: "Đã kết thúc", NEEDS_REVIEW: "Chờ duyệt", APPROVED: "Đã duyệt",
              REJECTED: "Không công nhận"}
    COUNTED = (CLOSED, APPROVED)


class DriverShift(TimestampMixin, Model):
    """Ca làm việc của tài xế: vào ca / kết thúc ca."""

    __tablename__ = "driver_shifts"
    __table_args__ = (Index("ix_shift_driver_date", "driver_id", "business_date"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    driver_id: Mapped[int] = mapped_column(ForeignKey("drivers.id"))
    business_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(12), default=ShiftStatus.OPEN)
    vehicle_id: Mapped[int | None] = mapped_column(ForeignKey("vehicles.id"))
    trailer_id: Mapped[int | None] = mapped_column(ForeignKey("trailers.id"))
    checkin_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    checkin_lat: Mapped[float | None] = mapped_column(Float)
    checkin_lng: Mapped[float | None] = mapped_column(Float)
    checkin_location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id"))
    checkin_in_zone: Mapped[bool] = mapped_column(Boolean, default=False)
    odo_start: Mapped[int | None] = mapped_column(Integer)
    checkout_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    checkout_lat: Mapped[float | None] = mapped_column(Float)
    checkout_lng: Mapped[float | None] = mapped_column(Float)
    checkout_in_zone: Mapped[bool | None] = mapped_column(Boolean)
    odo_end: Mapped[int | None] = mapped_column(Integer)
    mock_location: Mapped[bool] = mapped_column(Boolean, default=False)
    checklist: Mapped[dict | None] = mapped_column(JSON)
    review_reason: Mapped[str | None] = mapped_column(String(255))
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    note: Mapped[str | None] = mapped_column(String(255))

    driver = relationship("Driver")
    vehicle = relationship("Vehicle")
    trailer = relationship("Trailer")
    checkin_location = relationship("Location")

    @property
    def hours(self) -> float | None:
        if self.checkout_at:
            return round((self.checkout_at - self.checkin_at).total_seconds() / 3600, 2)
        return None

    @property
    def km(self) -> int | None:
        if self.odo_start is not None and self.odo_end is not None:
            return self.odo_end - self.odo_start
        return None


class LocationPing(Model):
    __tablename__ = "location_pings"
    __table_args__ = (Index("ix_ping_driver_at", "driver_id", "at"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    driver_id: Mapped[int] = mapped_column(ForeignKey("drivers.id"))
    # NULL: vị trí thu theo chuyến (chế độ giao theo chuyến, tài xế không vào ca)
    shift_id: Mapped[int | None] = mapped_column(ForeignKey("driver_shifts.id", ondelete="CASCADE"))
    trip_id: Mapped[int | None] = mapped_column(ForeignKey("trips.id"))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    lat: Mapped[float] = mapped_column(Float)
    lng: Mapped[float] = mapped_column(Float)
    accuracy_m: Mapped[float | None] = mapped_column(Float)
    speed_kmh: Mapped[float | None] = mapped_column(Float)


class LeaveRequest(TimestampMixin, Model):
    __tablename__ = "leave_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    driver_id: Mapped[int] = mapped_column(ForeignKey("drivers.id"), index=True)
    date_from: Mapped[date] = mapped_column(Date)
    date_to: Mapped[date] = mapped_column(Date)
    leave_type: Mapped[str] = mapped_column(String(10))  # PAID / UNPAID / SICK
    reason: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(10), default="PENDING")
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    driver = relationship("Driver")


__all__ = [
    "Container", "DriverShift", "LeaveRequest", "LegStatus", "LegType", "LocationPing", "Order", "OrderKind",
    "OrderStatus", "ShiftStatus", "Trip", "TripContainer", "TripEvent", "TripLeg", "TripStatus",
]

