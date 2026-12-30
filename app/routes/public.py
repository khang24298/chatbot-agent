"""Public chat, session, feedback, health, and widget routes (5 endpoints)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import uuid
from collections.abc import AsyncIterator
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field, ValidationError

from app.agent.contacts import official_contacts
from app.agent.loop import (
    MAX_HISTORY_MESSAGES,
    SupportAgentInput,
    SupportAgentResult,
    run_support_agent,
    run_support_agent_stream,
)
from app.agent.profile import PROFILE_HISTORY_MESSAGES, WEB_SEARCH_TOOL_NAME
from app.cache.answer_version import resolve_answer_cache_version
from app.cache.exact_cache import delete_exact_cache, get_active_kb_version
from app.cache.semantic_cache import purge_semantic_cache_by_query
from app.channels.bot import ResolvedBot, resolve_bot
from app.channels.registry import WEBSITE
from app.channels.store import Connection, get_connection
from app.conversations.store import (
    ConversationOrigin,
    get_recent_history,
    mark_conversation_notified,
    record_message_feedback,
)
from app.conversations.turns import (
    keep_unanswered,
    notify_lead_for_turn,
    record_agent_turn,
    to_chat_history,
)
from app.learning.proactive import trigger_widget_proactive_followup
from app.learning.signals import capture_implicit_turn_signal
from app.llm.types import ImageAttachment, SupportLang
from app.notify.email import (
    FlaggedConversationAlert,
    send_flagged_conversation_alert,
)
from app.routes import AppRuntime, get_runtime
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
from app.tools.web_search import resolve_web_search_key

logger = logging.getLogger(__name__)

# Below Docker's default 10 s stop grace period.
SHUTDOWN_DRAIN_SECONDS = 8.0


@contextlib.asynccontextmanager
async def _drain_background_tasks(app: FastAPI) -> AsyncIterator[None]:
    """On shutdown let detached turns finish; runs before the app lifespan closes the DB."""
    yield
    tasks: set[asyncio.Task[Any]] = app.state.runtime._bg_tasks
    loop = asyncio.get_running_loop()
    deadline = loop.time() + SHUTDOWN_DRAIN_SECONDS
    # Re-read the live set each round: a finishing turn may schedule more work.
    while tasks and (remaining := deadline - loop.time()) > 0:
        await asyncio.wait(set(tasks), timeout=remaining)
    leftover = set(tasks)
    for task in leftover:
        task.cancel()
    await asyncio.gather(*leftover, return_exceptions=True)


router = APIRouter(lifespan=_drain_background_tasks)

MAX_IMAGES_PER_MESSAGE = 3
MAX_IMAGE_BASE64_CHARS = 2_000_000
MAX_TOTAL_IMAGES_BASE64_CHARS = 4_000_000
_ALLOWED_IMAGE_MIMES = frozenset({"image/png", "image/jpeg", "image/webp"})
_STREAM_ERROR_MESSAGES: dict[SupportLang, str] = {
    "vi": "Hệ thống đang gặp sự cố. Vui lòng thử lại sau ít phút.",
    "en": "Something went wrong. Please try again in a few minutes.",
}
_BASE64_RE = re.compile(r"^[A-Za-z0-9+/]+={0,2}$")


class SessionBody(BaseModel):
    lang: SupportLang = "vi"
    turnstile_token: str | None = Field(default=None, alias="turnstileToken")


class ImageAttachmentBody(BaseModel):
    mime_type: str = Field(..., alias="mimeType")
    data: str


class ChatBody(BaseModel):
    message: str = Field(default="", max_length=2000)
    lang: SupportLang | None = None
    # Sent by older widgets and ignored: a client could forge what the assistant said.
    history: Any = None
    images: list[ImageAttachmentBody] | None = None


class FeedbackBody(BaseModel):
    message_id: str = Field(..., alias="messageId", min_length=4, max_length=128)
    rating: Literal["up", "down"]
    note: str | None = Field(default=None, max_length=1000)


class ProactiveBody(BaseModel):
    last_message_id: str = Field(..., alias="lastMessageId", min_length=4, max_length=128)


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
        rt.config.trusted_proxies,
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


async def _website_bot(rt: AppRuntime, session_id: str) -> tuple[Connection, ResolvedBot]:
    """Who answers in the website chat, and how."""
    website = await get_connection(rt.db, WEBSITE)
    if website is None:
        raise RuntimeError("The website connection is missing from the database")
    return website, await resolve_bot(rt.db, website, session_id=session_id)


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
        rt.config.trusted_proxies,
    )
    website, bot = await _website_bot(rt, session.sid)
    policy = bot.execution_policy
    limit_10m = (
        policy.rate_limit_per_10_min
        if policy.rate_limit_per_10_min is not None
        else rt.config.rate_limit_per_10_min
    )
    limit_day = (
        policy.rate_limit_per_day
        if policy.rate_limit_per_day is not None
        else rt.config.rate_limit_per_day
    )
    rl = await check_rate_limit(
        kv=rt.kv,
        ip=client_ip,
        limit_per_10_min=limit_10m,
        limit_per_day=limit_day,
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
    origin = ConversationOrigin(agent_id=website.agent_id, role_id=bot.role.id)
    own_contacts = official_contacts(bot.persona).all()
    history = to_chat_history(
        await get_recent_history(
            rt.db,
            session.sid,
            PROFILE_HISTORY_MESSAGES if bot.profile else MAX_HISTORY_MESSAGES,
            agent_id=website.agent_id,
            policy_scope=bot.principal.cache_scope,
        )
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
        defer_post_turn=True,
        principal=bot.principal,
        profile=bot.profile,
        persona=bot.persona,
        channel_notes=bot.channel_notes,
        execution_policy=bot.execution_policy,
    )

    async def _send_lead_alert(result: SupportAgentResult) -> None:
        await notify_lead_for_turn(
            rt,
            result,
            session_id=session.sid,
            origin=origin,
            user_text=message_text,
            base_url=admin_base_url,
            own_contacts=own_contacts,
        )

    user_msg_id = str(uuid.uuid4())
    assistant_msg_id = str(uuid.uuid4())

    async def _record_turn(result: SupportAgentResult) -> None:
        # Saved before the reply is final, so the customer's next turn already sees it.
        await record_agent_turn(
            rt,
            result,
            session_id=session.sid,
            origin=origin,
            user_message_id=user_msg_id,
            assistant_message_id=assistant_msg_id,
            user_text=message_text,
            image_count=len(images) if images else 0,
            own_contacts=own_contacts,
        )
        with contextlib.suppress(Exception):
            await rt.db.execute(
                "UPDATE conversation_messages SET policy_scope = ? "
                "WHERE id IN (?, ?) AND policy_scope IS NULL",
                (bot.principal.cache_scope, user_msg_id, assistant_msg_id),
                commit=True,
            )
        await capture_implicit_turn_signal(
            rt.db,
            session_id=session.sid,
            user_text=message_text,
            trigger_message_id=user_msg_id,
            current_assistant_message_id=assistant_msg_id,
            lang=result.lang,
            channel="website",
            decision=result.decision,
            understanding=result.turn_plan.understanding if result.turn_plan else None,
            now=rt.now_dt(),
        )

    async def _keep_unanswered() -> None:
        await keep_unanswered(
            rt,
            session_id=session.sid,
            origin=origin,
            lang=lang,
            user_message_id=user_msg_id,
            user_text=message_text or "[Khách gửi kèm ảnh]",
            reason="Bot gặp lỗi, chưa trả lời được tin này.",
            base_url=admin_base_url,
            own_contacts=own_contacts,
        )
        with contextlib.suppress(Exception):
            await rt.db.execute(
                "UPDATE conversation_messages SET policy_scope = ? "
                "WHERE id = ? AND policy_scope IS NULL",
                (bot.principal.cache_scope, user_msg_id),
                commit=True,
            )

    def _build_chat_payload(result: SupportAgentResult) -> dict[str, Any]:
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

        def _format_sse(event_name: str, data: dict[str, Any]) -> str:
            return f"event: {event_name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

        frames: asyncio.Queue[str | None] = asyncio.Queue()

        async def _run_turn() -> None:
            result: SupportAgentResult | None = None
            try:
                async for ev in run_support_agent_stream(agent_input, deps):
                    if ev.type == "status":
                        frames.put_nowait(
                            _format_sse(
                                "status",
                                {"phase": ev.phase or "", "message": ev.message or ""},
                            )
                        )
                    elif ev.type == "delta":
                        frames.put_nowait(_format_sse("delta", {"text": ev.text or ""}))
                    elif ev.type == "done" and ev.result is not None:
                        result = ev.result

                if result is not None:
                    await _record_turn(result)
                    frames.put_nowait(_format_sse("done", _build_chat_payload(result)))
            except Exception as exc:  # noqa: BLE001
                logger.warning("chat-stream: error during SSE stream: %s", exc)
                frames.put_nowait(
                    _format_sse(
                        "error",
                        {
                            "error": "internal_error",
                            "message": _STREAM_ERROR_MESSAGES[lang],
                        },
                    )
                )
            finally:
                frames.put_nowait(None)

            if result is not None:
                await _send_lead_alert(result)
            else:
                await _keep_unanswered()

        async def _sse_generator() -> AsyncIterator[str]:
            while (frame := await frames.get()) is not None:
                yield frame

        # Detached from the response: a customer who leaves their phone number and closes the
        # tab must still be recorded and reported to the owner.
        rt.schedule_background(_run_turn())

        return StreamingResponse(
            _sse_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "X-Content-Type-Options": "nosniff",
            },
        )

    try:
        result = await run_support_agent(agent_input, deps)
    except Exception:
        await _keep_unanswered()
        raise

    await _record_turn(result)
    background_tasks.add_task(_send_lead_alert, result)

    return JSONResponse(_build_chat_payload(result))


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
        notify_on_rating=rt.config.admin_notify_on_rating,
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
            _, bot = await _website_bot(rt, session.sid)
            policy = bot.execution_policy
            web_search_enabled = bool(await resolve_web_search_key(rt.db, rt.config)) and (
                policy.allowed_tools is None or WEB_SEARCH_TOOL_NAME in policy.allowed_tools
            )
            cache_version = await resolve_answer_cache_version(
                rt.kv,
                rt.db,
                bot.principal,
                web_search=web_search_enabled,
                persona=bot.persona,
                channel_notes=bot.channel_notes,
                role_version=policy.role_version,
                agent_config_version=bot.profile.version if bot.profile is not None else None,
            )
            question = res.user_question.strip()
            if question:
                await asyncio.gather(
                    delete_exact_cache(
                        rt.kv,
                        kb_version=cache_version,
                        lang=purge_lang,
                        query=question,
                    ),
                    purge_semantic_cache_by_query(
                        rt.db,
                        rt.vector_store,
                        kb_version=cache_version,
                        lang=purge_lang,
                        query=question,
                    ),
                    return_exceptions=True,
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


@router.post("/api/chat/proactive")
async def post_proactive(request: Request) -> Response:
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
        parsed = ProactiveBody.model_validate(raw)
    except (ValueError, ValidationError):
        return JSONResponse({"error": "Invalid proactive payload"}, status_code=400)

    result = await trigger_widget_proactive_followup(
        rt,
        session_id=session.sid,
        last_message_id=parsed.last_message_id,
        now=rt.now_dt(),
    )
    return JSONResponse(result)
