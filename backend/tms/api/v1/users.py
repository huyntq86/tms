from flask import jsonify, request
from pydantic import BaseModel, Field
from sqlalchemy import select

from ...common.http import paginate, parse_body
from ...common.rbac import P, api_auth, current_user
from ...common.serializers import user_out
from ...common.timeutil import to_local_iso
from ...extensions import db
from ...models import AuditLog, Team
from ...services import user_service
from . import bp


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9._-]+$")
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(min_length=1, max_length=120)
    role: str
    team_ids: list[int] = []


class UserUpdate(BaseModel):
    full_name: str | None = Field(default=None, max_length=120)
    role: str | None = None
    team_ids: list[int] | None = None


class StatusIn(BaseModel):
    status: str


class ResetIn(BaseModel):
    password: str = Field(min_length=8, max_length=128)


class TeamIn(BaseModel):
    code: str = Field(min_length=1, max_length=30)
    name: str = Field(min_length=1, max_length=120)


@bp.get("/users")
@api_auth(P.USER_MANAGE)
def list_users():
    return jsonify(paginate(user_service.list_users(request.args.get("q")), user_out))


@bp.post("/users")
@api_auth(P.USER_MANAGE)
def create_user():
    b = parse_body(UserCreate)
    return jsonify(user_out(user_service.create_user(b.username, b.password, b.full_name, b.role, b.team_ids))), 201


@bp.get("/users/<int:user_id>")
@api_auth(P.USER_MANAGE)
def get_user(user_id):
    return jsonify(user_out(user_service.get_user(user_id)))


@bp.patch("/users/<int:user_id>")
@api_auth(P.USER_MANAGE)
def update_user(user_id):
    b = parse_body(UserUpdate)
    return jsonify(user_out(user_service.update_user(user_id, b.full_name, b.role, b.team_ids)))


@bp.post("/users/<int:user_id>/status")
@api_auth(P.USER_MANAGE)
def set_status(user_id):
    b = parse_body(StatusIn)
    return jsonify(user_out(user_service.set_status(user_id, b.status, current_user().id)))


@bp.post("/users/<int:user_id>/reset-password")
@api_auth(P.USER_MANAGE)
def reset_password(user_id):
    b = parse_body(ResetIn)
    return jsonify(user_out(user_service.reset_password(user_id, b.password)))


@bp.get("/teams")
@api_auth()
def list_teams():
    teams = db.session.scalars(select(Team).order_by(Team.code)).all()
    return jsonify({"items": [{"id": t.id, "code": t.code, "name": t.name} for t in teams]})


@bp.post("/teams")
@api_auth(P.USER_MANAGE)
def create_team():
    b = parse_body(TeamIn)
    t = user_service.create_team(b.code, b.name)
    return jsonify({"id": t.id, "code": t.code, "name": t.name}), 201


@bp.get("/audit-logs")
@api_auth(P.AUDIT_VIEW)
def audit_logs():
    stmt = select(AuditLog).order_by(AuditLog.id.desc())
    if request.args.get("entity_type"):
        stmt = stmt.where(AuditLog.entity_type == request.args["entity_type"])
    if request.args.get("entity_id"):
        stmt = stmt.where(AuditLog.entity_id == request.args["entity_id"])
    if request.args.get("action"):
        stmt = stmt.where(AuditLog.action.ilike(f"{request.args['action']}%"))
    return jsonify(paginate(stmt, lambda a: {
        "id": a.id, "actor_id": a.actor_id, "action": a.action, "entity_type": a.entity_type,
        "entity_id": a.entity_id, "before": a.before, "after": a.after, "request_id": a.request_id,
        "created_at": to_local_iso(a.created_at),
    }))
