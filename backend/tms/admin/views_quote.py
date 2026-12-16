"""Kinh doanh: yêu cầu báo giá của khách – định giá, duyệt, gửi khách, tạo lệnh điều độ."""

from flask import flash, g, redirect, render_template, request, url_for
from sqlalchemy import or_, select

from ..common.rbac import P, has_perm
from ..extensions import db
from ..models import Customer, OrderKind, QuoteRequest, QuoteStatus, User
from ..services import quote_service as qs
from ..services import settings_service as cfg
from . import bp
from .support import f_decimal, f_int, f_str, page, paged


@bp.route("/quotes")
@page(P.QUOTE_MANAGE, P.QUOTE_APPROVE)
def quotes():
    stmt = select(QuoteRequest).order_by(QuoteRequest.id.desc())
    st = request.args.get("status")
    if st == "open":
        stmt = stmt.where(QuoteRequest.status.in_(QuoteStatus.OPEN))
    elif st:
        stmt = stmt.where(QuoteRequest.status == st)
    if q := (request.args.get("q") or "").strip():
        like = f"%{q}%"
        stmt = stmt.where(or_(QuoteRequest.code.ilike(like), QuoteRequest.company_name.ilike(like),
                              QuoteRequest.contact_name.ilike(like), QuoteRequest.phone.ilike(like),
                              QuoteRequest.origin_text.ilike(like), QuoteRequest.dest_text.ilike(like)))
    counts = dict(db.session.execute(select(QuoteRequest.status, db.func.count()).group_by(QuoteRequest.status)).all())
    return render_template("admin/quotes.html", data=paged(stmt), S=QuoteStatus, OrderKind=OrderKind, counts=counts,
                           portal_url=url_for("portal.quote_form", _external=True),
                           public_on=bool(cfg.get("quote.public_enabled")))


@bp.route("/quotes/<int:qid>", methods=["GET", "POST"])
@page(P.QUOTE_MANAGE, P.QUOTE_APPROVE)
def quote_detail(qid):
    if request.method == "POST":
        act = request.form.get("action")
        if act == "reprice":
            km = f_str("km_for_price")
            qs.reprice(g.user, qid, float(km.replace(",", ".")) if km else None)
            flash("Đã tính lại giá đề xuất", "success")
        elif act == "price":
            km = f_str("km_for_price")
            qs.set_price(g.user, qid, f_decimal("price", True), f_str("price_note"),
                         km=float(km.replace(",", ".")) if km else None,
                         customer_id=f_int("customer_id") if "customer_id" in request.form else None)
            flash("Đã gửi giá chờ duyệt", "success")
        elif act == "approve":
            qs.approve(g.user, qid)
            flash("Đã duyệt giá – gửi đường dẫn báo giá cho khách", "success")
        elif act == "send_back":
            qs.send_back(g.user, qid, request.form.get("reason", ""))
            flash("Đã trả lại để định giá lại", "success")
        elif act == "reject":
            qs.reject(g.user, qid, request.form.get("reason", ""))
            flash("Đã báo khách không nhận vận chuyển", "success")
        return redirect(url_for("admin.quote_detail", qid=qid))
    q = qs.get(qid)
    users = {u.id: u for u in db.session.scalars(select(User).where(User.id.in_(
        [x for x in (q.priced_by, q.approved_by) if x])))} if (q.priced_by or q.approved_by) else {}
    return render_template(
        "admin/quote_detail.html", q=q, S=QuoteStatus, OrderKind=OrderKind, users=users,
        link=url_for("portal.quote_view", token=q.token, _external=True),
        can_price=has_perm(g.user, P.QUOTE_MANAGE), can_approve=has_perm(g.user, P.QUOTE_APPROVE),
        can_order=has_perm(g.user, P.DISPATCH),
        customers=db.session.scalars(select(Customer).where(Customer.active.is_(True)).order_by(Customer.name)).all())
