"""Connect a ChatGPT account for `openai-codex` routes (5 endpoints).

The account is a secret like the vault keys: only `secrets:write` may connect or disconnect it.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError

from app.llm.openai_codex import list_codex_models
from app.llm.openai_codex_auth import (
    disconnect_codex_account,
    get_codex_connection_status,
    poll_codex_device_login,
    start_codex_device_login,
)
from app.llm.routing_store import load_effective_routing_config, reset_route_cooldowns
from app.routes import AppRuntime, authorize_admin, get_runtime

router = APIRouter()


class DevicePollBody(BaseModel):
    device_auth_id: str = Field(..., min_length=1, max_length=256, alias="deviceAuthId")
    user_code: str = Field(..., min_length=1, max_length=64, alias="userCode")


async def codex_connection_for(request: Request) -> dict[str, Any]:
    """Connection status; the account behind it only for those who may see the vault."""
    rt = get_runtime(request)
    status = await get_codex_connection_status(rt.db, rt.config, now=rt.now)
    if request.state.admin_actor.can("secrets:read"):
        return status
    return {"connected": status["connected"]}


def _failed(exc: Exception, status_code: int = 502) -> JSONResponse:
    message = str(exc) or type(exc).__name__
    return JSONResponse({"ok": False, "error": message[:400]}, status_code=status_code)


async def _reset_codex_cooldowns(rt: AppRuntime) -> None:
    """Routes that failed while signed out get their turn back at once."""
    effective = await load_effective_routing_config(rt.db, rt.config, now=rt.now)
    for route in effective.config.routes:
        if route.provider == "openai-codex":
            await reset_route_cooldowns(rt.db, route_id=route.id, now=rt.now_dt())


@router.get("/api/admin/openai-codex/status")
async def api_admin_codex_status(request: Request) -> JSONResponse:
    auth_err = await authorize_admin(request, "models:read")
    if auth_err is not None:
        return auth_err
    return JSONResponse({"ok": True, "connection": await codex_connection_for(request)})


@router.post("/api/admin/openai-codex/device/start")
async def api_admin_codex_device_start(request: Request) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "secrets:write")
    if auth_err is not None:
        return auth_err
    try:
        login = await start_codex_device_login(http_client=rt.http_client, now=rt.now)
    except Exception as exc:  # noqa: BLE001
        return _failed(exc)
    return JSONResponse({"ok": True, **login.to_api_dict()})


@router.post("/api/admin/openai-codex/device/poll")
async def api_admin_codex_device_poll(request: Request) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "secrets:write")
    if auth_err is not None:
        return auth_err
    try:
        body = DevicePollBody.model_validate(await request.json())
    except (ValueError, ValidationError):
        return JSONResponse({"error": "Invalid device poll payload"}, status_code=400)
    try:
        connection = await poll_codex_device_login(
            rt.db,
            rt.config,
            device_auth_id=body.device_auth_id,
            user_code=body.user_code,
            http_client=rt.http_client,
            now=rt.now,
        )
    except Exception as exc:  # noqa: BLE001
        return _failed(exc)
    if connection is None:
        return JSONResponse({"ok": True, "status": "pending"})
    await _reset_codex_cooldowns(rt)
    return JSONResponse({"ok": True, "status": "connected", "connection": connection})


@router.post("/api/admin/openai-codex/disconnect")
async def api_admin_codex_disconnect(request: Request) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "secrets:write")
    if auth_err is not None:
        return auth_err
    await disconnect_codex_account(rt.db, rt.config, http_client=rt.http_client)
    return JSONResponse({"ok": True})


@router.get("/api/admin/openai-codex/models")
async def api_admin_codex_models(request: Request) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "models:write")
    if auth_err is not None:
        return auth_err
    try:
        models = await list_codex_models(rt.db, rt.config, http_client=rt.http_client, now=rt.now)
    except Exception as exc:  # noqa: BLE001
        return _failed(exc)
    return JSONResponse({"ok": True, "models": [m.to_api_dict() for m in models]})
