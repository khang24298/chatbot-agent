"""Admin conversation inspection, resolution, live multi-channel reply & human takeover routes."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.channels.base import ChannelContext, ChannelSendError
from app.channels.store import (
    WEBSITE,
    chat_id_from_session_id,
    decrypt_credentials,
    get_connection,
    get_contact,
    set_contact_bot_pause,
)
from app.channels.text import split_message
from app.conversations.store import (
    AdminPatchConversationRequest,
    get_conversation_detail_for_admin,
    iso_utc,
    list_conversation_connections,
    list_conversations_for_admin,
    patch_conversation_for_admin,
    record_admin_reply,
)
from app.notify.email import get_email_notification_status
from app.roles.types import DEFAULT_GUEST_ROLE_ID
from app.routes import authorize_admin, get_runtime
from app.routes.channels import get_worker
from app.storage.db import Database

router = APIRouter()

INDEFINITE_PAUSE_ISO = "9999-12-31T23:59:59.000Z"


class AdminChannelReplyRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    markdown: str = Field(..., min_length=1, max_length=8000)
    pause_minutes: int | None = Field(default=60, ge=0, le=10080, alias="pauseMinutes")


class AdminBotPauseRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    paused: bool
    minutes: int | None = Field(default=60, ge=1, le=10080)


def _enrich_conversation_capabilities(registry: Any, conv: dict[str, Any]) -> None:
    conn_id = str(conv.get("connectionId") or "")
    channel_type = str(conv.get("channel") or "")
    adapter = registry.get(channel_type) if conn_id and conn_id != WEBSITE else None
    conv["canReply"] = adapter is not None
    conv["maxReplyChars"] = adapter.max_text_chars if adapter is not None else 2000
    conv["richFormat"] = adapter.rich_format if adapter is not None else "plain"


async def _attach_effective_roles(db: Database, conversations: list[dict[str, Any]]) -> None:
    """Resolve current effectiveRoleId in bulk without N+1 queries."""
    if not conversations:
        return

    conn_ids = sorted(
        {
            str(conv["connectionId"]).strip()
            for conv in conversations
            if conv.get("connectionId") and str(conv["connectionId"]).strip()
        }
    )
    conn_defaults: dict[str, str] = {}
    if conn_ids:
        placeholders = ",".join("?" for _ in conn_ids)
        rows = await db.fetchall(
            f"SELECT id, default_role_id FROM channel_connections WHERE id IN ({placeholders})",
            conn_ids,
        )
        conn_defaults = {
            str(row["id"]): str(row.get("default_role_id") or DEFAULT_GUEST_ROLE_ID) for row in rows
        }

    override_conn_ids: set[str] = set()
    override_user_ids: set[str] = set()
    for conv in conversations:
        conn_id = str(conv.get("connectionId") or "").strip()
        raw_user_id = conv.get("externalUserId")
        user_id = raw_user_id.strip() if isinstance(raw_user_id, str) else ""
        if conn_id and user_id:
            override_conn_ids.add(conn_id)
            override_user_ids.add(user_id)

    overrides: dict[tuple[str, str], str] = {}
    if override_conn_ids and override_user_ids:
        c_list = sorted(override_conn_ids)
        u_list = sorted(override_user_ids)
        c_ph = ",".join("?" for _ in c_list)
        u_ph = ",".join("?" for _ in u_list)
        override_rows = await db.fetchall(
            f"""SELECT connection_id, user_id, role_id
                FROM channel_user_roles
                WHERE connection_id IN ({c_ph}) AND user_id IN ({u_ph})""",
            (*c_list, *u_list),
        )
        overrides = {
            (str(row["connection_id"]), str(row["user_id"])): str(row["role_id"])
            for row in override_rows
        }

    for conv in conversations:
        conv.setdefault("externalUserId", None)
        conv.setdefault("lastRoleId", None)
        conn_id = str(conv.get("connectionId") or "").strip()
        raw_user_id = conv.get("externalUserId")
        user_id = raw_user_id.strip() if isinstance(raw_user_id, str) else ""
        if conn_id and user_id and (conn_id, user_id) in overrides:
            effective = overrides[(conn_id, user_id)]
        elif conn_id in conn_defaults:
            effective = conn_defaults[conn_id]
        else:
            effective = str(conv.get("lastRoleId") or DEFAULT_GUEST_ROLE_ID)
        conv["effectiveRoleId"] = effective


@router.get("/api/admin/conversations")
async def api_admin_list_conversations(
    request: Request,
    status: str = "all",
    connection: str | None = None,
    q: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "conversations:read")
    if auth_err is not None:
        return auth_err

    filter_val = status if status in ("all", "flagged", "open", "resolved") else "all"
    listing = await list_conversations_for_admin(
        rt.db,
        status=filter_val,
        connection_id=connection,
        search=q,
        limit=limit,
        offset=offset,
    )
    registry = get_worker(request).registry
    await _attach_effective_roles(rt.db, listing["conversations"])
    for conv in listing["conversations"]:
        _enrich_conversation_capabilities(registry, conv)
    return JSONResponse(
        {
            "filter": filter_val,
            "total": listing["total"],
            "flaggedCount": listing["flaggedCount"],
            "emailNotification": get_email_notification_status(rt.config),
            "connections": await list_conversation_connections(rt.db),
            "conversations": listing["conversations"],
        }
    )


@router.get("/api/admin/conversations/{session_id}")
async def api_admin_get_conversation(request: Request, session_id: str) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "conversations:read", audit_read=True)
    if auth_err is not None:
        return auth_err

    detail = await get_conversation_detail_for_admin(rt.db, session_id)
    if detail is None:
        return JSONResponse({"error": "Conversation not found"}, status_code=404)

    await _attach_effective_roles(rt.db, [detail["conversation"]])
    _enrich_conversation_capabilities(get_worker(request).registry, detail["conversation"])
    return JSONResponse(detail)


@router.patch("/api/admin/conversations/{session_id}")
async def api_admin_patch_conversation(request: Request, session_id: str) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "conversations:write")
    if auth_err is not None:
        return auth_err

    try:
        raw = await request.json()
        parsed = AdminPatchConversationRequest.model_validate(raw)
    except (ValueError, ValidationError):
        return JSONResponse({"error": "Invalid JSON body"}, status_code=400)

    updated = await patch_conversation_for_admin(
        rt.db,
        session_id=session_id,
        patch=parsed,
        now=rt.now_dt(),
    )
    if updated is None:
        return JSONResponse({"error": "Conversation not found"}, status_code=404)

    await _attach_effective_roles(rt.db, [updated])
    _enrich_conversation_capabilities(get_worker(request).registry, updated)
    return JSONResponse({"ok": True, "conversation": updated})


@router.post("/api/admin/conversations/{session_id}/reply")
async def api_admin_reply_conversation(request: Request, session_id: str) -> JSONResponse:
    """Push a live human-admin reply out through the conversation's channel adapter."""
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "conversations:write")
    if auth_err is not None:
        return auth_err

    try:
        raw = await request.json()
        if not isinstance(raw, dict):
            return JSONResponse({"error": "Invalid JSON body"}, status_code=400)
        parsed = AdminChannelReplyRequest.model_validate(raw)
    except (ValueError, ValidationError):
        return JSONResponse({"error": "Invalid reply payload"}, status_code=400)

    markdown = parsed.markdown.strip()
    if not markdown:
        return JSONResponse({"error": "Invalid reply payload"}, status_code=400)

    detail = await get_conversation_detail_for_admin(rt.db, session_id)
    if detail is None:
        return JSONResponse({"error": "Conversation not found"}, status_code=404)

    conv = detail["conversation"]
    connection_id = str(conv.get("connectionId") or "")
    if not connection_id or connection_id == WEBSITE:
        return JSONResponse(
            {"error": "Live push reply is only supported for connected channel conversations."},
            status_code=400,
        )

    connection = await get_connection(rt.db, connection_id)
    if connection is None:
        return JSONResponse({"error": "Channel connection not found."}, status_code=404)
    if not connection.enabled:
        return JSONResponse({"error": "Channel connection is disabled."}, status_code=503)

    adapter = get_worker(request).registry.get(connection.adapter)
    if adapter is None:
        return JSONResponse(
            {"error": f'Channel adapter "{connection.adapter}" is not available.'},
            status_code=503,
        )

    chat_id = chat_id_from_session_id(connection.id, session_id)
    if chat_id is None:
        return JSONResponse({"error": "Could not resolve channel chat ID."}, status_code=400)

    try:
        credentials, webhook_secret = decrypt_credentials(rt.config, connection)
    except Exception:  # noqa: BLE001
        return JSONResponse(
            {"error": "Channel credentials could not be decrypted."},
            status_code=503,
        )

    formatted = adapter.format_reply(markdown)
    if not formatted:
        return JSONResponse(
            {"error": "Message text is empty after formatting."},
            status_code=400,
        )

    chunks = split_message(formatted, adapter.max_text_chars)
    ctx = ChannelContext(
        connection_id=connection.id,
        credentials=credentials,
        webhook_secret=webhook_secret,
        http=rt.http_client,
    )

    sent_chunks = 0
    try:
        for chunk in chunks:
            await adapter.send_text(ctx, chat_id, chunk)
            sent_chunks += 1
    except ChannelSendError as exc:
        status = 429 if exc.quota_exceeded else 502
        return JSONResponse(
            {
                "error": f"Failed to push message ({sent_chunks}/{len(chunks)} chunks sent): {exc}",
                "chunksSent": sent_chunks,
            },
            status_code=status,
        )
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(
            {
                "error": f"Failed to push message ({sent_chunks}/{len(chunks)} chunks sent): {exc}",
                "chunksSent": sent_chunks,
            },
            status_code=502,
        )

    now = rt.now_dt()
    saved_message = await record_admin_reply(
        rt.db,
        session_id=session_id,
        message_id=str(uuid.uuid4()),
        content=markdown,
        now=now,
    )

    contact = await get_contact(rt.db, connection.id, chat_id)
    bot_paused_until = contact.bot_paused_until
    # Distinguish explicit `"pauseMinutes": null` (indefinite) vs omitted (default 60) vs `0` (keep).
    pause_specified = "pauseMinutes" in raw or "pause_minutes" in raw
    pause_val = parsed.pause_minutes if pause_specified else 60
    if pause_val != 0:
        bot_paused_until = (
            INDEFINITE_PAUSE_ISO
            if pause_val is None
            else iso_utc(now + timedelta(minutes=pause_val))
        )
        await set_contact_bot_pause(rt.db, connection.id, chat_id, bot_paused_until)

    return JSONResponse(
        {
            "ok": True,
            "message": saved_message,
            "chunksSent": sent_chunks,
            "formattedText": formatted,
            "plainText": formatted,
            "richFormat": adapter.rich_format,
            "botPausedUntil": bot_paused_until,
        }
    )


@router.post("/api/admin/conversations/{session_id}/bot-pause")
async def api_admin_bot_pause_conversation(request: Request, session_id: str) -> JSONResponse:
    """Pause or resume AI auto-replies for a channel conversation (human takeover)."""
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "conversations:write")
    if auth_err is not None:
        return auth_err

    try:
        raw = await request.json()
        if not isinstance(raw, dict):
            return JSONResponse({"error": "Invalid JSON body"}, status_code=400)
        parsed = AdminBotPauseRequest.model_validate(raw)
    except (ValueError, ValidationError):
        return JSONResponse({"error": "Invalid bot-pause payload"}, status_code=400)

    detail = await get_conversation_detail_for_admin(rt.db, session_id)
    if detail is None:
        return JSONResponse({"error": "Conversation not found"}, status_code=404)

    conv = detail["conversation"]
    connection_id = str(conv.get("connectionId") or "")
    if not connection_id or connection_id == WEBSITE:
        return JSONResponse(
            {"error": "Bot pause is only supported for connected channel conversations."},
            status_code=400,
        )

    chat_id = chat_id_from_session_id(connection_id, session_id)
    if chat_id is None:
        return JSONResponse({"error": "Could not resolve channel chat ID."}, status_code=400)

    now = rt.now_dt()
    if not parsed.paused:
        bot_paused_until: str | None = None
    elif "minutes" in raw and parsed.minutes is None:
        bot_paused_until = INDEFINITE_PAUSE_ISO
    else:
        bot_paused_until = iso_utc(now + timedelta(minutes=parsed.minutes or 60))

    await set_contact_bot_pause(rt.db, connection_id, chat_id, bot_paused_until)
    return JSONResponse({"ok": True, "botPausedUntil": bot_paused_until})
