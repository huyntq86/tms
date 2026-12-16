"""Cổng báo giá: khách gửi yêu cầu (điểm đi, điểm đến, container) -> tự tính tuyến đường ngắn nhất và đề xuất giá bán
theo bảng giá bán (giá chuyến loại "Bán cho khách") hoặc giá theo km trong Cấu hình -> nhân viên định giá -> người có
quyền duyệt -> khách xem giá qua đường dẫn riêng, đồng ý / không đồng ý -> tạo lệnh điều độ."""

from __future__ import annotations

import json
import math
import re
import secrets
import urllib.parse
import urllib.request
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from flask import current_app
from sqlalchemy import func, select

from ..common.audit import audit
from ..common.errors import Conflict, Forbidden, NotFound, Unprocessable
from ..common.rbac import P, has_perm, require_perm
from ..common.timeutil import business_date, utcnow
from ..extensions import db
from ..models import Customer, Location, LocKind, OrderKind, QuoteRequest, QuoteStatus, Role, User
from . import notify_service as ns
from . import settings_service as cfg

ROAD_FACTOR = 1.3  # đường bộ dài hơn đường chim bay khoảng 30% (dùng khi không tính được tuyến)
MAX_PER_HOUR_PER_IP = 6
SIZE_TYPES = ("20DC", "20RF", "20OT", "20FR", "40DC", "40HC", "40RF", "40OT", "40FR", "45HC")


# ------------------------------------------------------------------ bản đồ: tìm địa chỉ, tuyến đường

def _http_json(url: str, timeout: int = 12):
    req = urllib.request.Request(url, headers={"User-Agent": current_app.config.get("MAP_USER_AGENT") or "TMS",
                                               "Accept-Language": "vi"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - địa chỉ cố định trong cấu hình
        return json.loads(resp.read())


_GEO_CACHE: dict[str, list] = {}


def geocode(q: str, limit: int = 6, public: bool = True) -> list[dict]:
    """Gợi ý địa chỉ: cảng / depot có sẵn trong danh mục trước (nội bộ: mọi địa điểm), rồi địa chỉ trên bản đồ.
    Khách bên ngoài không thấy kho của khách hàng khác."""
    q = (q or "").strip()[:150]
    if len(q) < 3:
        return []
    out = []
    like = f"%{q}%"
    stmt = select(Location).where(
        Location.active.is_(True), Location.lat.isnot(None),
        (Location.name.ilike(like)) | (Location.address.ilike(like)) | (Location.code.ilike(like)))
    if public:
        stmt = stmt.where(Location.kind.in_((LocKind.PORT, LocKind.DEPOT)))
    for loc in db.session.scalars(stmt.limit(4)):
        out.append({"label": loc.name + (f" – {loc.address}" if loc.address else ""), "lat": loc.lat,
                    "lng": loc.lng, "location_id": loc.id, "known": True})
    base = current_app.config.get("GEOCODE_URL")
    if base:
        key = q.lower()
        if key not in _GEO_CACHE:
            url = f"{base.rstrip('/')}/search?" + urllib.parse.urlencode(
                {"q": q, "format": "jsonv2", "countrycodes": "vn", "limit": limit, "addressdetails": 0})
            try:
                _GEO_CACHE[key] = [{"label": r.get("display_name"), "lat": float(r["lat"]), "lng": float(r["lon"])}
                                   for r in _http_json(url)[:limit]]
                if len(_GEO_CACHE) > 2000:
                    _GEO_CACHE.pop(next(iter(_GEO_CACHE)))
            except Exception as e:  # noqa: BLE001
                current_app.logger.warning("geocode_failed", extra={"error": str(e)[:200]})
        out.extend(_GEO_CACHE.get(key, []))
    return out[:limit + 2]


def geocode_missing(limit: int = 12) -> tuple[int, int]:
    """Tìm tọa độ cho cảng / depot / kho chưa có (tra tên + địa chỉ trên OpenStreetMap, 1 lần / giây theo quy định
    Nominatim). Trả về (tìm được, đã thử)."""
    import time as _t

    base = current_app.config.get("GEOCODE_URL")
    if not base:
        return 0, 0
    locs = db.session.scalars(select(Location).where(Location.active.is_(True), Location.lat.is_(None))
                              .order_by(func.random()).limit(limit)).all()
    found = 0
    for i, loc in enumerate(locs):
        if i:
            _t.sleep(1.1)
        hit = None
        for q in (f"{loc.name}, {loc.address}" if loc.address else loc.name, loc.name):
            url = f"{base.rstrip('/')}/search?" + urllib.parse.urlencode(
                {"q": q, "format": "jsonv2", "countrycodes": "vn", "limit": 1})
            try:
                res = _http_json(url)
            except Exception as e:  # noqa: BLE001
                current_app.logger.warning("geocode_failed", extra={"error": str(e)[:200]})
                res = []
            if res:
                hit = res[0]
                break
            _t.sleep(1.1)
        if hit:
            loc.lat, loc.lng = round(float(hit["lat"]), 6), round(float(hit["lon"]), 6)
            found += 1
    db.session.commit()
    return found, len(locs)


def _haversine_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lng1, lat2, lng2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(h))


def _thin(points: list, max_points: int = 400) -> list:
    if len(points) <= max_points:
        return points
    step = len(points) / max_points
    out = [points[int(i * step)] for i in range(max_points)]
    out.append(points[-1])
    return out


def route(a: tuple[float, float], b: tuple[float, float]) -> dict:
    """Tuyến đường bộ tối ưu (ngắn nhất trong các phương án) giữa 2 điểm. Không gọi được máy chủ tuyến đường thì
    ước tính = đường chim bay × 1,3 (đánh dấu ước tính để nhân viên kiểm tra)."""
    base = current_app.config.get("ROUTING_URL")
    if base:
        url = (f"{base.rstrip('/')}/route/v1/driving/{a[1]:.6f},{a[0]:.6f};{b[1]:.6f},{b[0]:.6f}"
               "?alternatives=3&overview=full&geometries=geojson&steps=false")
        try:
            data = _http_json(url, timeout=15)
            routes = data.get("routes") or []
            if data.get("code") == "Ok" and routes:
                best = min(routes, key=lambda r: r["distance"])  # tối ưu = quãng đường ngắn nhất
                fastest = min(routes, key=lambda r: r["duration"])
                coords = [[round(p[1], 5), round(p[0], 5)] for p in best["geometry"]["coordinates"]]
                return {"km": round(best["distance"] / 1000, 1), "minutes": int(round(best["duration"] / 60)),
                        "source": "osrm", "geometry": _thin(coords), "alternatives": len(routes),
                        "fastest_km": round(fastest["distance"] / 1000, 1),
                        "fastest_minutes": int(round(fastest["duration"] / 60))}
        except Exception as e:  # noqa: BLE001
            current_app.logger.warning("route_failed", extra={"error": str(e)[:200]})
    km = round(_haversine_km(a, b) * ROAD_FACTOR, 1)
    return {"km": km, "minutes": int(round(km / 40 * 60)), "source": "estimate", "geometry": [list(a), list(b)],
            "alternatives": 0}


def nearest_location(lat: float | None, lng: float | None) -> Location | None:
    """Địa điểm có sẵn trong danh mục nằm sát điểm khách chọn (trong bán kính địa điểm, tối thiểu 1,5 km)."""
    if lat is None or lng is None:
        return None
    best, best_d = None, None
    for loc in db.session.scalars(select(Location).where(Location.active.is_(True), Location.lat.isnot(None))):
        d = _haversine_km((lat, lng), (loc.lat, loc.lng)) * 1000
        if d <= max(loc.radius_m or 0, 1500) and (best_d is None or d < best_d):
            best, best_d = loc, d
    return best


# ------------------------------------------------------------------ đề xuất giá

def _round(v: Decimal) -> Decimal:
    step = Decimal(str(cfg.get("quote.round_to") or 0))
    if step <= 0:
        return v.quantize(Decimal(1))
    return ((v / step).quantize(Decimal(1), rounding=ROUND_HALF_UP) * step).quantize(Decimal(1))


def suggest(q: QuoteRequest) -> tuple[Decimal | None, list[dict]]:
    """Giá đề xuất: mỗi dòng container lấy đơn giá bán cụ thể nhất (khách > tuyến > vùng > km > đồng giá) như
    khi tính doanh thu chuyến; không có thì dùng giá theo km trong Cấu hình."""
    from .pay_engine import _amount, match_rate

    km = q.km_for_price if q.km_for_price is not None else q.route_km
    area = q.dest_location.area_id if q.dest_location else None
    day = q.pickup_date or business_date()
    total, lines, missing = Decimal(0), [], False
    for c in q.containers or []:
        size = str(c.get("size_type") or "")[:2]
        qty = max(int(c.get("qty") or 1), 1)
        r = match_rate("REVENUE", "TRIP", q.kind, size or None, q.origin_location_id, q.dest_location_id, area,
                       q.customer_id, day, km is not None, km, q.weight_kg)
        if r is not None:
            amt, _ = _amount(r, qty, km, q.weight_kg)
            how = {"ROUTE": "giá tuyến", "ZONE": "giá vùng", "KM": "giá theo km", "FLAT": "đồng giá"}.get(r.basis, "")
            lines.append({"size_type": c.get("size_type"), "qty": qty, "amount": str(_round(amt)),
                          "how": f"Bảng giá bán ({how}{', riêng khách' if r.customer_id else ''})"})
            total += _round(amt)
            continue
        per_km = Decimal(str(cfg.get("quote.price_per_km_20" if size == "20" else "quote.price_per_km_40") or 0))
        if per_km > 0 and km:
            unit = max(per_km * Decimal(str(km)), Decimal(str(cfg.get("quote.min_price") or 0)))
            amt = _round(unit * qty)
            lines.append({"size_type": c.get("size_type"), "qty": qty, "amount": str(amt),
                          "how": f"{km:g} km × {int(per_km):,} đ/km".replace(",", ".")})
            total += amt
        else:
            missing = True
            lines.append({"size_type": c.get("size_type"), "qty": qty, "amount": None,
                          "how": "Chưa có bảng giá bán cho tuyến này – nhập giá tay"})
    return (None if missing or not lines else total), lines


# ------------------------------------------------------------------ khách gửi yêu cầu

def _code() -> str:
    d = business_date()
    prefix = f"BG{d:%y%m}"
    n = db.session.scalar(select(func.count(QuoteRequest.id)).where(QuoteRequest.code.like(prefix + "%"))) or 0
    return f"{prefix}{n + 1:04d}"


def _coord(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _containers(raw) -> list[dict]:
    out = []
    for c in raw or []:
        st = str(c.get("size_type") or "").upper()
        try:
            qty = int(c.get("qty") or 0)
        except (TypeError, ValueError):
            qty = 0
        if st in SIZE_TYPES and 0 < qty <= 200:
            out.append({"size_type": st, "qty": qty})
    return out


def create(data: dict, ip: str | None = None, user: User | None = None) -> QuoteRequest:
    """Khách (hoặc nhân viên nhập thay khách) gửi yêu cầu báo giá; hệ thống tính tuyến và đề xuất giá ngay."""
    if user is None:
        if not cfg.get("quote.public_enabled"):
            raise Forbidden("Công ty tạm ngừng nhận yêu cầu báo giá trực tuyến, vui lòng gọi điện")
        since = utcnow() - timedelta(hours=1)
        if ip and (db.session.scalar(select(func.count(QuoteRequest.id)).where(
                QuoteRequest.ip == ip, QuoteRequest.created_at >= since)) or 0) >= MAX_PER_HOUR_PER_IP:
            raise Unprocessable("Bạn đã gửi nhiều yêu cầu trong 1 giờ, vui lòng thử lại sau hoặc gọi điện",
                                code="TOO_MANY")
    errs = {}
    name = (data.get("contact_name") or "").strip()
    phone = re.sub(r"[^\d+]", "", data.get("phone") or "")
    if not name:
        errs["contact_name"] = ["Bắt buộc"]
    if not re.fullmatch(r"\+?\d{9,12}", phone):
        errs["phone"] = ["Số điện thoại chưa đúng"]
    o_text, d_text = (data.get("origin_text") or "").strip(), (data.get("dest_text") or "").strip()
    olat, olng = _coord(data.get("origin_lat")), _coord(data.get("origin_lng"))
    dlat, dlng = _coord(data.get("dest_lat")), _coord(data.get("dest_lng"))
    if not o_text or olat is None or olng is None:
        errs["origin_text"] = ["Chọn điểm lấy hàng trên gợi ý hoặc trên bản đồ"]
    if not d_text or dlat is None or dlng is None:
        errs["dest_text"] = ["Chọn điểm giao hàng trên gợi ý hoặc trên bản đồ"]
    conts = _containers(data.get("containers"))
    if not conts:
        errs["containers"] = ["Chọn loại và số lượng container"]
    kind = data.get("kind") if data.get("kind") in (OrderKind.EXPORT, OrderKind.IMPORT, OrderKind.DOMESTIC) \
        else OrderKind.DOMESTIC
    if errs:
        raise Unprocessable("Thông tin chưa đủ: " + ", ".join({
            "contact_name": "người liên hệ", "phone": "số điện thoại", "origin_text": "điểm lấy hàng",
            "dest_text": "điểm giao hàng", "containers": "container"}[k] for k in errs), field_errors=errs)
    pickup = None
    if data.get("pickup_date"):
        try:
            pickup = date.fromisoformat(str(data["pickup_date"])[:10])
        except ValueError:
            pickup = None
    q = QuoteRequest(code=_code(), token=secrets.token_urlsafe(24), status=QuoteStatus.SUBMITTED,
                     contact_name=name[:120], phone=phone, email=(data.get("email") or "").strip()[:120] or None,
                     company_name=(data.get("company_name") or "").strip()[:200] or None, kind=kind,
                     containers=conts, pickup_date=pickup, note=(data.get("note") or "").strip()[:2000] or None,
                     origin_text=o_text[:255], origin_lat=olat, origin_lng=olng, dest_text=d_text[:255],
                     dest_lat=dlat, dest_lng=dlng, ip=ip, source="STAFF" if user else "PORTAL")
    try:
        q.weight_kg = int(data["weight_kg"]) if data.get("weight_kg") else None
    except (TypeError, ValueError):
        q.weight_kg = None
    o_loc = db.session.get(Location, int(data["origin_location_id"])) if str(
        data.get("origin_location_id") or "").isdigit() else None
    d_loc = db.session.get(Location, int(data["dest_location_id"])) if str(
        data.get("dest_location_id") or "").isdigit() else None
    q.origin_location = o_loc or nearest_location(olat, olng)
    q.dest_location = d_loc or nearest_location(dlat, dlng)
    if user is not None and str(data.get("customer_id") or "").isdigit():
        q.customer_id = int(data["customer_id"])
    elif q.company_name:  # khách cũ: khớp theo tên công ty
        c = db.session.scalar(select(Customer).where(func.lower(Customer.name) == q.company_name.lower()))
        q.customer_id = c.id if c else None
    r = route((olat, olng), (dlat, dlng))
    q.route_km, q.route_minutes, q.route_source, q.route_geometry = r["km"], r["minutes"], r["source"], r["geometry"]
    q.km_for_price = q.route_km
    db.session.add(q)
    db.session.flush()
    q.suggested_price, q.suggest_detail = suggest(q)
    audit("quote.create", "quote", q.id, actor_id=user.id if user else None,
          after={"code": q.code, "km": q.route_km, "suggested": str(q.suggested_price or "")})
    ns.notify(ns.users_with(P.QUOTE_MANAGE), "quote.new",
              f"Yêu cầu báo giá mới {q.code}: {q.company_name or q.contact_name}",
              f"{q.origin_text} → {q.dest_text} · {q.route_km:g} km", link=f"/admin/quotes/{q.id}")
    db.session.commit()
    return q


# ------------------------------------------------------------------ nội bộ: định giá, duyệt

def get(qid: int) -> QuoteRequest:
    q = db.session.get(QuoteRequest, qid)
    if not q:
        raise NotFound("Không tìm thấy yêu cầu báo giá")
    return q


def reprice(user: User, qid: int, km: float | None) -> QuoteRequest:
    """Tính lại giá đề xuất với quãng đường tính giá mới (vd cộng chặng trả rỗng)."""
    require_perm(user, P.QUOTE_MANAGE)
    q = get(qid)
    if q.status not in (QuoteStatus.SUBMITTED, QuoteStatus.PENDING):
        raise Conflict("Báo giá đã duyệt, không tính lại được", code="INVALID_STATE")
    if km is not None:
        if km <= 0 or km > 5000:
            raise Unprocessable("Quãng đường không hợp lệ", field_errors={"km_for_price": ["Không hợp lệ"]})
        q.km_for_price = km
    q.suggested_price, q.suggest_detail = suggest(q)
    db.session.commit()
    return q


def set_price(user: User, qid: int, price: Decimal, note: str | None, km: float | None = None,
              customer_id: int | None = None) -> QuoteRequest:
    """Nhân viên chốt giá đề xuất gửi duyệt."""
    require_perm(user, P.QUOTE_MANAGE)
    q = get(qid)
    if q.status not in (QuoteStatus.SUBMITTED, QuoteStatus.PENDING):
        raise Conflict("Báo giá không ở trạng thái định giá", code="INVALID_STATE")
    if price is None or price <= 0:
        raise Unprocessable("Nhập giá báo khách", field_errors={"price": ["Bắt buộc"]})
    if km is not None and km > 0:
        q.km_for_price = km
    if customer_id is not None:
        q.customer_id = customer_id or None
    q.price, q.price_note = price, (note or "").strip() or None
    q.priced_by, q.priced_at, q.status, q.reason = user.id, utcnow(), QuoteStatus.PENDING, None
    audit("quote.price", "quote", q.id, after={"price": str(price)})
    ns.notify([u for u in ns.users_with(P.QUOTE_APPROVE) if u != user.id], "quote.pending",
              f"Báo giá {q.code} chờ duyệt: {int(price):,} đ".replace(",", "."),
              f"{q.company_name or q.contact_name} · {q.origin_text} → {q.dest_text}", link=f"/admin/quotes/{q.id}")
    db.session.commit()
    return q


def approve(user: User, qid: int) -> QuoteRequest:
    """Duyệt giá: khách xem được giá qua đường dẫn riêng. Người định giá không tự duyệt (trừ quản trị)."""
    require_perm(user, P.QUOTE_APPROVE)
    q = get(qid)
    if q.status != QuoteStatus.PENDING:
        raise Conflict("Báo giá chưa được định giá hoặc đã duyệt", code="INVALID_STATE")
    if q.priced_by == user.id and user.role != Role.ADMIN:
        raise Forbidden("Người định giá không tự duyệt báo giá của mình")
    q.status, q.approved_by, q.approved_at = QuoteStatus.APPROVED, user.id, utcnow()
    q.valid_until = business_date() + timedelta(days=int(cfg.get("quote.valid_days") or 7))
    audit("quote.approve", "quote", q.id, after={"price": str(q.price)})
    if q.priced_by and q.priced_by != user.id:
        ns.notify([q.priced_by], "quote.approved", f"Báo giá {q.code} đã duyệt – gửi đường dẫn cho khách",
                  link=f"/admin/quotes/{q.id}")
    db.session.commit()
    return q


def send_back(user: User, qid: int, reason: str) -> QuoteRequest:
    """Người duyệt trả lại để định giá lại."""
    require_perm(user, P.QUOTE_APPROVE)
    q = get(qid)
    if q.status != QuoteStatus.PENDING:
        raise Conflict("Chỉ trả lại báo giá đang chờ duyệt", code="INVALID_STATE")
    if not (reason or "").strip():
        raise Unprocessable("Nhập lý do trả lại", field_errors={"reason": ["Bắt buộc"]})
    q.status, q.reason = QuoteStatus.SUBMITTED, reason.strip()[:255]
    audit("quote.send_back", "quote", q.id, after={"reason": q.reason})
    if q.priced_by:
        ns.notify([q.priced_by], "quote.returned", f"Báo giá {q.code} bị trả lại: {q.reason}",
                  link=f"/admin/quotes/{q.id}")
    db.session.commit()
    return q


def reject(user: User, qid: int, reason: str) -> QuoteRequest:
    """Công ty không nhận vận chuyển yêu cầu này (khách thấy lời nhắn)."""
    if not (has_perm(user, P.QUOTE_MANAGE) or has_perm(user, P.QUOTE_APPROVE)):
        raise Forbidden("Không có quyền")
    q = get(qid)
    if q.status not in (QuoteStatus.SUBMITTED, QuoteStatus.PENDING, QuoteStatus.APPROVED):
        raise Conflict("Không đổi được trạng thái báo giá này", code="INVALID_STATE")
    if not (reason or "").strip():
        raise Unprocessable("Nhập lời nhắn gửi khách", field_errors={"reason": ["Bắt buộc"]})
    q.status, q.reason = QuoteStatus.REJECTED, reason.strip()[:255]
    audit("quote.reject", "quote", q.id, after={"reason": q.reason})
    db.session.commit()
    return q


def mark_ordered(user: User, qid: int, order_id: int) -> None:
    q = get(qid)
    if q.status != QuoteStatus.ACCEPTED:
        return
    q.status, q.order_id = QuoteStatus.ORDERED, order_id
    audit("quote.order", "quote", q.id, actor_id=user.id, after={"order_id": order_id})


# ------------------------------------------------------------------ khách xem / phản hồi

def by_token(token: str) -> QuoteRequest:
    q = db.session.scalar(select(QuoteRequest).where(QuoteRequest.token == token)) if token else None
    if not q:
        raise NotFound("Không tìm thấy báo giá – kiểm tra lại đường dẫn")
    if q.status == QuoteStatus.APPROVED and q.valid_until and q.valid_until < business_date():
        q.reason = q.reason or "Báo giá đã hết hiệu lực"
    return q


def respond(token: str, accept: bool, note: str | None = None) -> QuoteRequest:
    q = by_token(token)
    if q.status != QuoteStatus.APPROVED:
        raise Conflict("Báo giá chưa có giá hoặc đã được phản hồi", code="INVALID_STATE")
    if q.valid_until and q.valid_until < business_date():
        raise Conflict("Báo giá đã hết hiệu lực, vui lòng gửi yêu cầu mới hoặc gọi điện", code="EXPIRED")
    q.status = QuoteStatus.ACCEPTED if accept else QuoteStatus.DECLINED
    q.customer_reply, q.replied_at = (note or "").strip()[:255] or None, utcnow()
    audit("quote.reply", "quote", q.id, after={"accept": accept})
    who = [u for u in {q.priced_by, q.approved_by} if u] or ns.users_with(P.QUOTE_MANAGE)
    ns.notify(who, "quote.reply", f"Khách {'ĐỒNG Ý' if accept else 'không đồng ý'} báo giá {q.code}",
              (q.customer_reply or "") + (" – tạo lệnh điều độ" if accept else ""), link=f"/admin/quotes/{q.id}")
    db.session.commit()
    return q
