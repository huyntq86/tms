"""App di động dùng chung menu với trang web và mở trang web ngay trong app (đăng nhập sẵn)."""

from flask import current_app, jsonify, request, url_for
from itsdangerous import URLSafeTimedSerializer
from pydantic import BaseModel, Field

from ...common.errors import Forbidden
from ...common.http import parse_body
from ...common.rbac import api_auth, current_user, has_perm
from ...models import Role
from . import bp

TICKET_SALT = "app-web-sso"
TICKET_MAX_AGE = 60  # giây


def ticket_serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt=TICKET_SALT)


@bp.get("/me/menu")
@api_auth()
def my_menu():
    """Đúng menu trang web của người dùng (cùng thứ tự, cùng quyền), kèm đường dẫn trang web."""
    from ...admin.support import MENU

    user = current_user()
    if user.role == Role.DRIVER:
        return jsonify({"items": []})
    items, section = [], ""
    for label, ep, perms in MENU:
        if perms is not None and not any(has_perm(user, p) for p in perms):
            continue
        if ep is None:
            section = label.lstrip("— ").strip()
            continue
        items.append({"key": ep.split(".", 1)[1], "label": label, "section": section or "Chung",
                      "path": url_for(ep)})
    return jsonify({"items": items})


class TicketIn(BaseModel):
    next: str = Field(default="", max_length=500)
    browser: bool = False  # mở bằng trình duyệt ngoài (tải file, tải lên tệp): giữ giao diện web đầy đủ


@bp.post("/auth/web-ticket")
@api_auth()
def web_ticket():
    """Vé dùng một lần, sống 60 giây: app mở trang web đã đăng nhập sẵn bằng chính phiên của app."""
    from flask import g

    user = current_user()
    if user.role == Role.DRIVER:
        raise Forbidden("Tài xế dùng ứng dụng, không có trang quản trị web")
    body = parse_body(TicketIn)
    root = request.script_root
    # Chuẩn hóa về /admin/... của chính công ty này (app có thể gửi đường dẫn có hoặc không có /t/<MST>)
    nxt = body.next or ""
    i = nxt.find("/admin")
    nxt = root + nxt[i:] if i >= 0 and "://" not in nxt and "//" not in nxt[i:] else ""
    if not (nxt == root + "/admin" or nxt.startswith(root + "/admin/") or nxt.startswith(root + "/admin?")):
        nxt = url_for("admin.dashboard")
    t = ticket_serializer().dumps({"uid": user.id, "sid": g.session_sid})
    extra = {"browser": 1} if body.browser else {}
    return jsonify({"url": url_for("admin.sso", t=t, next=nxt, **extra), "expires_in": TICKET_MAX_AGE})
