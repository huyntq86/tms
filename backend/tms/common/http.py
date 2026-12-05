from typing import TypeVar

from flask import request
from pydantic import BaseModel
from sqlalchemy import func, select

from ..extensions import db
from .errors import Unprocessable

T = TypeVar("T", bound=BaseModel)


def parse_body(model: type[T]) -> T:
    data = request.get_json(silent=True)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise Unprocessable("Dữ liệu gửi lên không đúng định dạng")
    return model.model_validate(data)


def parse_query(model: type[T]) -> T:
    return model.model_validate(request.args.to_dict())


def paginate(stmt, serializer, max_limit: int = 200):
    try:
        page = max(int(request.args.get("page", 1)), 1)
        limit = min(max(int(request.args.get("limit", 20)), 1), max_limit)
    except ValueError as exc:
        raise Unprocessable("page/limit không hợp lệ") from exc
    total = db.session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    rows = db.session.scalars(stmt.limit(limit).offset((page - 1) * limit)).all()
    return {
        "items": [serializer(r) for r in rows],
        "page": page,
        "limit": limit,
        "total": total,
    }
