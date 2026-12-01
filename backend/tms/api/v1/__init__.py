from flask import Blueprint

bp = Blueprint("api_v1", __name__, url_prefix="/api/v1")

from . import attendance, auth, catalog, fleet, hr, money_app, ops, payroll, reports, users  # noqa: E402,F401
