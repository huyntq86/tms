from flask import Blueprint

bp = Blueprint("api_v1", __name__, url_prefix="/api/v1")

from . import (  # noqa: E402,F401
    app_menu,
    attendance,
    auth,
    catalog,
    fleet,
    hr,
    money_app,
    ops,
    payroll,
    reports,
    users,
)
