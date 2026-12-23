"""Admin identity, named access keys and audit log routes (5 endpoints)."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError, field_validator

from app.identity.admin import (
    Role,
    create_admin_key,
    list_admin_keys,
    list_audit_entries,
    revoke_admin_key,
)
from app.routes import authorize_admin, get_runtime, set_audit_target

router = APIRouter()


class CreateAdminKeyBody(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    role: Role

    @field_validator("name", mode="before")
    @classmethod
    def _strip_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


@router.get("/api/admin/me")
async def api_admin_me(request: Request) -> JSONResponse:
    auth_err = await authorize_admin(request, "self:read")
    if auth_err is not None:
        return auth_err

    actor = request.state.admin_actor
    return JSONResponse(
        {"role": actor.role, "name": actor.name, "permissions": sorted(actor.permissions)}
    )


@router.get("/api/admin/access/keys")
async def api_admin_list_access_keys(request: Request) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "access:manage")
    if auth_err is not None:
        return auth_err

    return JSONResponse({"keys": [k.to_api_dict() for k in await list_admin_keys(rt.db)]})


@router.post("/api/admin/access/keys")
async def api_admin_create_access_key(request: Request) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "access:manage")
    if auth_err is not None:
        return auth_err

    try:
        parsed = CreateAdminKeyBody.model_validate(await request.json())
    except (ValueError, ValidationError):
        return JSONResponse({"error": "Invalid key payload (name, role)"}, status_code=400)

    key, token = await create_admin_key(
        rt.db,
        name=parsed.name,
        role=parsed.role,
        created_by=request.state.admin_actor.name,
        now=rt.now_dt(),
    )
    set_audit_target(request, f"{request.url.path}/{key.id} role={key.role}")
    return JSONResponse(
        {"ok": True, "key": key.to_api_dict(), "token": token},
        status_code=201,
        headers={"Cache-Control": "no-store"},
    )


@router.delete("/api/admin/access/keys/{key_id}")
async def api_admin_revoke_access_key(request: Request, key_id: str) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "access:manage")
    if auth_err is not None:
        return auth_err

    key = await revoke_admin_key(rt.db, key_id, now=rt.now_dt())
    if key is None:
        return JSONResponse({"error": "Key not found"}, status_code=404)
    return JSONResponse({"ok": True, "key": key.to_api_dict()})


@router.get("/api/admin/access/audit")
async def api_admin_audit_log(
    request: Request, limit: int = 100, before: int | None = None
) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "audit:read")
    if auth_err is not None:
        return auth_err

    bounded = max(1, min(500, limit))
    entries = await list_audit_entries(rt.db, limit=bounded, before=before)
    next_before = entries[-1]["id"] if len(entries) == bounded else None
    return JSONResponse({"entries": entries, "nextBefore": next_before})
