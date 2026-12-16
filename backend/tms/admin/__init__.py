"""M07: Web Administration (Flask + Jinja), dùng chung service layer với REST API."""

from flask import Blueprint

bp = Blueprint("admin", __name__, url_prefix="/admin", template_folder="templates", static_folder="static",
               static_url_path="/admin-static")

from . import views, views_driver, views_hr, views_quote, views_settle, views_v2  # noqa: E402,F401
