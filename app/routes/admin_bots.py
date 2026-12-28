"""Admin routes for channels, custom agents and knowledge bases."""

from __future__ import annotations

import logging
from urllib.parse import urlsplit

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.agent.profile import OPTIONAL_TOOLS
from app.channels.base import ChannelSendError
from app.channels.registry import WEBSITE
from app.channels.store import (
    Connection,
    ConnectionInputError,
    create_connection,
    delete_connection,
    get_connection,
    list_connections,
    mark_webhook_connected,
    save_persona_override,
    update_connection,
)
from app.custom_agents.store import (
    AgentInput,
    AgentInputError,
    delete_agent,
    list_agents,
    save_agent,
)
from app.custom_agents.templates import AGENT_TEMPLATES
from app.persona.channel_override import ChannelPersonaOverride, inherited_settings
from app.persona.store import get_agent_persona
from app.rag.bases import (
    KnowledgeBaseError,
    copy_docs,
    create_base,
    delete_base,
    list_bases,
    update_base,
)
from app.roles.types import DEFAULT_GUEST_ROLE_ID
from app.routes import authorize_admin, get_runtime, set_audit_target
from app.routes.channels import get_worker

logger = logging.getLogger(__name__)
router = APIRouter()


class _Body(BaseModel):
    model_config = ConfigDict(populate_by_name=True, str_strip_whitespace=True)


class _ConnectionBody(_Body):
    name: str = Field(..., min_length=1, max_length=80)
    agent_id: str | None = Field(default=None, alias="agentId")
    default_role_id: str = Field(default=DEFAULT_GUEST_ROLE_ID, alias="defaultRoleId")
    enabled: bool = True
    # Left out or empty: keep the stored value.
    credentials: dict[str, str] = Field(default_factory=dict)
    disclosure: str = Field(default="", max_length=1000)


class _NewConnectionBody(_ConnectionBody):
    adapter: str = Field(..., min_length=1, max_length=40)


class _ConnectBody(_Body):
    public_url: str = Field(..., alias="publicUrl", max_length=300)


class _BaseBody(_Body):
    name: str = Field(..., min_length=1, max_length=80)
    description: str = Field(default="", max_length=500)
    isolated_vector: bool = Field(default=False, alias="isolatedVector")
    embedding_model: str | None = Field(default=None, max_length=120, alias="embeddingModel")


class _CopyBody(_Body):
    source_ids: list[str] = Field(..., alias="sourceIds", min_length=1, max_length=100)


def _error(message: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


async def _parse[T: BaseModel](request: Request, model: type[T]) -> T | JSONResponse:
    try:
        return model.model_validate(await request.json())
    except ValidationError as exc:
        # The input is left out: it may hold a token.
        first = exc.errors(include_input=False, include_url=False)[0]
        field = ".".join(str(part) for part in first["loc"])
        return _error(f"{field}: {first['msg']}" if field else str(first["msg"]))
    except ValueError:
        return _error("Invalid JSON body")


# ---------------------------------------------------------------------------
# Channels
# ---------------------------------------------------------------------------


@router.get("/api/admin/channels")
async def api_admin_list_channels(request: Request) -> JSONResponse:
    if (auth_err := await authorize_admin(request, "channels:read")) is not None:
        return auth_err
    registry = get_worker(request).registry
    connections = []
    for connection in await list_connections(get_runtime(request).db):
        available = connection.id == WEBSITE or registry.get(connection.adapter) is not None
        connections.append({**connection.to_api_dict(), "available": available})
    return JSONResponse(
        {
            "connections": connections,
            "adapters": [
                {
                    "type": adapter.type,
                    "label": adapter.label,
                    "setupHelp": adapter.setup_help,
                    "canConnect": adapter.can_connect,
                    "credentialFields": [
                        {
                            "name": field.name,
                            "label": field.label,
                            "help": field.help,
                            "required": field.required,
                        }
                        for field in adapter.credential_fields
                    ],
                }
                for adapter in registry.all()
            ],
        }
    )


@router.post("/api/admin/channels")
async def api_admin_create_channel(request: Request) -> JSONResponse:
    if (auth_err := await authorize_admin(request, "channels:write")) is not None:
        return auth_err
    body = await _parse(request, _NewConnectionBody)
    if isinstance(body, JSONResponse):
        return body
    rt = get_runtime(request)
    try:
        connection = await create_connection(
            rt.db,
            rt.config,
            get_worker(request).registry,
            adapter_type=body.adapter,
            name=body.name,
            agent_id=body.agent_id or None,
            default_role_id=body.default_role_id,
            credentials=body.credentials,
            disclosure=body.disclosure,
            now=rt.now_dt(),
        )
    except ConnectionInputError as exc:
        return _error(str(exc))
    set_audit_target(request, connection.id)
    return JSONResponse({"connection": connection.to_api_dict()}, status_code=201)


@router.put("/api/admin/channels/{connection_id}")
async def api_admin_update_channel(request: Request, connection_id: str) -> JSONResponse:
    if (auth_err := await authorize_admin(request, "channels:write")) is not None:
        return auth_err
    body = await _parse(request, _ConnectionBody)
    if isinstance(body, JSONResponse):
        return body
    rt = get_runtime(request)
    try:
        connection = await update_connection(
            rt.db,
            rt.config,
            get_worker(request).registry,
            connection_id,
            name=body.name,
            agent_id=body.agent_id or None,
            default_role_id=body.default_role_id,
            enabled=body.enabled,
            credentials=body.credentials,
            disclosure=body.disclosure,
            now=rt.now_dt(),
        )
    except ConnectionInputError as exc:
        return _error(str(exc))
    if connection is None:
        return _error("Channel not found", 404)
    return JSONResponse({"connection": connection.to_api_dict()})


@router.delete("/api/admin/channels/{connection_id}")
async def api_admin_delete_channel(request: Request, connection_id: str) -> JSONResponse:
    if (auth_err := await authorize_admin(request, "channels:write")) is not None:
        return auth_err
    try:
        deleted = await delete_connection(get_runtime(request).db, connection_id)
    except ConnectionInputError as exc:
        return _error(str(exc))
    return JSONResponse({"ok": True}) if deleted else _error("Channel not found", 404)


@router.post("/api/admin/channels/{connection_id}/connect")
async def api_admin_connect_channel(request: Request, connection_id: str) -> JSONResponse:
    """Tell the channel to send its messages here."""
    if (auth_err := await authorize_admin(request, "channels:write")) is not None:
        return auth_err
    body = await _parse(request, _ConnectBody)
    if isinstance(body, JSONResponse):
        return body
    url = urlsplit(body.public_url)
    if url.scheme != "https" or not url.netloc:
        return _error("Channels need a public https:// address. Open /admin through it and retry.")
    public_url = f"https://{url.netloc}"

    rt, worker = get_runtime(request), get_worker(request)
    connection = await get_connection(rt.db, connection_id)
    if connection is None:
        return _error("Channel not found", 404)
    adapter = worker.registry.get(connection.adapter)
    if adapter is None or not adapter.can_connect:
        return _error("This channel has no automatic setup")
    try:
        ctx = worker.context_for(connection)
    except Exception as exc:  # noqa: BLE001
        logger.warning("channels: credentials of %s are unreadable: %s", connection_id, exc)
        return _error("The stored credentials cannot be read. Enter them again.")
    try:
        await adapter.connect(ctx, f"{public_url}/api/channels/{connection_id}/webhook")
    except ChannelSendError as exc:
        return _error(str(exc), 502)
    except Exception as exc:  # noqa: BLE001
        # Its text may hold a URL with the token.
        logger.warning("channels: connecting %s failed: %s", connection_id, type(exc).__name__)
        return _error("The channel could not be connected", 502)
    await mark_webhook_connected(rt.db, connection_id, public_url, rt.now_dt())
    connection = await get_connection(rt.db, connection_id)
    return JSONResponse({"connection": connection.to_api_dict() if connection else None})


async def _persona_response(request: Request, connection: Connection) -> JSONResponse:
    persona = await get_agent_persona(get_runtime(request).db)
    return JSONResponse(
        {
            "inherited": inherited_settings(persona, custom_agent=connection.agent_id is not None),
            "override": connection.persona_override.to_api_dict(),
        }
    )


@router.get("/api/admin/channels/{connection_id}/persona")
async def api_admin_get_channel_persona(request: Request, connection_id: str) -> JSONResponse:
    if (auth_err := await authorize_admin(request, "persona:read")) is not None:
        return auth_err
    connection = await get_connection(get_runtime(request).db, connection_id)
    if connection is None:
        return _error("Channel not found", 404)
    return await _persona_response(request, connection)


@router.put("/api/admin/channels/{connection_id}/persona")
async def api_admin_put_channel_persona(request: Request, connection_id: str) -> JSONResponse:
    """Replaces all settings the channel has of its own; what is left out is inherited."""
    if (auth_err := await authorize_admin(request, "persona:write")) is not None:
        return auth_err
    body = await _parse(request, ChannelPersonaOverride)
    if isinstance(body, JSONResponse):
        return body
    rt = get_runtime(request)
    connection = await save_persona_override(rt.db, connection_id, body, rt.now_dt())
    if connection is None:
        return _error("Channel not found", 404)
    return await _persona_response(request, connection)


# ---------------------------------------------------------------------------
# Agents
# ---------------------------------------------------------------------------


@router.get("/api/admin/agents")
async def api_admin_list_agents(request: Request) -> JSONResponse:
    if (auth_err := await authorize_admin(request, "bots:read")) is not None:
        return auth_err
    agents = await list_agents(get_runtime(request).db)
    return JSONResponse(
        {
            "agents": [agent.to_api_dict() for agent in agents],
            "templates": list(AGENT_TEMPLATES),
            "tools": list(OPTIONAL_TOOLS),
        }
    )


async def _save_agent(request: Request, agent_id: str | None) -> JSONResponse:
    body = await _parse(request, AgentInput)
    if isinstance(body, JSONResponse):
        return body
    rt = get_runtime(request)
    try:
        agent = await save_agent(rt.db, body, agent_id=agent_id, now=rt.now_dt())
    except AgentInputError as exc:
        return _error(str(exc))
    if agent is None:
        return _error("Agent not found", 404)
    set_audit_target(request, agent.id)
    return JSONResponse(
        {"agent": agent.to_api_dict()}, status_code=201 if agent_id is None else 200
    )


@router.post("/api/admin/agents")
async def api_admin_create_agent(request: Request) -> JSONResponse:
    if (auth_err := await authorize_admin(request, "bots:write")) is not None:
        return auth_err
    return await _save_agent(request, None)


@router.put("/api/admin/agents/{agent_id}")
async def api_admin_update_agent(request: Request, agent_id: str) -> JSONResponse:
    if (auth_err := await authorize_admin(request, "bots:write")) is not None:
        return auth_err
    return await _save_agent(request, agent_id)


@router.delete("/api/admin/agents/{agent_id}")
async def api_admin_delete_agent(request: Request, agent_id: str) -> JSONResponse:
    if (auth_err := await authorize_admin(request, "bots:write")) is not None:
        return auth_err
    try:
        deleted = await delete_agent(get_runtime(request).db, agent_id)
    except AgentInputError as exc:
        return _error(str(exc), 409)
    return JSONResponse({"ok": True}) if deleted else _error("Agent not found", 404)


# ---------------------------------------------------------------------------
# Knowledge bases
# ---------------------------------------------------------------------------


@router.get("/api/admin/kb/bases")
async def api_admin_list_bases(request: Request) -> JSONResponse:
    if (auth_err := await authorize_admin(request, "kb:read")) is not None:
        return auth_err
    return JSONResponse({"bases": await list_bases(get_runtime(request).db)})


@router.post("/api/admin/kb/bases")
async def api_admin_create_base(request: Request) -> JSONResponse:
    if (auth_err := await authorize_admin(request, "kb:write")) is not None:
        return auth_err
    body = await _parse(request, _BaseBody)
    if isinstance(body, JSONResponse):
        return body
    rt = get_runtime(request)
    base_id = await create_base(
        rt.db,
        name=body.name,
        description=body.description,
        now=rt.now_dt(),
        isolated_vector=body.isolated_vector,
        embedding_model=body.embedding_model,
    )
    set_audit_target(request, base_id)
    return JSONResponse({"id": base_id}, status_code=201)


@router.put("/api/admin/kb/bases/{base_id}")
async def api_admin_update_base(request: Request, base_id: str) -> JSONResponse:
    if (auth_err := await authorize_admin(request, "kb:write")) is not None:
        return auth_err
    body = await _parse(request, _BaseBody)
    if isinstance(body, JSONResponse):
        return body
    rt = get_runtime(request)
    updated = await update_base(
        rt.db, base_id, name=body.name, description=body.description, now=rt.now_dt()
    )
    return JSONResponse({"ok": True}) if updated else _error("Knowledge base not found", 404)


@router.delete("/api/admin/kb/bases/{base_id}")
async def api_admin_delete_base(request: Request, base_id: str) -> JSONResponse:
    if (auth_err := await authorize_admin(request, "kb:write")) is not None:
        return auth_err
    try:
        deleted = await delete_base(get_runtime(request).db, base_id)
    except KnowledgeBaseError as exc:
        return _error(str(exc), 409)
    return JSONResponse({"ok": True}) if deleted else _error("Knowledge base not found", 404)


@router.post("/api/admin/kb/bases/{base_id}/copy")
async def api_admin_copy_docs(request: Request, base_id: str) -> JSONResponse:
    """Fill a base with copies of documents from other bases."""
    if (auth_err := await authorize_admin(request, "kb:write")) is not None:
        return auth_err
    body = await _parse(request, _CopyBody)
    if isinstance(body, JSONResponse):
        return body
    rt = get_runtime(request)
    try:
        result = await copy_docs(
            rt.db,
            rt.kv,
            rt.vector_store,
            rt.get_embeddings(),
            base_id=base_id,
            source_ids=body.source_ids,
            now=rt.now_dt(),
        )
    except KnowledgeBaseError as exc:
        return _error(str(exc))
    except Exception as exc:  # noqa: BLE001
        logger.warning("copying documents into %s failed: %s", base_id, exc)
        return _error(str(exc), 500)
    return JSONResponse(
        {"copied": result.copied, "skipped": result.skipped, "notFound": result.not_found}
    )
