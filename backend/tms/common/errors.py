from flask import g, jsonify
from pydantic import ValidationError
from werkzeug.exceptions import HTTPException


class AppError(Exception):
    status = 400
    code = "BAD_REQUEST"

    def __init__(self, message: str, code: str | None = None, status: int | None = None,
                 field_errors: dict | None = None, extra: dict | None = None):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        if status:
            self.status = status
        self.field_errors = field_errors or {}
        self.extra = extra or {}


class Unauthorized(AppError):
    status, code = 401, "UNAUTHORIZED"


class Forbidden(AppError):
    status, code = 403, "FORBIDDEN"


class NotFound(AppError):
    status, code = 404, "NOT_FOUND"


class Conflict(AppError):
    status, code = 409, "CONFLICT"


class Unprocessable(AppError):
    status, code = 422, "VALIDATION_ERROR"


def error_body(code: str, message: str, field_errors: dict | None = None, extra: dict | None = None) -> dict:
    body = {
        "code": code,
        "message": message,
        "field_errors": field_errors or {},
        "request_id": getattr(g, "request_id", None),
    }
    if extra:
        body.update(extra)
    return {"error": body}


def pydantic_field_errors(exc: ValidationError) -> dict:
    from .wording import pydantic_message

    out: dict[str, list[str]] = {}
    for err in exc.errors():
        loc = ".".join(str(p) for p in err["loc"]) or "_"
        out.setdefault(loc, []).append(pydantic_message(err))
    return out


def _validation_message(fe: dict) -> str:
    """'Dữ liệu chưa đúng: Số tiền phải là số hợp lệ; Ngày chi bắt buộc nhập' (người dùng đọc được ngay)."""
    from .wording import field_label

    parts = [f"{field_label(k)} {v[0]}" for k, v in list(fe.items())[:3]]
    return "Dữ liệu chưa đúng: " + "; ".join(parts) if parts else "Dữ liệu chưa đúng"


def _wants_html() -> bool:
    """Trình duyệt mở trang web (không phải app / API gọi): trả trang lỗi dễ đọc thay cho JSON."""
    from flask import request

    path = request.path or ""
    if "/api/" in path or path.startswith("/api"):
        return False
    accept = request.accept_mimetypes
    return accept.accept_html and accept["text/html"] >= accept["application/json"]


def _html_error(status: int, message: str):
    from flask import render_template_string, request

    rid = getattr(g, "request_id", None) or ""
    home = (request.script_root or "") + "/admin/"
    page = render_template_string(ERROR_PAGE, status=status, message=message, rid=rid, home=home)
    return page, status


ERROR_PAGE = """<!doctype html><html lang="vi"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{{ message }}</title>
<style>body{font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;background:#f4f5f2;color:#1d2421;margin:0;
display:flex;min-height:100vh;align-items:center;justify-content:center}.box{background:#fff;border:1px solid #dfe3dc;
border-radius:12px;padding:28px 32px;max-width:520px;margin:16px}h1{font-size:20px;margin:0 0 8px}p{margin:8px 0;
color:#4b5550}a{display:inline-block;margin-top:14px;background:#0f5c4c;color:#fff;padding:9px 16px;border-radius:8px;
text-decoration:none}small{color:#7a847f}</style></head><body><div class="box">
<h1>{{ message }}</h1>
{% if status >= 500 %}<p>Nếu lỗi lặp lại, chụp màn hình này gửi bộ phận hỗ trợ.</p>{% endif %}
<a href="{{ home }}">Về trang chủ</a>
{% if rid %}<p><small>Mã tra cứu lỗi: {{ rid }}</small></p>{% endif %}
</div></body></html>"""


def register_error_handlers(app):
    @app.errorhandler(AppError)
    def _app_error(exc: AppError):
        from ..extensions import db

        db.session.rollback()
        return jsonify(error_body(exc.code, exc.message, exc.field_errors, exc.extra)), exc.status

    @app.errorhandler(ValidationError)
    def _validation(exc: ValidationError):
        fe = pydantic_field_errors(exc)
        return jsonify(error_body("VALIDATION_ERROR", _validation_message(fe), fe)), 422

    @app.errorhandler(HTTPException)
    def _http(exc: HTTPException):
        from .wording import HTTP_CODES, HTTP_MESSAGES

        status = exc.code or 500
        message = HTTP_MESSAGES.get(status, "Yêu cầu không thực hiện được")
        if _wants_html():
            return _html_error(status, message)
        return jsonify(error_body(HTTP_CODES.get(status, exc.name.upper().replace(" ", "_")), message)), status

    @app.errorhandler(Exception)
    def _unhandled(exc: Exception):
        from ..extensions import db

        db.session.rollback()
        app.logger.exception("unhandled_error")
        if _wants_html():
            return _html_error(500, "Lỗi hệ thống, vui lòng thử lại sau")
        return jsonify(error_body("INTERNAL_ERROR", "Lỗi hệ thống, vui lòng thử lại sau")), 500
