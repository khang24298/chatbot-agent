"""Admin routes for chat roles, per-channel user role overrides, and Access Preview Simulator."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.channels.bot import resolve_bot
from app.channels.store import get_connection
from app.hot_data.store import list_hot_data_sources
from app.identity.admin import AdminActor
from app.roles.store import (
    RoleInputError,
    delete_channel_user_role,
    delete_role,
    get_role_usage_counts,
    list_channel_user_roles,
    list_roles,
    save_role,
    upsert_channel_user_role,
)
from app.roles.types import ALL_AGENT_TOOLS, ChannelUserRoleInput, ChatRoleInput
from app.routes import authorize_admin, get_runtime, set_audit_target

router = APIRouter()


class _PreviewBody(BaseModel):
    model_config = ConfigDict(populate_by_name=True, str_strip_whitespace=True, extra="forbid")

    connection_id: str = Field(..., min_length=1, max_length=80, alias="connectionId")
    user_id: str | None = Field(default=None, max_length=200, alias="userId")


def _error(message: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


async def _parse[T: BaseModel](request: Request, model: type[T]) -> T | JSONResponse:
    try:
        return model.model_validate(await request.json())
    except ValidationError as exc:
        first = exc.errors(include_input=False, include_url=False)[0]
        field = ".".join(str(part) for part in first["loc"])
        return _error(f"{field}: {first['msg']}" if field else str(first["msg"]))
    except ValueError:
        return _error("Invalid JSON body")


# ---------------------------------------------------------------------------
# Chat Roles CRUD
# ---------------------------------------------------------------------------


@router.get("/api/admin/roles")
async def api_admin_list_roles(request: Request) -> JSONResponse:
    if (auth_err := await authorize_admin(request, "roles:read")) is not None:
        return auth_err
    db = get_runtime(request).db
    roles = await list_roles(db)
    usage = await get_role_usage_counts(db)
    return JSONResponse(
        {
            "roles": [
                {
                    **role.to_api_dict(),
                    "usage": usage.get(role.id, {"channels": 0, "users": 0}),
                }
                for role in roles
            ],
            "tools": list(ALL_AGENT_TOOLS),
        }
    )


@router.post("/api/admin/roles")
async def api_admin_create_role(request: Request) -> JSONResponse:
    if (auth_err := await authorize_admin(request, "roles:write")) is not None:
        return auth_err
    body = await _parse(request, ChatRoleInput)
    if isinstance(body, JSONResponse):
        return body
    rt = get_runtime(request)
    try:
        role = await save_role(rt.db, body, now=rt.now_dt())
    except RoleInputError as exc:
        return _error(str(exc), exc.status_code)
    assert role is not None
    set_audit_target(request, role.id)
    return JSONResponse({"role": role.to_api_dict()}, status_code=201)


@router.put("/api/admin/roles/{role_id}")
async def api_admin_update_role(request: Request, role_id: str) -> JSONResponse:
    if (auth_err := await authorize_admin(request, "roles:write")) is not None:
        return auth_err
    body = await _parse(request, ChatRoleInput)
    if isinstance(body, JSONResponse):
        return body
    rt = get_runtime(request)
    try:
        role = await save_role(rt.db, body, role_id=role_id, now=rt.now_dt())
    except RoleInputError as exc:
        return _error(str(exc), exc.status_code)
    if role is None:
        return _error("Role not found", 404)
    set_audit_target(request, role.id)
    return JSONResponse({"role": role.to_api_dict()})


@router.delete("/api/admin/roles/{role_id}")
async def api_admin_delete_role(request: Request, role_id: str) -> JSONResponse:
    if (auth_err := await authorize_admin(request, "roles:write")) is not None:
        return auth_err
    try:
        deleted = await delete_role(get_runtime(request).db, role_id)
    except RoleInputError as exc:
        return _error(str(exc), exc.status_code)
    if not deleted:
        return _error("Role not found", 404)
    set_audit_target(request, role_id)
    return JSONResponse({"ok": True})


# ---------------------------------------------------------------------------
# Per-Channel User Role Assignments
# ---------------------------------------------------------------------------


@router.get("/api/admin/channels/{connection_id}/user-roles")
async def api_admin_list_channel_user_roles(
    request: Request,
    connection_id: str,
    q: str | None = None,
    roleId: str | None = None,  # noqa: N803
) -> JSONResponse:
    if (auth_err := await authorize_admin(request, "roles:read")) is not None:
        return auth_err
    db = get_runtime(request).db
    connection = await get_connection(db, connection_id)
    if connection is None:
        return _error("Channel not found", 404)
    assignments = await list_channel_user_roles(db, connection_id, query=q, role_id=roleId)
    return JSONResponse(
        {
            "connectionId": connection.id,
            "defaultRoleId": connection.default_role_id,
            "assignments": [a.to_api_dict() for a in assignments],
        }
    )


@router.put("/api/admin/channels/{connection_id}/user-roles/{user_id}")
async def api_admin_upsert_channel_user_role(
    request: Request, connection_id: str, user_id: str
) -> JSONResponse:
    if (auth_err := await authorize_admin(request, "roles:write")) is not None:
        return auth_err
    body = await _parse(request, ChannelUserRoleInput)
    if isinstance(body, JSONResponse):
        return body
    rt = get_runtime(request)
    actor: AdminActor = request.state.admin_actor
    try:
        assignment = await upsert_channel_user_role(
            rt.db,
            connection_id,
            user_id,
            body,
            updated_by=actor.name,
            now=rt.now_dt(),
        )
    except RoleInputError as exc:
        return _error(str(exc), exc.status_code)
    set_audit_target(request, f"{connection_id}:{assignment.user_id}")
    return JSONResponse({"assignment": assignment.to_api_dict()})


@router.delete("/api/admin/channels/{connection_id}/user-roles/{user_id}")
async def api_admin_delete_channel_user_role(
    request: Request, connection_id: str, user_id: str
) -> JSONResponse:
    if (auth_err := await authorize_admin(request, "roles:write")) is not None:
        return auth_err
    deleted = await delete_channel_user_role(get_runtime(request).db, connection_id, user_id)
    if not deleted:
        return _error("User role assignment not found", 404)
    set_audit_target(request, f"{connection_id}:{user_id}")
    return JSONResponse({"ok": True})


# ---------------------------------------------------------------------------
# Access Preview Simulator
# ---------------------------------------------------------------------------


@router.post("/api/admin/roles/preview")
async def api_admin_preview_role_access(request: Request) -> JSONResponse:
    if (auth_err := await authorize_admin(request, "roles:read")) is not None:
        return auth_err
    body = await _parse(request, _PreviewBody)
    if isinstance(body, JSONResponse):
        return body
    db = get_runtime(request).db
    connection = await get_connection(db, body.connection_id)
    if connection is None:
        return _error("Channel not found", 404)

    clean_user_id = body.user_id.strip() if body.user_id and body.user_id.strip() else None
    try:
        bot = await resolve_bot(
            db,
            connection,
            session_id=f"preview:{clean_user_id or 'anon'}",
            external_user_id=clean_user_id,
        )
    except LookupError as exc:
        return _error(str(exc), 404)

    hot_sources = await list_hot_data_sources(db, enabled_only=True)
    effective_hot_data_ids = [
        source.id for source in hot_sources if source.policy_id in bot.principal.policy_ids
    ]

    return JSONResponse(
        {
            "connectionId": connection.id,
            "agentId": connection.agent_id,
            "role": bot.role.to_api_dict(),
            "roleSource": bot.execution_policy.role_source,
            "principal": {
                "subject": bot.principal.subject,
                "roleId": bot.principal.role_id,
                "assurance": bot.principal.assurance,
                "policyIds": sorted(bot.principal.policy_ids),
                "cacheScope": bot.principal.cache_scope,
            },
            "executionPolicy": bot.execution_policy.to_api_dict(),
            "effectiveHotDataIds": effective_hot_data_ids,
        }
    )
