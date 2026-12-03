"""DAPMS - Hệ thống chấm công & tiền công tài xế container."""

import os

from flask import Flask, jsonify
from sqlalchemy import text

from .config import CONFIGS
from .extensions import db, migrate


def create_app(env: str | None = None, overrides: dict | None = None) -> Flask:
    env = env or os.getenv("APP_ENV", "dev")
    app = Flask(__name__)
    app.config.from_object(CONFIGS[env])
    if overrides:
        app.config.update(overrides)
    app.json.ensure_ascii = False
    _auto_secure_cookie(app)
    _module_guard(app)
    if env == "prod":
        from werkzeug.middleware.proxy_fix import ProxyFix

        # Chạy sau Nginx: lấy đúng scheme/host/IP client
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    if env == "prod" and app.config["SECRET_KEY"].startswith("dev-"):
        raise RuntimeError("SECRET_KEY chưa được cấu hình cho production")

    from . import models  # noqa: F401  (đăng ký metadata)

    db.init_app(app)
    migrate.init_app(app, db, directory=os.path.join(os.path.dirname(__file__), "..", "migrations"))

    from .common.errors import register_error_handlers
    from .common.observability import init_observability

    init_observability(app)
    register_error_handlers(app)

    from .api.v1 import bp as api_v1
    from .services import quota  # noqa: F401  (đăng ký kiểm tra hạn mức xe / romooc theo gói)

    app.register_blueprint(api_v1)

    from .admin import bp as admin_bp

    app.register_blueprint(admin_bp)

    from .cli import register_cli

    register_cli(app)

    @app.get("/health")
    def health():
        return jsonify({"status": "ok"})

    @app.get("/ready")
    def ready():
        try:
            db.session.execute(text("SELECT 1"))
            return jsonify({"status": "ready", "db": "ok"})
        except Exception:
            app.logger.exception("readiness_failed")
            return jsonify({"status": "not_ready", "db": "error"}), 503

    @app.get("/")
    def index():
        from flask import redirect, url_for

        return redirect(url_for("admin.dashboard"))

    @app.get("/<path:rest>")
    def app_style_link(rest):
        """Đường dẫn kiểu app ("/trips/6", "/orders/3"...) gõ tay / từ link cũ: chuyển sang trang web tương ứng."""
        from flask import abort, redirect, request
        from werkzeug.exceptions import HTTPException

        if rest.split("/", 1)[0] in ("api", "admin", "static", "health", "ready", "console"):
            abort(404)
        target = "/admin/" + rest
        try:
            endpoint, _ = app.url_map.bind("", script_name=request.script_root or "/").match(target, method="GET")
        except HTTPException:
            abort(404)
        if not endpoint.startswith("admin."):
            abort(404)
        qs = request.query_string.decode()
        return redirect((request.script_root or "") + target + (f"?{qs}" if qs else ""))

    return app


def _auto_secure_cookie(app: Flask) -> None:
    """SESSION_COOKIE_SECURE="auto": cookie phiên chỉ đặt cờ Secure khi trình duyệt vào bằng HTTPS.

    Vào bằng http://<IP nội bộ> thì trình duyệt mới lưu được cookie (nếu không sẽ lỗi CSRF khi đăng nhập)."""
    from flask import request
    from flask.sessions import SecureCookieSessionInterface

    class AutoSecure(SecureCookieSessionInterface):
        def get_cookie_secure(self, app_):
            v = app_.config.get("SESSION_COOKIE_SECURE")
            if v == "auto":
                return request.is_secure
            return bool(v)

    app.session_interface = AutoSecure()


def _module_guard(app: Flask) -> None:
    """Module công ty chưa được bật (console): trang web báo chưa kích hoạt, API trả 403 MODULE_DISABLED."""
    from flask import g, jsonify, render_template, request

    from .modules import MODULES, blocked_by

    @app.before_request
    def _check_module():
        m = blocked_by(request.path)
        if m is None:
            return None
        name = MODULES[m][0]
        if request.path.startswith("/api/"):
            return jsonify({"error": {"code": "MODULE_DISABLED", "field_errors": {},
                                      "message": f"Công ty chưa sử dụng chức năng: {name}",
                                      "request_id": getattr(g, "request_id", None)}}), 403
        return render_template("admin/module_off.html", module_name=name, module_desc=MODULES[m][1]), 403
