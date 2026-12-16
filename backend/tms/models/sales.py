"""Kinh doanh: yêu cầu báo giá của khách hàng (cổng dịch vụ) -> hệ thống tính quãng đường, đề xuất giá ->
nhân viên định giá -> người có quyền duyệt -> khách xem giá qua đường dẫn riêng, đồng ý / từ chối -> tạo lệnh."""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import JSON, Date, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Model, TimestampMixin
from .catalog import MONEY


class QuoteStatus:
    SUBMITTED = "SUBMITTED"   # khách vừa gửi; hệ thống đã đề xuất giá, chờ nhân viên định giá
    PENDING = "PENDING"       # đã định giá, chờ duyệt
    APPROVED = "APPROVED"     # đã duyệt: khách xem được giá
    ACCEPTED = "ACCEPTED"     # khách đồng ý
    DECLINED = "DECLINED"     # khách không đồng ý
    REJECTED = "REJECTED"     # công ty không nhận vận chuyển yêu cầu này
    ORDERED = "ORDERED"       # đã tạo lệnh điều độ
    LABELS = {SUBMITTED: "Chờ định giá", PENDING: "Chờ duyệt giá", APPROVED: "Đã gửi giá cho khách",
              ACCEPTED: "Khách đồng ý", DECLINED: "Khách không đồng ý", REJECTED: "Không nhận",
              ORDERED: "Đã tạo lệnh"}
    OPEN = (SUBMITTED, PENDING, APPROVED, ACCEPTED)


class QuoteRequest(TimestampMixin, Model):
    __tablename__ = "quote_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)
    token: Mapped[str] = mapped_column(String(48), unique=True)  # đường dẫn riêng của khách
    status: Mapped[str] = mapped_column(String(12), default=QuoteStatus.SUBMITTED, index=True)
    # khách hàng
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id"))
    company_name: Mapped[str | None] = mapped_column(String(200))
    contact_name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str] = mapped_column(String(30))
    email: Mapped[str | None] = mapped_column(String(120))
    # hàng hóa
    kind: Mapped[str] = mapped_column(String(10))  # EXPORT / IMPORT / DOMESTIC
    containers: Mapped[list] = mapped_column(JSON, default=list)  # [{"size_type": "40HC", "qty": 2}]
    weight_kg: Mapped[int | None] = mapped_column(Integer)
    pickup_date: Mapped[date | None] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(Text)
    # điểm đi / điểm đến
    origin_text: Mapped[str] = mapped_column(String(255))
    origin_lat: Mapped[float | None] = mapped_column(Float)
    origin_lng: Mapped[float | None] = mapped_column(Float)
    origin_location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id"))
    dest_text: Mapped[str] = mapped_column(String(255))
    dest_lat: Mapped[float | None] = mapped_column(Float)
    dest_lng: Mapped[float | None] = mapped_column(Float)
    dest_location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id"))
    # tuyến đường (tính tự động)
    route_km: Mapped[float | None] = mapped_column(Float)
    route_minutes: Mapped[int | None] = mapped_column(Integer)
    route_source: Mapped[str | None] = mapped_column(String(20))  # osrm / estimate
    route_geometry: Mapped[list | None] = mapped_column(JSON)  # [[lat, lng], ...]
    # giá
    km_for_price: Mapped[float | None] = mapped_column(Float)
    suggested_price: Mapped[Decimal | None] = mapped_column(MONEY)
    suggest_detail: Mapped[list | None] = mapped_column(JSON)
    price: Mapped[Decimal | None] = mapped_column(MONEY)
    price_note: Mapped[str | None] = mapped_column(Text)  # điều kiện gửi khách (gồm / chưa gồm phí...)
    valid_until: Mapped[date | None] = mapped_column(Date)
    priced_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    priced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str | None] = mapped_column(String(255))  # lý do trả lại / không nhận
    customer_reply: Mapped[str | None] = mapped_column(String(255))
    replied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"))
    source: Mapped[str] = mapped_column(String(10), default="PORTAL")  # PORTAL / STAFF
    ip: Mapped[str | None] = mapped_column(String(45))

    customer = relationship("Customer")
    origin_location = relationship("Location", foreign_keys=[origin_location_id])
    dest_location = relationship("Location", foreign_keys=[dest_location_id])
    pricer = relationship("User", foreign_keys=[priced_by])
    approver = relationship("User", foreign_keys=[approved_by])
