"""Ngày nghiệp vụ theo Asia/Ho_Chi_Minh; timestamp lưu UTC (BR03)."""

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

BUSINESS_TZ = ZoneInfo("Asia/Ho_Chi_Minh")


def utcnow() -> datetime:
    return datetime.now(UTC)


def business_date(at: datetime | None = None) -> date:
    at = at or utcnow()
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    return at.astimezone(BUSINESS_TZ).date()


def month_bounds(year: int, month: int) -> tuple[date, date]:
    """Trả về [start, end) của tháng."""
    start = date(year, month, 1)
    end = date(year + (month == 12), month % 12 + 1, 1)
    return start, end


def to_local_iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(BUSINESS_TZ).isoformat()
