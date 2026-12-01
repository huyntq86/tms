"""Structured JSON log + request/correlation ID (M10-01). Không log token, mật khẩu hay body."""

import json
import logging
import re
import time
import uuid

from flask import g, has_request_context, request

_RID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        data = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if has_request_context():
            from flask import current_app

            if current_app.config.get("TENANT_CODE"):
                data["tenant"] = current_app.config["TENANT_CODE"]
            data["request_id"] = getattr(g, "request_id", None)
            data["path"] = request.path
            data["method"] = request.method
            user = getattr(g, "user", None)
            if user is not None:
                data["user_id"] = user.id
        for key in ("status", "duration_ms"):
            if hasattr(record, key):
                data[key] = getattr(record, key)
        if record.exc_info:
            data["exc"] = self.formatException(record.exc_info)
        return json.dumps(data, ensure_ascii=False)


def init_observability(app) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    app.logger.handlers = [handler]
    app.logger.setLevel(app.config.get("LOG_LEVEL", "INFO"))
    access = logging.getLogger("tms.access")
    access.handlers = [handler]
    access.setLevel(logging.INFO)
    access.propagate = False

    @app.before_request
    def _start():
        rid = request.headers.get("X-Request-ID", "")
        g.request_id = rid if _RID_RE.match(rid) else uuid.uuid4().hex
        g.t0 = time.perf_counter()

    @app.after_request
    def _finish(resp):
        resp.headers["X-Request-ID"] = getattr(g, "request_id", "")
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        if request.path.startswith("/api/"):
            resp.headers.setdefault("Cache-Control", "no-store")
        if not request.path.startswith("/static") and request.path not in ("/health",):
            ms = round((time.perf_counter() - getattr(g, "t0", time.perf_counter())) * 1000, 1)
            access.info("request", extra={"status": resp.status_code, "duration_ms": ms})
        return resp
