"""Admin conversation inspection & resolution routes (3 endpoints)."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from app.conversations.store import (
    AdminPatchConversationRequest,
    get_conversation_detail_for_admin,
    list_conversation_connections,
    list_conversations_for_admin,
    patch_conversation_for_admin,
)
from app.notify.email import get_email_notification_status
from app.routes import authorize_admin, get_runtime

router = APIRouter()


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

    return JSONResponse({"ok": True, "conversation": updated})
