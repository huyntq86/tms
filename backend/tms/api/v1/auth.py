from flask import g, jsonify, request
from pydantic import BaseModel, Field

from ...common.http import parse_body
from ...common.rbac import api_auth, current_user
from ...common.serializers import driver_out, user_out
from ...common.timeutil import business_date
from ...extensions import db
from ...models import Driver
from ...services import auth_service, fleet_service
from . import bp


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)
    tax_code: str | None = Field(default=None, max_length=20)


class RefreshIn(BaseModel):
    refresh_token: str = Field(min_length=10, max_length=200)


class ChangePasswordIn(BaseModel):
    old_password: str
    new_password: str = Field(min_length=8, max_length=128)


@bp.post("/auth/login")
def login():
    body = parse_body(LoginIn)
    # App gửi kèm MST công ty: phải khớp công ty của đường dẫn đang gọi, không cho đăng nhập chéo công ty
    from flask import current_app

    tenant = current_app.config.get("TENANT_CODE")
    if body.tax_code is not None and tenant:
        given = "".join(ch for ch in body.tax_code if ch.isdigit() or ch == "-")
        if given != tenant:
            from ...common.errors import Unauthorized

            raise Unauthorized("Tài khoản không thuộc công ty có mã số thuế này", code="TENANT_MISMATCH")
    return jsonify(auth_service.login(body.username, body.password, request.headers.get("User-Agent")))


@bp.post("/auth/refresh")
def refresh():
    body = parse_body(RefreshIn)
    return jsonify(auth_service.refresh(body.refresh_token))


@bp.post("/auth/logout")
@api_auth()
def logout():
    auth_service.logout(g.session_sid)
    return "", 204


@bp.get("/auth/me")
@api_auth()
def me():
    return jsonify(user_out(current_user()))


@bp.post("/auth/change-password")
@api_auth()
def change_password():
    body = parse_body(ChangePasswordIn)
    auth_service.change_password(current_user(), body.old_password, body.new_password)
    return "", 204


@bp.get("/drivers/me")
@api_auth()
def driver_me():
    user = current_user()
    d = db.session.query(Driver).filter_by(user_id=user.id).one_or_none()
    if d is None:
        return jsonify({"driver": None})
    v = fleet_service.default_vehicle(d.id, business_date())
    out = driver_out(d)
    out["default_vehicle"] = {"id": v.id, "license_plate": v.license_plate} if v else None
    return jsonify({"driver": out})


# ------------------------------------------------------------------ thông báo đẩy (Firebase)

class PushTokenIn(BaseModel):
    token: str = Field(min_length=20, max_length=512)
    platform: str = Field(default="android", max_length=16)
    app_version: str | None = Field(default=None, max_length=32)


@bp.post("/me/push-token")
@api_auth()
def register_push_token():
    """App báo mã thiết bị Firebase sau khi đăng nhập / khi Firebase cấp mã mới."""
    from ...services import push_service

    b = parse_body(PushTokenIn)
    push_service.register(current_user().id, b.token, b.platform, b.app_version)
    return jsonify({"ok": True, "push_enabled": push_service.configured()})


@bp.delete("/me/push-token")
@api_auth()
def unregister_push_token():
    """Đăng xuất: ngừng gửi thông báo về máy này."""
    from ...services import push_service

    token = ((request.get_json(silent=True) or {}).get("token") or request.args.get("token") or "").strip()
    if token:
        push_service.unregister(token, current_user().id)
    return "", 204
