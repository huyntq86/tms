"""Cổng tài xế trên web: dùng chung API của app di động (cùng luồng dữ liệu), để khách hàng thử nghiệm không cần cài app."""

from flask import g, jsonify, render_template, session

from ..common.rbac import P, has_perm
from ..common.security import create_access_token
from . import bp
from .support import page


@bp.get("/driver")
@page(P.ATT_OWN)
def driver_portal():
    return render_template("admin/driver_portal.html")


@bp.post("/driver/token")
@page(P.ATT_OWN)
def driver_token():
    """Vé truy cập API ngắn hạn gắn với phiên web hiện tại (đăng xuất web là vé hết hiệu lực)."""
    token, ttl = create_access_token(g.user.id, g.user.role, session["sid"])
    return jsonify({"access_token": token, "expires_in": ttl, "can_track": has_perm(g.user, P.ATT_OWN)})
