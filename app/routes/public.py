"""Public chat, session, feedback, health, and widget routes (5 endpoints)."""

from __future__ import annotations

import contextlib
import json
import logging
import re
import uuid
from collections.abc import AsyncIterator
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field, ValidationError

from app.agent.handoff_guard import contains_phone_number
from app.agent.loop import (
    MAX_HISTORY_MESSAGES,
    ChatHistoryMessage,
    SupportAgentInput,
    SupportAgentResult,
    run_support_agent,
    run_support_agent_stream,
)
from app.cache.exact_cache import get_active_kb_version
from app.conversations.lead_memory import update_lead_state_for_turn
from app.conversations.store import (
    mark_conversation_notified,
    purge_caches_on_negative_feedback,
    record_conversation_turn,
    record_message_feedback,
)
from app.llm.types import ImageAttachment, SupportLang
from app.notify.email import (
    FlaggedConversationAlert,
    LeadAlert,
    notify_lead_once,
    send_flagged_conversation_alert,
)
from app.routes import get_runtime
from app.security.middleware import (
    check_daily_token_budget,
    check_rate_limit,
    extract_bearer_token,
    extract_client_ip,
    sign_session_token,
    verify_session_token,
    verify_turnstile_token,
)
from app.tools.build_handoff_card import handoff_card_to_api_dict

logger = logging.getLogger(__name__)
router = APIRouter()

MAX_IMAGES_PER_MESSAGE = 3
MAX_IMAGE_BASE64_CHARS = 2_000_000
MAX_TOTAL_IMAGES_BASE64_CHARS = 4_000_000
_ALLOWED_IMAGE_MIMES = frozenset({"image/png", "image/jpeg", "image/webp"})
_BASE64_RE = re.compile(r"^[A-Za-z0-9+/]+={0,2}$")


class SessionBody(BaseModel):
    lang: SupportLang = "vi"
    turnstile_token: str | None = Field(default=None, alias="turnstileToken")


class ChatHistoryItemBody(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=2000)


class ImageAttachmentBody(BaseModel):
    mime_type: str = Field(..., alias="mimeType")
    data: str


class ChatBody(BaseModel):
    message: str = Field(default="", max_length=2000)
    lang: SupportLang | None = None
    history: list[ChatHistoryItemBody] | None = Field(default=None, max_length=MAX_HISTORY_MESSAGES)
    images: list[ImageAttachmentBody] | None = None


class FeedbackBody(BaseModel):
    message_id: str = Field(..., alias="messageId", min_length=4, max_length=128)
    rating: Literal["up", "down"]
    note: str | None = Field(default=None, max_length=1000)


def _validate_images(
    raw_images: list[ImageAttachmentBody] | None,
) -> tuple[list[ImageAttachment] | None, str | None]:
    if not raw_images:
        return None, None
    if len(raw_images) > MAX_IMAGES_PER_MESSAGE:
        return None, f"At most {MAX_IMAGES_PER_MESSAGE} images are allowed per message."

    total_chars = 0
    validated: list[ImageAttachment] = []
    for idx, img in enumerate(raw_images):
        mime = img.mime_type.strip().lower()
        if mime not in _ALLOWED_IMAGE_MIMES:
            return None, f"Image #{idx + 1} has unsupported MIME type '{mime}'."

        b64 = img.data.strip()
        if not b64 or len(b64) % 4 != 0 or not _BASE64_RE.match(b64):
            return None, f"Image #{idx + 1} has invalid base64 data."

        if len(b64) > MAX_IMAGE_BASE64_CHARS:
            return None, f"Image #{idx + 1} exceeds per-image size limit."

        total_chars += len(b64)
        if total_chars > MAX_TOTAL_IMAGES_BASE64_CHARS:
            return None, "Total attached images payload exceeds maximum size limit."

        validated.append(
            ImageAttachment(
                mime_type=mime,  # type: ignore[arg-type]
                data=b64,
            )
        )
    return validated, None


@router.get("/widget.js")
async def get_widget_js(request: Request) -> Response:
    rt = get_runtime(request)
    widget_path = rt.static_dir / "widget.js"
    if not widget_path.is_file():
        return JSONResponse({"error": "widget.js not found"}, status_code=404)
    return Response(
        content=widget_path.read_text(encoding="utf-8"),
        media_type="application/javascript; charset=utf-8",
        headers={"Cache-Control": "public, max-age=300"},
    )


@router.get("/api/health")
async def get_health(request: Request) -> JSONResponse:
    rt = get_runtime(request)
    kb_version = "v0"
    with contextlib.suppress(Exception):
        kb_version = await get_active_kb_version(rt.kv, rt.db)

    return JSONResponse(
        {
            "status": "ok",
            "service": "local-mcp-support-agent",
            "runtime": "python-fastapi-sqlite",
            "provider": rt.config.llm_provider,
            "embeddingProvider": rt.config.embedding_provider,
            "kbVersion": kb_version,
            "timestamp": rt.now_dt().isoformat().replace("+00:00", "Z"),
        }
    )


@router.post("/api/chat/session")
async def post_chat_session(request: Request) -> JSONResponse:
    rt = get_runtime(request)
    if not rt.config.session_hmac_secret:
        return JSONResponse(
            {"error": "SESSION_HMAC_SECRET is not configured"},
            status_code=503,
        )

    lang: SupportLang = "vi"
    turnstile_token = request.headers.get("x-turnstile-token")
    try:
        raw = await request.json()
        if isinstance(raw, dict):
            parsed = SessionBody.model_validate(raw)
            lang = parsed.lang
            if parsed.turnstile_token:
                turnstile_token = parsed.turnstile_token
    except (ValueError, ValidationError):
        pass

    client_ip = extract_client_ip(
        request.headers,
        request.client.host if request.client else None,
    )

    ts_res = await verify_turnstile_token(
        secret_key=rt.config.turnstile_secret_key,
        token=turnstile_token,
        remote_ip=client_ip,
        client=rt.http_client,
    )
    if not ts_res.ok:
        return JSONResponse(
            {
                "error": "Bot verification failed",
                "reason": ts_res.reason,
                "errorCodes": ts_res.error_codes,
            },
            status_code=403,
        )

    signed = sign_session_token(
        secret=rt.config.session_hmac_secret,
        lang=lang,
        now_ms=rt.now_ms(),
    )
    return JSONResponse(
        {
            "token": signed.token,
            "sessionId": signed.payload.sid,
            "lang": signed.payload.lang,
            "expiresIn": signed.expires_in,
            "expiresAt": signed.expires_at,
            "turnstileRequired": bool(rt.config.turnstile_secret_key),
        }
    )


@router.post("/api/chat")
async def post_chat(request: Request, background_tasks: BackgroundTasks) -> Response:
    rt = get_runtime(request)
    token = extract_bearer_token(request.headers.get("authorization"))
    session = verify_session_token(
        token=token,
        secret=rt.config.session_hmac_secret,
        now_ms=rt.now_ms(),
    )
    if session is None:
        return JSONResponse(
            {"error": "Invalid or expired session token"},
            status_code=401,
        )

    client_ip = extract_client_ip(
        request.headers,
        request.client.host if request.client else None,
    )
    rl = await check_rate_limit(
        kv=rt.kv,
        ip=client_ip,
        limit_per_10_min=rt.config.rate_limit_per_10_min,
        limit_per_day=rt.config.rate_limit_per_day,
        now_ms=rt.now_ms(),
    )
    if not rl.allowed:
        return JSONResponse(
            {
                "error": "Rate limit exceeded",
                "window": rl.window,
                "retryAfterSeconds": rl.retry_after_seconds,
            },
            status_code=429,
            headers={"Retry-After": str(rl.retry_after_seconds)},
        )

    try:
        raw = await request.json()
        parsed = ChatBody.model_validate(raw)
    except (ValueError, ValidationError):
        return JSONResponse({"error": "Invalid chat request body"}, status_code=400)

    images, img_err = _validate_images(parsed.images)
    if img_err is not None:
        return JSONResponse({"error": img_err}, status_code=400)

    message_text = parsed.message.strip()
    if not message_text and not images:
        return JSONResponse(
            {"error": "Either message text or at least one image is required"},
            status_code=400,
        )

    lang: SupportLang = parsed.lang or session.lang
    history = (
        [ChatHistoryMessage(role=h.role, content=h.content) for h in parsed.history]
        if parsed.history
        else None
    )

    budget = await check_daily_token_budget(
        db=rt.db,
        daily_token_budget=rt.config.daily_token_budget,
        now=rt.now_dt(),
    )

    admin_base_url = str(request.base_url).rstrip("/")
    deps = rt.build_agent_deps()
    agent_input = SupportAgentInput(
        query=message_text,
        lang=lang,
        session_id=session.sid,
        history=history,
        images=images,
        budget_exceeded=budget.exceeded,
        admin_base_url=admin_base_url,
    )

    def _schedule_post_turn_bg(result: SupportAgentResult) -> None:
        now_dt = rt.now_dt()
        stage = result.decision.sales_stage if result.decision is not None else None
        background_tasks.add_task(
            update_lead_state_for_turn,
            rt.db,
            session_id=session.sid,
            user_text=message_text,
            assistant_text=result.answer,
            sales_stage=stage,
            now=now_dt,
        )
        if result.handoff_card is not None and result.layer == "l3":
            admin_url = f"{admin_base_url}/admin#conversations/{session.sid}"
            alert = LeadAlert(
                session_id=session.sid,
                intent=result.handoff_card.intent,
                title=result.handoff_card.title,
                summary=result.handoff_card.summary,
                user_message=message_text,
                admin_url=admin_url,
                timestamp=now_dt.isoformat().replace("+00:00", "Z"),
            )
            background_tasks.add_task(
                notify_lead_once,
                rt.config,
                rt.kv,
                alert,
                http_client=rt.http_client,
                force=contains_phone_number(message_text),
            )

    def _build_chat_payload(
        result: SupportAgentResult,
        assistant_msg_id: str,
    ) -> dict[str, Any]:
        return {
            "sessionId": session.sid,
            "messageId": assistant_msg_id,
            "answer": result.answer,
            "reply": result.answer,
            "lang": result.lang,
            "layer": result.layer,
            "kbVersion": result.kb_version,
            "sources": result.sources,
            "toolsUsed": result.tools_used,
            "handoffCard": (
                handoff_card_to_api_dict(result.handoff_card)
                if result.handoff_card is not None
                else None
            ),
            "usage": {
                "inputTokens": result.usage.input_tokens,
                "cachedInputTokens": result.usage.cached_input_tokens,
                "outputTokens": result.usage.output_tokens,
            },
            "finishReason": result.finish_reason,
            "stepsUsed": result.steps_used,
            "escalated": result.escalated,
            "budgetExceeded": budget.exceeded,
            "providerUsed": result.provider_used,
            "provider": result.provider_used,
            "modelUsed": result.model_used,
            "model": result.model_used,
            "routeId": result.route_id,
            "fallbackUsed": result.fallback_used,
            "rateLimit": {
                "remaining10m": rl.remaining_10m,
                "remainingDay": rl.remaining_day,
            },
        }

    stream_param = (request.query_params.get("stream") or "").strip().lower()
    accept_header = (request.headers.get("accept") or "").lower()
    wants_stream = stream_param in ("1", "true") or "text/event-stream" in accept_header

    if wants_stream:
        user_msg_id = str(uuid.uuid4())
        assistant_msg_id = str(uuid.uuid4())

        def _format_sse(event_name: str, data: dict[str, Any]) -> str:
            return f"event: {event_name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

        async def _sse_generator() -> AsyncIterator[str]:
            final_result: SupportAgentResult | None = None
            try:
                async for ev in run_support_agent_stream(agent_input, deps):
                    if ev.type == "status":
                        yield _format_sse(
                            "status",
                            {"phase": ev.phase or "", "message": ev.message or ""},
                        )
                    elif ev.type == "delta":
                        yield _format_sse("delta", {"text": ev.text or ""})
                    elif ev.type == "done" and ev.result is not None:
                        final_result = ev.result

                if final_result is not None:
                    await record_conversation_turn(
                        rt.db,
                        session_id=session.sid,
                        lang=final_result.lang,
                        user_message_id=user_msg_id,
                        assistant_message_id=assistant_msg_id,
                        user_content=message_text,
                        image_count=len(images) if images else 0,
                        assistant_content=final_result.answer,
                        layer=final_result.layer,
                        provider=final_result.provider_used,
                        model=final_result.model_used,
                        fallback_used=final_result.fallback_used,
                        sources=final_result.sources,
                        tools_used=final_result.tools_used,
                        decision_json=(
                            json.dumps(final_result.decision.to_api_dict(), ensure_ascii=False)
                            if final_result.decision is not None
                            else None
                        ),
                        tier_used=final_result.tier_used,
                        est_cost_usd=final_result.est_cost_usd,
                        sales_stage=(
                            final_result.decision.sales_stage
                            if final_result.decision is not None
                            else None
                        ),
                        now=rt.now_dt(),
                    )
                    _schedule_post_turn_bg(final_result)
                    yield _format_sse(
                        "done",
                        _build_chat_payload(final_result, assistant_msg_id),
                    )
            except Exception as exc:  # noqa: BLE001
                logger.warning("chat-stream: error during SSE stream: %s", exc)
                yield _format_sse("error", {"error": str(exc) or "Streaming error"})

        return StreamingResponse(
            _sse_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "X-Content-Type-Options": "nosniff",
            },
            background=background_tasks,
        )

    result = await run_support_agent(agent_input, deps)

    user_msg_id = str(uuid.uuid4())
    assistant_msg_id = str(uuid.uuid4())
    await record_conversation_turn(
        rt.db,
        session_id=session.sid,
        lang=lang,
        user_message_id=user_msg_id,
        assistant_message_id=assistant_msg_id,
        user_content=message_text,
        image_count=len(images) if images else 0,
        assistant_content=result.answer,
        layer=result.layer,
        provider=result.provider_used,
        model=result.model_used,
        fallback_used=result.fallback_used,
        sources=result.sources,
        tools_used=result.tools_used,
        decision_json=(
            json.dumps(result.decision.to_api_dict(), ensure_ascii=False)
            if result.decision is not None
            else None
        ),
        tier_used=result.tier_used,
        est_cost_usd=result.est_cost_usd,
        sales_stage=result.decision.sales_stage if result.decision is not None else None,
        now=rt.now_dt(),
    )
    _schedule_post_turn_bg(result)

    return JSONResponse(_build_chat_payload(result, assistant_msg_id))


@router.post("/api/chat/feedback")
async def post_chat_feedback(request: Request) -> JSONResponse:
    rt = get_runtime(request)
    token = extract_bearer_token(request.headers.get("authorization"))
    session = verify_session_token(
        token=token,
        secret=rt.config.session_hmac_secret,
        now_ms=rt.now_ms(),
    )
    if session is None:
        return JSONResponse(
            {"error": "Invalid or expired session token"},
            status_code=401,
        )

    try:
        raw = await request.json()
        parsed = FeedbackBody.model_validate(raw)
    except (ValueError, ValidationError):
        return JSONResponse({"error": "Invalid feedback payload"}, status_code=400)

    res = await record_message_feedback(
        rt.db,
        session_id=session.sid,
        message_id=parsed.message_id,
        rating=parsed.rating,
        note=parsed.note,
        now=rt.now_dt(),
    )
    if res.not_found:
        return JSONResponse({"error": "Message not found"}, status_code=404)
    if res.forbidden or not res.ok:
        return JSONResponse({"error": "Message does not belong to this session"}, status_code=403)

    # Anti-poisoning cache auto-purge on negative rating (`down`)
    if parsed.rating == "down" and res.user_question:
        purge_lang: SupportLang = "en" if res.lang == "en" else "vi"
        with contextlib.suppress(Exception):
            await purge_caches_on_negative_feedback(
                rt.db,
                rt.kv,
                rt.vector_store,
                lang=purge_lang,
                user_question=res.user_question,
            )

    notified = False
    if res.should_notify:
        admin_url = f"{str(request.base_url).rstrip('/')}/admin#conversations/{session.sid}"
        alert_res = await send_flagged_conversation_alert(
            rt.config,
            FlaggedConversationAlert(
                session_id=session.sid,
                message_id=parsed.message_id,
                lang=res.lang or session.lang,
                rating=parsed.rating,
                user_question=res.user_question or "",
                assistant_answer=res.assistant_answer or "",
                timestamp=rt.now_dt().isoformat().replace("+00:00", "Z"),
                note=parsed.note,
                provider=res.provider,
                model=res.model,
                admin_url=admin_url,
            ),
            http_client=rt.http_client,
        )
        notified = alert_res.sent
        if notified:
            await mark_conversation_notified(rt.db, session.sid, now=rt.now_dt())

    return JSONResponse(
        {
            "ok": True,
            "messageId": parsed.message_id,
            "rating": parsed.rating,
            "flagged": res.flagged,
            "notified": notified,
            "alertDispatched": notified,
        }
    )
