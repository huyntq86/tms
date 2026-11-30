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
    out: dict[str, list[str]] = {}
    for err in exc.errors():
        loc = ".".join(str(p) for p in err["loc"]) or "_"
        out.setdefault(loc, []).append(err["msg"])
    return out


def register_error_handlers(app):
    @app.errorhandler(AppError)
    def _app_error(exc: AppError):
        from ..extensions import db

        db.session.rollback()
        return jsonify(error_body(exc.code, exc.message, exc.field_errors, exc.extra)), exc.status

    @app.errorhandler(ValidationError)
    def _validation(exc: ValidationError):
        return jsonify(error_body("VALIDATION_ERROR", "Dữ liệu không hợp lệ", pydantic_field_errors(exc))), 422

    @app.errorhandler(HTTPException)
    def _http(exc: HTTPException):
        return jsonify(error_body(exc.name.upper().replace(" ", "_"), exc.description or exc.name)), exc.code

    @app.errorhandler(Exception)
    def _unhandled(exc: Exception):
        from ..extensions import db

        db.session.rollback()
        app.logger.exception("unhandled_error")
        return jsonify(error_body("INTERNAL_ERROR", "Lỗi hệ thống, vui lòng thử lại sau")), 500
