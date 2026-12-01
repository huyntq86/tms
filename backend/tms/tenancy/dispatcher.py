"""WSGI định tuyến theo tenant.

  Host = tên miền riêng của một công ty (khai trong console) -> app của công ty đó, trang ở gốc "/" (/admin, /api/v1)

  /t/<MST>/...      -> app của công ty có MST đó (SCRIPT_NAME = /t/<MST>, nên url_for tự sinh đúng đường dẫn)
  /api/v1/... , /admin/...  (không tiền tố) -> công ty mặc định LEGACY_TENANT nếu có (giữ tương thích app cũ)
  còn lại           -> console (cổng đăng nhập chọn công ty, trang quản trị console, tra cứu MST)
"""

import html
import json
import os
import re

from . import registry, store
from .store import TenantStatus

_IP = re.compile(r"^[0-9.]+$|^\[?[0-9a-f:]+\]?$")
_PREFIX = re.compile(r"^/t/([0-9]{10}(?:-[0-9]{3})?)(/.*)?$")


def _page(start_response, status: str, title: str, message: str, json_api: bool):
    if json_api:
        body = json.dumps({"error": {"code": "TENANT_" + status.split()[0], "message": message,
                                     "field_errors": {}}}, ensure_ascii=False).encode()
        ctype = "application/json; charset=utf-8"
    else:
        body = (f"<!doctype html><html lang='vi'><meta charset='utf-8'><title>{html.escape(title)}</title>"
                "<body style='font-family:system-ui;max-width:560px;margin:80px auto;padding:0 20px'>"
                f"<h1>{html.escape(title)}</h1><p>{html.escape(message)}</p><p><a href='/'>‹ Về trang đăng nhập</a></p>"
                "</body></html>").encode()
        ctype = "text/html; charset=utf-8"
    start_response(status, [("Content-Type", ctype), ("Content-Length", str(len(body)))])
    return [body]


class TenantDispatcher:
    def __init__(self, console_app, legacy_code: str | None = None):
        self.console = console_app
        self.legacy = store.normalize_tax_code(legacy_code) if legacy_code else None

    def __call__(self, environ, start_response):
        path = environ.get("PATH_INFO", "") or "/"
        host = (environ.get("HTTP_HOST") or environ.get("SERVER_NAME") or "").split(":")[0].lower()
        dom_code = None
        if host and not _IP.match(host) and host not in ("localhost",):
            try:
                dom_code = store.lookup_domain(host)
            except Exception:  # noqa: BLE001 – console DB lỗi: coi như tên miền chung
                dom_code = None
        if dom_code:
            m = _PREFIX.match(path)
            if path.startswith("/api/v1/tenants/"):
                # App tài xế tra MST: luôn do console trả lời, kể cả khi gọi qua tên miền riêng của một công ty
                return self.console(environ, start_response)
            if m and m.group(1) != dom_code:
                # /t/<MST khác>/... (app tài xế dùng tên miền này làm máy chủ chung) -> định tuyến theo MST như thường
                return self._tenant(m.group(1), m.group(2) or "/", "/t/" + m.group(1), environ, start_response)
            if m:
                path = m.group(2) or "/"  # /t/<MST>/... trên tên miền riêng của chính công ty đó -> bỏ tiền tố
            return self._tenant(dom_code, path, "", environ, start_response, via_domain=True)
        m = _PREFIX.match(path)
        if m:
            code, rest = m.group(1), m.group(2) or "/"
            # Công ty đã có tên miền riêng: trang web chuyển sang tên miền đó (API giữ nguyên cho app tài xế)
            if not rest.startswith("/api/"):
                try:
                    info = store.lookup(code)
                except Exception:  # noqa: BLE001
                    info = None
                if info and info.get("domain") and info["status"] == TenantStatus.ACTIVE:
                    scheme = "https" if os.getenv("APP_ENV") == "prod" else environ.get("wsgi.url_scheme", "http")
                    qs = environ.get("QUERY_STRING")
                    loc = f"{scheme}://{info['domain']}{rest}" + (f"?{qs}" if qs else "")
                    start_response("302 Found", [("Location", loc), ("Content-Length", "0")])
                    return [b""]
            return self._tenant(code, rest, "/t/" + code, environ, start_response)
        if self.legacy and (path.startswith("/api/v1/") and not path.startswith("/api/v1/tenants")):
            return self._tenant(self.legacy, path, "", environ, start_response)
        if self.legacy and (path == "/admin" or path.startswith("/admin/")):
            # Web cũ -> chuyển sang đường dẫn có MST để cookie phiên tách theo công ty
            qs = environ.get("QUERY_STRING")
            loc = f"/t/{self.legacy}{path}" + (f"?{qs}" if qs else "")
            start_response("302 Found", [("Location", loc), ("Content-Length", "0")])
            return [b""]
        return self.console(environ, start_response)

    def _tenant(self, code, rest, script, environ, start_response, via_domain=False):
        json_api = rest.startswith("/api/")
        try:
            info = store.lookup(code)
        except Exception:  # noqa: BLE001 – console DB không truy cập được
            return _page(start_response, "503 Service Unavailable", "Hệ thống đang bảo trì",
                         "Không đọc được danh sách công ty, vui lòng thử lại sau.", json_api)
        if info is None:
            return _page(start_response, "404 Not Found", "Không tìm thấy công ty",
                         f"Mã số thuế {code} chưa được đăng ký trên hệ thống.", json_api)
        if info["status"] == TenantStatus.SUSPENDED:
            return _page(start_response, "403 Forbidden", "Công ty đang tạm khóa",
                         "Tài khoản công ty đang tạm khóa. Vui lòng liên hệ nhà cung cấp dịch vụ.", json_api)
        if info["status"] != TenantStatus.ACTIVE:
            return _page(start_response, "503 Service Unavailable", "Công ty đang khởi tạo",
                         "Dữ liệu công ty chưa sẵn sàng.", json_api)
        app = registry.get_app(info, via_domain)
        environ = dict(environ)
        environ["SCRIPT_NAME"] = environ.get("SCRIPT_NAME", "") + script
        environ["PATH_INFO"] = rest
        environ["dapms.tenant"] = code
        return app(environ, start_response)


def build_wsgi():
    """Ứng dụng WSGI cho gunicorn khi MULTI_TENANT=1."""
    from .console import create_console_app

    # Trang công khai (tên miền): chỉ cổng nhập MST + tra cứu MST. Console chạy ở tiến trình riêng (CONSOLE_ONLY=1)
    # gắn vào IP nội bộ; đặt CONSOLE_PUBLIC=1 nếu thật sự muốn mở console qua tên miền.
    console = create_console_app(console_enabled=os.getenv("CONSOLE_PUBLIC", "0") == "1")
    app = TenantDispatcher(console, os.getenv("LEGACY_TENANT_TAX_CODE"))
    if os.getenv("APP_ENV", "dev") == "prod":
        from werkzeug.middleware.proxy_fix import ProxyFix

        app = ProxyFix(app, x_for=1, x_proto=1, x_host=1)
    return console, app
