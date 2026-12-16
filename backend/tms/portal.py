"""Cổng dịch vụ khách hàng (không cần đăng nhập): gửi yêu cầu báo giá, xem tuyến đường, xem giá đã duyệt và phản hồi."""

import secrets
import time
from collections import defaultdict, deque

from flask import Blueprint, abort, jsonify, render_template, request, session, url_for

from .common.errors import AppError
from .extensions import db
from .models import OrderKind, QuoteStatus
from .services import quote_service as qs
from .services import settings_service as cfg

bp = Blueprint("portal", __name__)

_HITS: dict[str, deque] = defaultdict(deque)


def _limit(bucket: str, n: int, seconds: int) -> None:
    """Giới hạn số lần gọi theo IP (chống gọi dồn dịch vụ bản đồ)."""
    key = f"{bucket}:{request.remote_addr}"
    now = time.monotonic()
    q = _HITS[key]
    while q and now - q[0] > seconds:
        q.popleft()
    if len(q) >= n:
        abort(429)
    q.append(now)
    if len(_HITS) > 5000:
        _HITS.pop(next(iter(_HITS)))


def _csrf() -> str:
    if "qcsrf" not in session:
        session["qcsrf"] = secrets.token_urlsafe(24)
    return session["qcsrf"]


def _check_csrf() -> None:
    token = request.headers.get("X-CSRF-Token") or ""
    if not token or not secrets.compare_digest(token, session.get("qcsrf", "")):
        abort(400)


def _err(e: AppError):
    db.session.rollback()
    return jsonify({"error": {"code": e.code, "message": e.message, "field_errors": e.field_errors}}), e.status


@bp.get("/bao-gia")
def quote_form():
    return render_template("portal/quote_form.html", csrf=_csrf(), enabled=bool(cfg.get("quote.public_enabled")),
                           sizes=qs.SIZE_TYPES, OrderKind=OrderKind)


@bp.get("/bao-gia/dia-chi")
def quote_geocode():
    _limit("geo", 40, 60)
    return jsonify({"items": qs.geocode(request.args.get("q", ""))})


@bp.post("/bao-gia/tuyen-duong")
def quote_route():
    _check_csrf()
    _limit("route", 20, 600)
    d = request.get_json(silent=True) or {}
    a = (qs._coord(d.get("origin_lat")), qs._coord(d.get("origin_lng")))
    b = (qs._coord(d.get("dest_lat")), qs._coord(d.get("dest_lng")))
    if None in a or None in b:
        return jsonify({"error": {"message": "Chọn đủ điểm lấy hàng và điểm giao hàng"}}), 422
    r = qs.route(a, b)
    return jsonify({k: r.get(k) for k in ("km", "minutes", "source", "geometry")})


@bp.post("/bao-gia")
def quote_submit():
    _check_csrf()
    _limit("submit", 10, 3600)
    try:
        q = qs.create(request.get_json(silent=True) or {}, ip=request.remote_addr)
    except AppError as e:
        return _err(e)
    return jsonify({"code": q.code, "url": url_for("portal.quote_view", token=q.token)}), 201


@bp.get("/bao-gia/<token>")
def quote_view(token):
    try:
        q = qs.by_token(token)
    except AppError:
        abort(404)
    show_price = q.status in (QuoteStatus.APPROVED, QuoteStatus.ACCEPTED, QuoteStatus.DECLINED, QuoteStatus.ORDERED)
    from .common.timeutil import business_date

    return render_template("portal/quote_view.html", q=q, csrf=_csrf(), show_price=show_price, S=QuoteStatus,
                           expired=bool(q.valid_until and q.valid_until < business_date()))


@bp.post("/bao-gia/<token>/phan-hoi")
def quote_reply(token):
    _check_csrf()
    _limit("reply", 10, 600)
    d = request.get_json(silent=True) or {}
    try:
        qs.respond(token, bool(d.get("accept")), d.get("note"))
    except AppError as e:
        return _err(e)
    return jsonify({"ok": True})
