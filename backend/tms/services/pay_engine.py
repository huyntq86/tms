"""Engine tính tiền chuyến cấu hình được (Q13, Q14, Q15).

- pay.scope = TRIP: một đơn giá cho cả chuyến, job_type = loại đơn (EXPORT/IMPORT/DOMESTIC).
- pay.scope = LEG : cộng đơn giá từng chặng, job_type = loại chặng.
- Đơn vị /chuyến, /container (2 x 20' = 2), /km.
- Chọn đơn giá cụ thể nhất: khách hàng > tuyến > vùng > km > đồng giá; cỡ cont cụ thể > mọi cỡ; loại việc cụ thể > ANY.
"""

import math
from dataclasses import dataclass, field
from datetime import date, time
from decimal import Decimal

from sqlalchemy import or_, select

from ..common.timeutil import BUSINESS_TZ, business_date
from ..extensions import db
from ..models import (
    LegStatus,
    LegType,
    Location,
    RateBasis,
    RateUnit,
    SurchargeKind,
    SurchargeRule,
    Trip,
    TripRate,
)
from . import settings_service as cfg

BASIS_SCORE = {RateBasis.ROUTE: 30, RateBasis.ZONE: 20, RateBasis.KM: 10, RateBasis.FLAT: 0}
Q2 = Decimal("0.01")


@dataclass
class Line:
    driver_id: int
    kind: str
    description: str
    amount: Decimal
    quantity: float = 1
    unit_price: Decimal | None = None
    rate_id: int | None = None
    surcharge_rule_id: int | None = None
    leg_id: int | None = None


@dataclass
class Result:
    lines: list[Line] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    revenue: Decimal | None = None
    revenue_missing: bool = False
    km: float | None = None
    km_estimated: bool = False

    @property
    def total(self) -> Decimal:
        return sum((x.amount for x in self.lines), Decimal(0))


def match_rate(rate_kind: str, scope: str, job_type: str, size_group: str | None, from_id: int | None,
               to_id: int | None, area_id: int | None, customer_id: int | None, day: date,
               has_km: bool, km: float | None = None, weight_kg: int | None = None) -> TripRate | None:
    stmt = select(TripRate).where(
        TripRate.rate_kind == rate_kind, TripRate.scope == scope, TripRate.active.is_(True),
        TripRate.job_type.in_([job_type, "ANY"]), TripRate.valid_from <= day,
        or_(TripRate.valid_to.is_(None), TripRate.valid_to > day),
        or_(TripRate.size_group.is_(None), TripRate.size_group == size_group),
        or_(TripRate.customer_id.is_(None), TripRate.customer_id == customer_id),
    )
    best, best_key = None, None
    for r in db.session.scalars(stmt):
        if r.basis == RateBasis.ROUTE and not (r.from_location_id == from_id and r.to_location_id == to_id):
            continue
        if r.basis == RateBasis.ZONE and (area_id is None or r.area_id != area_id):
            continue
        if r.basis == RateBasis.KM and not has_km:
            continue
        # bậc quãng đường / tải trọng
        if not _in_band(km, r.km_from, r.km_to) or not _in_band(weight_kg, r.weight_from_kg, r.weight_to_kg):
            continue
        if r.unit == RateUnit.PER_TON and not weight_kg:
            continue
        banded = (r.km_from is not None or r.km_to is not None) + (r.weight_from_kg is not None
                                                                   or r.weight_to_kg is not None)
        score = BASIS_SCORE[r.basis] + (100 if r.customer_id else 0) + (5 if r.size_group else 0) + (
            3 if r.job_type != "ANY" else 0) + 2 * banded
        key = (score, r.valid_from, r.id)
        if best_key is None or key > best_key:
            best, best_key = r, key
    return best


def _in_band(value, lo, hi) -> bool:
    if lo is None and hi is None:
        return True
    if value is None:
        return False
    return (lo is None or value >= lo) and (hi is None or value < hi)


def _amount(rate: TripRate, n_containers: int, km: float | None, weight_kg: int | None = None) -> tuple[Decimal, float]:
    if rate.unit == RateUnit.PER_CONTAINER:
        qty = float(max(n_containers, 1))
    elif rate.unit == RateUnit.PER_KM:
        qty = float(km or 0)
    elif rate.unit == RateUnit.PER_TON:
        qty = round((weight_kg or 0) / 1000, 3)
    else:
        qty = 1.0
    return (Decimal(rate.price) * Decimal(str(qty))).quantize(Q2), qty


def _haversine_km(a, b) -> float:
    lat1, lng1, lat2, lng2 = map(math.radians, (a.lat, a.lng, b.lat, b.lng))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(h))


def estimate_km(trip: Trip) -> float | None:
    """Ước tính quãng đường chuyến: cộng khoảng cách giữa các điểm liên tiếp có tọa độ × hệ số đường bộ."""
    pts = [lg.location for lg in _active_legs(trip) if lg.location and lg.location.lat is not None
           and lg.location.lng is not None]
    if len(pts) < 2:
        return None
    straight = sum(_haversine_km(a, b) for a, b in zip(pts, pts[1:], strict=False))
    return round(straight * float(cfg.get("route.road_factor") or 1.3), 1)


def trip_km(trip: Trip) -> tuple[float | None, bool]:
    """(km, có phải ước tính): km nhập tay ưu tiên; không có thì ước tính từ tọa độ nếu bật cấu hình."""
    if trip.distance_km is not None:
        return trip.distance_km, False
    if cfg.get("route.auto_distance"):
        km = estimate_km(trip)
        return km, km is not None
    return None, False


def trip_weight_kg(trip: Trip) -> int | None:
    w = [c.weight_kg for c in trip.containers if c.weight_kg]
    return sum(w) if w else None


def _area(loc_id: int | None) -> int | None:
    loc = db.session.get(Location, loc_id) if loc_id else None
    return loc.area_id if loc else None


def _active_legs(trip: Trip):
    return [lg for lg in trip.legs if lg.status != LegStatus.SKIPPED]


def _trip_route(trip: Trip) -> tuple[int | None, int | None]:
    legs = _active_legs(trip)
    if not legs:
        return None, None
    site = next((lg for lg in legs if lg.leg_type in LegType.CUSTOMER_SITE), legs[-1])
    return legs[0].location_id, site.location_id


def _size_group(trip: Trip) -> str | None:
    groups = [c.size_group for c in trip.containers if c.size_group]
    return max(groups) if groups else None


def pay_day(trip: Trip) -> date:
    return business_date(trip.completed_at) if trip.completed_at else business_date()


def _split(trip: Trip, amount: Decimal) -> dict[int, Decimal]:
    """Chia tiền chuyến theo số chặng mỗi tài xế làm (pay.split_by_legs)."""
    legs = _active_legs(trip)
    counts: dict[int, int] = {}
    for lg in legs:
        d = lg.driver_id or trip.driver_id
        if d:
            counts[d] = counts.get(d, 0) + 1
    if not counts or not cfg.get("pay.split_by_legs") or len(counts) == 1:
        return {trip.driver_id or next(iter(counts), None): amount} if (trip.driver_id or counts) else {}
    total_legs = sum(counts.values())
    out, acc = {}, Decimal(0)
    items = list(counts.items())
    for i, (d, c) in enumerate(items):
        part = amount - acc if i == len(items) - 1 else (amount * c / total_legs).quantize(Q2)
        out[d] = part
        acc += part
    return out


def compute(trip: Trip, revenue: bool | None = None) -> Result:
    res = Result()
    day = pay_day(trip)
    customer_id = trip.order.customer_id
    size = _size_group(trip)
    n = max(len(trip.trip_containers), 1)
    km, res.km_estimated = trip_km(trip)
    res.km = km
    wt = trip_weight_kg(trip)
    scope = cfg.get("pay.scope")

    # Doanh thu (giá bán cho khách) – luôn theo cả chuyến
    if cfg.get("revenue.enabled") if revenue is None else revenue:
        f, t = _trip_route(trip)
        r = match_rate("REVENUE", "TRIP", trip.order.kind, size, f, t, _area(t), customer_id, day, km is not None,
                       km, wt)
        if r:
            res.revenue, _ = _amount(r, n, km, wt)
        else:
            res.revenue_missing = True

    if trip.partner_id:  # chuyến thuê ngoài không trả lương tài xế
        return res

    if trip.pay_override is not None:
        for d, amt in _split(trip, Decimal(trip.pay_override)).items():
            res.lines.append(Line(d, "OVERRIDE", f"Tiền chuyến đặt tay: {trip.pay_override_reason or ''}"[:255],
                                  amt))
    elif scope == "LEG":
        prev_loc = None
        for lg in _active_legs(trip):
            r = match_rate("PAY", "LEG", lg.leg_type, size, prev_loc, lg.location_id, _area(lg.location_id),
                           customer_id, day, km is not None, km, wt)
            label = LegType.LABELS.get(lg.leg_type, lg.leg_type)
            if r is None:
                res.missing.append(f"Chặng {lg.seq} ({label})")
            else:
                amt, qty = _amount(r, n, km, wt)
                res.lines.append(Line(lg.driver_id or trip.driver_id, "BASE", f"Chặng {lg.seq}: {label}", amt, qty,
                                      Decimal(r.price), r.id, leg_id=lg.id))
            prev_loc = lg.location_id
    else:
        f, t = _trip_route(trip)
        r = match_rate("PAY", "TRIP", trip.order.kind, size, f, t, _area(t), customer_id, day, km is not None,
                       km, wt)
        if r is None:
            res.missing.append("Cả chuyến")
        else:
            amt, qty = _amount(r, n, km, wt)
            for d, part in _split(trip, amt).items():
                res.lines.append(Line(d, "BASE", f"Tiền chuyến {trip.code}", part, qty, Decimal(r.price), r.id))

    if cfg.get("pay.surcharge_enabled"):
        _surcharges(trip, day, res)
    return res


def _in_window(t: time, start: str, end: str) -> bool:
    s, e = time.fromisoformat(start), time.fromisoformat(end)
    return (s <= t < e) if s < e else (t >= s or t < e)


def _surcharges(trip: Trip, day: date, res: Result):
    rules = db.session.scalars(select(SurchargeRule).where(
        SurchargeRule.active.is_(True), SurchargeRule.valid_from <= day,
        or_(SurchargeRule.valid_to.is_(None), SurchargeRule.valid_to > day))).all()
    legs = _active_legs(trip)
    for rule in rules:
        amt = Decimal(rule.amount)
        if rule.kind == SurchargeKind.WAIT:
            for lg in legs:
                w = lg.wait_minutes
                if w is not None and w > (rule.threshold_minutes or 0):
                    blocks = math.ceil((w - rule.threshold_minutes) / max(rule.block_minutes or 60, 1))
                    res.lines.append(Line(lg.driver_id or trip.driver_id, "SURCHARGE",
                                          f"{rule.name}: chặng {lg.seq} chờ {w} phút", amt * blocks, blocks, amt,
                                          surcharge_rule_id=rule.id, leg_id=lg.id))
        elif rule.kind == SurchargeKind.NIGHT:
            stamps = [x for lg in legs for x in (lg.arrived_at, lg.done_at) if x]
            if any(_in_window(x.astimezone(BUSINESS_TZ).time(), rule.start_time, rule.end_time) for x in stamps):
                res.lines.append(Line(trip.driver_id, "SURCHARGE", rule.name, amt, 1, amt,
                                      surcharge_rule_id=rule.id))
        elif rule.kind == SurchargeKind.HEAVY:
            heavy = [c for c in trip.containers if c.weight_kg and c.weight_kg >= (rule.min_weight_kg or 0)]
            if heavy:
                res.lines.append(Line(trip.driver_id, "SURCHARGE", f"{rule.name}: {len(heavy)} cont",
                                      amt * len(heavy), len(heavy), amt, surcharge_rule_id=rule.id))
        elif rule.kind == SurchargeKind.SUNDAY and day.weekday() == 6:
            res.lines.append(Line(trip.driver_id, "SURCHARGE", rule.name, amt, 1, amt, surcharge_rule_id=rule.id))
    res.lines = [x for x in res.lines if x.driver_id]
