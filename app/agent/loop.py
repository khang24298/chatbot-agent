"""4-layer cost-defense funnel & agentic LLM loop (parity with src/agent/loop.ts)."""

from __future__ import annotations

import asyncio
import json
import logging
import unicodedata
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

import httpx
from pydantic import ValidationError

from app.agent.prompt import (
    OFFICIAL_SUPPORT_EMAIL,
    OFFICIAL_TELEGRAM_HANDLE,
    OFFICIAL_ZALO_PHONE,
    V1_TOOL_DEFINITIONS,
    build_dynamic_user_turn,
    build_static_system_message,
)
from app.cache.exact_cache import get_active_kb_version, get_exact_cache, put_exact_cache
from app.cache.semantic_cache import (
    NON_CACHEABLE_TOOLS,
    is_live_data_intent,
    lookup_semantic_cache,
    write_semantic_cache,
)
from app.config import AppConfig
from app.hot_data.resolver import get_bypass_hot_data_keywords, resolve_hot_data_for_turn
from app.hot_data.store import compose_cache_version, get_active_hot_version
from app.hot_data.types import ResolvedHotDataContext
from app.llm.embeddings import create_embedding_adapter
from app.llm.factory import create_llm_client_bundle, resolve_cache_key
from app.llm.fallback_router import FallbackLLMRouter
from app.llm.types import (
    EmbeddingAdapter,
    HandoffCard,
    ImageAttachment,
    LLMAdapter,
    LLMFinishReason,
    LLMMessage,
    LLMRequest,
    LLMResponse,
    LLMUsage,
    ProviderKind,
    RetrievedChunk,
    SupportLang,
    ToolCall,
)
from app.rag.retriever import HybridSearchResult, hybrid_search
from app.storage.db import Database
from app.storage.kv_store import KVStore
from app.storage.vector_store import VectorStore
from app.tools.build_handoff_card import (
    BuildHandoffCardArgs,
    create_static_handoff_card,
    execute_build_handoff_card,
)
from app.tools.diagnose_setup import DiagnoseSetupArgs, execute_diagnose_setup
from app.tools.get_hot_data import GetHotDataArgs, execute_get_hot_data
from app.tools.get_latest_release import GetLatestReleaseArgs, execute_get_latest_release
from app.tools.search_kb import SearchKbArgs, execute_search_kb

logger = logging.getLogger(__name__)

MAX_HISTORY_TURNS = 4  # up to 8 messages (user + assistant)
MAX_HISTORY_MESSAGES = MAX_HISTORY_TURNS * 2
DEFAULT_LLM_MAX_TOKENS = 2048
DEFAULT_LLM_TEMPERATURE = 0.2

AgentResponseLayer = Literal["l0", "l1", "l3", "budget_degraded"]


@dataclass(slots=True)
class ChatHistoryMessage:
    role: Literal["user", "assistant"]
    content: str


@dataclass(slots=True)
class SupportAgentInput:
    query: str
    lang: SupportLang
    history: Sequence[ChatHistoryMessage] | None = None
    images: Sequence[ImageAttachment] | None = None
    budget_exceeded: bool = False


@dataclass(slots=True)
class SupportAgentResult:
    answer: str
    lang: SupportLang
    layer: AgentResponseLayer
    kb_version: str
    sources: list[str]
    tools_used: list[str]
    handoff_card: HandoffCard | None
    usage: LLMUsage
    finish_reason: LLMFinishReason
    steps_used: int
    escalated: bool
    has_error: bool
    cache_score: float | None = None
    cache_written: bool | None = None
    provider_used: ProviderKind | None = None
    model_used: str | None = None
    route_id: str | None = None
    fallback_used: bool = False


@dataclass(slots=True)
class SupportAgentDeps:
    db: Database
    kv: KVStore
    vector_store: VectorStore
    embeddings: EmbeddingAdapter
    llm: LLMAdapter
    primary_model: str
    escalation_model: str
    config: AppConfig
    llm_router: FallbackLLMRouter | None = None
    wait_until: Callable[[Awaitable[Any]], None] | None = None
    http_client: httpx.AsyncClient | None = None
    now: Callable[[], datetime] | None = None
    _background_tasks: list[asyncio.Task[Any]] = field(default_factory=list)


def create_support_agent_deps(
    *,
    db: Database,
    kv: KVStore,
    vector_store: VectorStore,
    config: AppConfig,
    embeddings: EmbeddingAdapter | None = None,
    wait_until: Callable[[Awaitable[Any]], None] | None = None,
    http_client: httpx.AsyncClient | None = None,
    now: Callable[[], datetime] | None = None,
) -> SupportAgentDeps:
    bundle = create_llm_client_bundle(config, http_client=http_client)
    emb = embeddings or create_embedding_adapter(config, http_client=http_client)
    router = FallbackLLMRouter(
        db=db,
        config=config,
        http_client=http_client,
        now=now,
    )
    return SupportAgentDeps(
        db=db,
        kv=kv,
        vector_store=vector_store,
        embeddings=emb,
        llm=bundle.adapter,
        llm_router=router,
        primary_model=bundle.primary_model,
        escalation_model=bundle.escalation_model,
        config=config,
        wait_until=wait_until,
        http_client=http_client,
        now=now,
    )


def get_utc_day_key(now: datetime | None = None) -> str:
    dt = now.astimezone(UTC) if now is not None else datetime.now(UTC)
    return dt.strftime("%Y-%m-%d")


def estimate_cost_usd(usage: LLMUsage) -> float:
    """Rough blended USD cost estimate for reporting dashboards."""
    uncached_input = max(0, usage.input_tokens - usage.cached_input_tokens)
    input_cost = (uncached_input / 1_000_000) * 0.15
    cached_cost = (usage.cached_input_tokens / 1_000_000) * 0.015
    output_cost = (usage.output_tokens / 1_000_000) * 0.6
    return round(input_cost + cached_cost + output_cost, 8)


def empty_usage() -> LLMUsage:
    return LLMUsage(input_tokens=0, cached_input_tokens=0, output_tokens=0)


def _add_usage(target: LLMUsage, delta: LLMUsage | None) -> None:
    if delta is None:
        return
    target.input_tokens += max(0, delta.input_tokens or 0)
    target.cached_input_tokens += max(0, delta.cached_input_tokens or 0)
    target.output_tokens += max(0, delta.output_tokens or 0)


def trim_history(
    history: Sequence[ChatHistoryMessage] | None,
) -> list[ChatHistoryMessage]:
    if not history:
        return []
    valid = [
        ChatHistoryMessage(role=msg.role, content=msg.content.strip()[:1200])
        for msg in history
        if msg.role in ("user", "assistant")
        and isinstance(msg.content, str)
        and msg.content.strip()
    ]
    return valid[-MAX_HISTORY_MESSAGES:]


def format_sources(chunks: Sequence[RetrievedChunk]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for chunk in chunks:
        label = (chunk.title or "").strip() or chunk.id
        if label not in seen:
            seen.add(label)
            out.append(label)
    return out


def build_fallback_answer(lang: SupportLang) -> str:
    if lang == "vi":
        return (
            "Hiện mình chưa thể hoàn tất câu trả lời tự động. "
            f"Bạn có thể liên hệ trực tiếp qua Zalo {OFFICIAL_ZALO_PHONE} "
            f"hoặc Email {OFFICIAL_SUPPORT_EMAIL} để được hỗ trợ nhanh nhé."
        )
    return (
        "I could not complete an automated answer right now. "
        f"Please contact support directly via Telegram {OFFICIAL_TELEGRAM_HANDLE} "
        f"or Email {OFFICIAL_SUPPORT_EMAIL} for quick help."
    )


def build_budget_degraded_answer(
    lang: SupportLang,
    chunks: Sequence[RetrievedChunk],
) -> str:
    top_snippet = chunks[0].content.strip() if chunks else ""
    if lang == "vi":
        lead = (
            "Hệ thống AI hỗ trợ tạm chạm hạn mức hôm nay nên mình gửi nhanh "
            "thông tin liên quan từ tài liệu và kênh hỗ trợ trực tiếp:"
        )
        body = f"\n\n{top_snippet[:500]}" if top_snippet else ""
        return f"{lead}{body}\n\nLiên hệ trực tiếp: Zalo {OFFICIAL_ZALO_PHONE} hoặc {OFFICIAL_SUPPORT_EMAIL}."
    lead = (
        "Our AI support assistant has reached today's usage budget. "
        "Here is the most relevant documentation snippet plus direct support contact:"
    )
    body = f"\n\n{top_snippet[:500]}" if top_snippet else ""
    return f"{lead}{body}\n\nDirect support: Telegram {OFFICIAL_TELEGRAM_HANDLE} or {OFFICIAL_SUPPORT_EMAIL}."


async def record_daily_usage_metrics(
    db: Database,
    *,
    day: str,
    layer: AgentResponseLayer,
    llm_calls: int,
    usage: LLMUsage,
) -> None:
    l0_inc = 1 if layer == "l0" else 0
    l1_inc = 1 if layer == "l1" else 0
    cost_delta = estimate_cost_usd(usage)

    await db.execute(
        """
        INSERT INTO daily_usage_metrics (
          day, total_requests, l0_hits, l1_hits, llm_calls,
          input_tokens, cached_input_tokens, output_tokens, est_cost_usd
        ) VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(day) DO UPDATE SET
          total_requests = total_requests + 1,
          l0_hits = l0_hits + excluded.l0_hits,
          l1_hits = l1_hits + excluded.l1_hits,
          llm_calls = llm_calls + excluded.llm_calls,
          input_tokens = input_tokens + excluded.input_tokens,
          cached_input_tokens = cached_input_tokens + excluded.cached_input_tokens,
          output_tokens = output_tokens + excluded.output_tokens,
          est_cost_usd = est_cost_usd + excluded.est_cost_usd
        """,
        (
            day,
            l0_inc,
            l1_inc,
            llm_calls,
            usage.input_tokens,
            usage.cached_input_tokens,
            usage.output_tokens,
            cost_delta,
        ),
        commit=True,
    )


def _schedule_background(
    coro: Awaitable[Any],
    deps: SupportAgentDeps,
) -> None:
    async def _runner() -> None:
        try:
            await coro
        except Exception as exc:  # noqa: BLE001
            logger.warning("agent-loop: background task failed: %s", exc)

    if deps.wait_until is not None:
        deps.wait_until(_runner())
        return

    task = asyncio.create_task(_runner())
    deps._background_tasks.append(task)
    task.add_done_callback(
        lambda t: deps._background_tasks.remove(t) if t in deps._background_tasks else None
    )


@dataclass(slots=True)
class _ExecutedToolOutcome:
    output: dict[str, Any]
    ok: bool
    handoff_card: HandoffCard | None = None
    added_sources: list[str] | None = None


def _format_validation_issues(err: ValidationError) -> list[str]:
    issues: list[str] = []
    for item in err.errors():
        loc = ".".join(str(p) for p in item.get("loc", ()))
        msg = str(item.get("msg", "Invalid value"))
        issues.append(f"{loc}: {msg}" if loc else msg)
    return issues


async def _execute_single_tool_call(
    call: ToolCall,
    deps: SupportAgentDeps,
) -> _ExecutedToolOutcome:
    raw_args = call.arguments if isinstance(call.arguments, dict) else {}

    if call.name == "search_kb":
        try:
            parsed = SearchKbArgs.model_validate(raw_args)
        except ValidationError as exc:
            return _ExecutedToolOutcome(
                ok=False,
                output={
                    "error": "Invalid arguments for search_kb",
                    "issues": _format_validation_issues(exc),
                },
            )
        res = await execute_search_kb(
            parsed,
            db=deps.db,
            vector_store=deps.vector_store,
            embeddings=deps.embeddings,
        )
        return _ExecutedToolOutcome(
            ok=True,
            output=res,
            added_sources=[
                str(r.get("title") or r.get("id") or "")
                for r in res.get("results", [])
                if r.get("title") or r.get("id")
            ],
        )

    if call.name == "get_latest_release":
        try:
            parsed = GetLatestReleaseArgs.model_validate(raw_args)
        except ValidationError as exc:
            return _ExecutedToolOutcome(
                ok=False,
                output={
                    "error": "Invalid arguments for get_latest_release",
                    "issues": _format_validation_issues(exc),
                },
            )
        res = await execute_get_latest_release(
            parsed,
            kv=deps.kv,
            manifest_url=deps.config.update_manifest_url,
            http_client=deps.http_client,
        )
        return _ExecutedToolOutcome(ok=bool(res.get("ok")), output=res)

    if call.name == "diagnose_setup":
        try:
            parsed = DiagnoseSetupArgs.model_validate(raw_args)
        except ValidationError as exc:
            return _ExecutedToolOutcome(
                ok=False,
                output={
                    "error": "Invalid arguments for diagnose_setup",
                    "issues": _format_validation_issues(exc),
                },
            )
        res = execute_diagnose_setup(parsed)
        return _ExecutedToolOutcome(ok=True, output=res)

    if call.name == "build_handoff_card":
        try:
            parsed = BuildHandoffCardArgs.model_validate(raw_args)
        except ValidationError as exc:
            return _ExecutedToolOutcome(
                ok=False,
                output={
                    "error": "Invalid arguments for build_handoff_card",
                    "issues": _format_validation_issues(exc),
                },
            )
        card, res = await execute_build_handoff_card(
            parsed,
            db=deps.db,
            now=deps.now,
        )
        return _ExecutedToolOutcome(ok=True, output=res, handoff_card=card)

    if call.name == "get_hot_data":
        try:
            parsed = GetHotDataArgs.model_validate(raw_args)
        except ValidationError as exc:
            return _ExecutedToolOutcome(
                ok=False,
                output={
                    "error": "Invalid arguments for get_hot_data",
                    "issues": _format_validation_issues(exc),
                },
            )
        res = await execute_get_hot_data(deps.db, parsed)
        return _ExecutedToolOutcome(
            ok=True,
            output=res,
            added_sources=[
                f"⚡ {item['name']}"
                for item in res.get("items", [])
                if isinstance(item, dict) and item.get("name")
            ],
        )

    return _ExecutedToolOutcome(
        ok=False,
        output={"error": f'Unknown tool "{call.name}".'},
    )


async def _call_llm_with_escalation(
    deps: SupportAgentDeps,
    *,
    model: str,
    messages: list[LLMMessage],
    cache_key: str,
    include_tools: bool,
) -> tuple[LLMResponse, bool, bool]:
    """Returns `(response, escalated, threw)`."""
    tools = list(V1_TOOL_DEFINITIONS) if include_tools else None
    max_tokens = deps.config.llm_max_tokens or DEFAULT_LLM_MAX_TOKENS

    primary_response: LLMResponse | None = None
    primary_error: BaseException | None = None

    if deps.llm_router is not None:
        try:
            routed = await deps.llm_router.complete(
                LLMRequest(
                    model=model,
                    messages=messages,
                    tools=tools,
                    max_tokens=max_tokens,
                    temperature=DEFAULT_LLM_TEMPERATURE,
                    cache_key=cache_key,
                )
            )
            did_fallback = bool(routed.routing_meta and routed.routing_meta.fallback_used)
            return routed, did_fallback, False
        except Exception as exc:  # noqa: BLE001
            primary_error = exc
    else:
        try:
            primary_response = await deps.llm.complete(
                LLMRequest(
                    model=model,
                    messages=messages,
                    tools=tools,
                    max_tokens=max_tokens,
                    temperature=DEFAULT_LLM_TEMPERATURE,
                    cache_key=cache_key,
                )
            )
            if primary_response.finish_reason != "error":
                return primary_response, False, False
        except Exception as exc:  # noqa: BLE001
            primary_error = exc

        if deps.escalation_model and deps.escalation_model != model:
            try:
                esc_response = await deps.llm.complete(
                    LLMRequest(
                        model=deps.escalation_model,
                        messages=messages,
                        tools=tools,
                        max_tokens=max_tokens,
                        temperature=DEFAULT_LLM_TEMPERATURE,
                        cache_key=cache_key,
                    )
                )
                return esc_response, True, False
            except Exception as esc_exc:  # noqa: BLE001
                primary_error = esc_exc

    if primary_response is not None:
        return primary_response, False, False

    logger.warning("agent-loop: LLM call failed: %s", primary_error)
    return (
        LLMResponse(
            content="",
            tool_calls=[],
            usage=empty_usage(),
            finish_reason="error",
            provider=deps.llm.kind,
            model=model,
        ),
        False,
        True,
    )


async def run_support_agent(
    agent_input: SupportAgentInput,
    deps: SupportAgentDeps,
) -> SupportAgentResult:
    """Full 4-layer cost-defense funnel: L0 Exact -> L1 Semantic -> L2 Hybrid RAG -> L3 Agent Loop."""
    now_fn = deps.now or (lambda: datetime.now(UTC))
    day = get_utc_day_key(now_fn())
    query = unicodedata.normalize("NFC", agent_input.query).strip()
    lang = agent_input.lang
    history = trim_history(agent_input.history)
    images = list(agent_input.images) if agent_input.images else None
    has_images = bool(images)
    is_single_turn = len(history) == 0

    kb_version = await get_active_kb_version(deps.kv, deps.db)
    hot_version = await get_active_hot_version(deps.kv, deps.db)
    cache_version = compose_cache_version(kb_version, hot_version)

    try:
        bypass_hot_keywords = await get_bypass_hot_data_keywords(deps.db, lang)
    except Exception:  # noqa: BLE001
        bypass_hot_keywords = []
    is_bypass_hot_query = is_live_data_intent(query, bypass_hot_keywords)

    # -------------------------------------------------------------------------
    # Layer 0: Exact / FAQ Chip Cache (KV, single-turn text-only)
    # -------------------------------------------------------------------------
    if is_single_turn and not has_images and not is_bypass_hot_query:
        try:
            l0_hit = await get_exact_cache(
                deps.kv,
                kb_version=cache_version,
                lang=lang,
                query=query,
            )
        except Exception:  # noqa: BLE001
            l0_hit = None

        if l0_hit is not None:
            usage = empty_usage()
            _schedule_background(
                record_daily_usage_metrics(
                    deps.db,
                    day=day,
                    layer="l0",
                    llm_calls=0,
                    usage=usage,
                ),
                deps,
            )
            return SupportAgentResult(
                answer=l0_hit.entry.answer,
                lang=lang,
                layer="l0",
                kb_version=kb_version,
                sources=list(l0_hit.entry.sources),
                tools_used=[],
                handoff_card=None,
                usage=usage,
                finish_reason="stop",
                steps_used=0,
                escalated=False,
                has_error=False,
            )

    # -------------------------------------------------------------------------
    # Layer 1: Safe Semantic Cache (Vector + SQLite, single-turn text-only + non-live)
    # -------------------------------------------------------------------------
    query_vector: list[float] | None = None

    if (
        is_single_turn
        and not has_images
        and not agent_input.budget_exceeded
        and not is_bypass_hot_query
    ):
        try:
            l1_res = await lookup_semantic_cache(
                deps.db,
                deps.vector_store,
                deps.embeddings,
                query=query,
                lang=lang,
                kb_version=cache_version,
                history=history,
                threshold=deps.config.semantic_cache_threshold,
                now=now_fn,
                extra_bypass_keywords=bypass_hot_keywords,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("agent-loop: L1 semantic cache lookup failed: %s", exc)
            l1_res = None

        if l1_res is not None:
            query_vector = l1_res.query_vector
            if l1_res.hit and l1_res.entry is not None:
                usage = empty_usage()
                _schedule_background(
                    record_daily_usage_metrics(
                        deps.db,
                        day=day,
                        layer="l1",
                        llm_calls=0,
                        usage=usage,
                    ),
                    deps,
                )
                return SupportAgentResult(
                    answer=l1_res.entry.answer_text,
                    lang=lang,
                    layer="l1",
                    kb_version=kb_version,
                    sources=list(l1_res.entry.sources),
                    tools_used=[],
                    handoff_card=None,
                    usage=usage,
                    finish_reason="stop",
                    steps_used=0,
                    escalated=False,
                    has_error=False,
                    cache_score=l1_res.score,
                )

    # -------------------------------------------------------------------------
    # Layer 2: Hybrid RAG Retrieval (FTS5 + Vector + RRF, reusing query_vector)
    # Skip L2 embedding/FTS when user text is empty (image-only turn).
    # -------------------------------------------------------------------------
    if not query:
        rag_result = HybridSearchResult(
            chunks=[],
            query_vector=query_vector,
            total_tokens=0,
            fts_count=0,
            vec_count=0,
        )
    else:
        try:
            rag_result = await hybrid_search(
                deps.db,
                deps.vector_store,
                query,
                embeddings=deps.embeddings,
                lang=lang,
                query_vector=query_vector,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("agent-loop: L2 hybrid_search failed: %s", exc)
            rag_result = HybridSearchResult(
                chunks=[],
                query_vector=query_vector,
                total_tokens=0,
                fts_count=0,
                vec_count=0,
            )

    if query_vector is None and rag_result.query_vector is not None:
        query_vector = rag_result.query_vector

    try:
        hot_data = await resolve_hot_data_for_turn(
            db=deps.db,
            query=query,
            lang=lang,
            rag_chunks=rag_result.chunks,
            max_total_chars=deps.config.hot_data_max_total_chars,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("agent-loop: hot-data resolution failed: %s", exc)
        hot_data = ResolvedHotDataContext(items=[], catalog=[], total_chars=0)

    sources = format_sources(rag_result.chunks)
    for item in hot_data.items:
        label = f"⚡ {item.name}"
        if label not in sources:
            sources.append(label)

    # -------------------------------------------------------------------------
    # Daily Token Budget Circuit Breaker (graceful degradation)
    # -------------------------------------------------------------------------
    if agent_input.budget_exceeded:
        usage = empty_usage()
        fallback_summary = (
            query[:300]
            if query
            else (
                "Người dùng gửi ảnh chụp màn hình cần hỗ trợ."
                if lang == "vi"
                else "User sent a screenshot requesting support."
            )
        )
        handoff_card = create_static_handoff_card(
            BuildHandoffCardArgs(
                intent="general_contact",
                summary=fallback_summary,
                lang=lang,
            )
        )
        _schedule_background(
            record_daily_usage_metrics(
                deps.db,
                day=day,
                layer="budget_degraded",
                llm_calls=0,
                usage=usage,
            ),
            deps,
        )
        return SupportAgentResult(
            answer=build_budget_degraded_answer(lang, rag_result.chunks),
            lang=lang,
            layer="budget_degraded",
            kb_version=kb_version,
            sources=sources,
            tools_used=[],
            handoff_card=handoff_card,
            usage=usage,
            finish_reason="stop",
            steps_used=0,
            escalated=False,
            has_error=False,
        )

    # -------------------------------------------------------------------------
    # Layer 3: Agentic LLM Loop (max_steps = 3) with Static Prefix Caching
    # -------------------------------------------------------------------------
    if query:
        effective_query = query
    elif lang == "vi":
        effective_query = (
            "Người dùng gửi ảnh chụp màn hình không kèm văn bản. Hãy xem kỹ ảnh, "
            "đọc thông báo lỗi hoặc ngữ cảnh hiển thị, gọi search_kb hoặc diagnose_setup "
            "nếu cần và trả lời ngắn gọn, chính xác."
        )
    else:
        effective_query = (
            "The user sent a screenshot without accompanying text. Inspect the image carefully, "
            "read any error message or UI context shown, call search_kb or diagnose_setup "
            "if needed, and reply concisely and accurately."
        )

    messages: list[LLMMessage] = [
        build_static_system_message(),
        *[LLMMessage(role=msg.role, content=msg.content) for msg in history],
        LLMMessage(
            role="user",
            content=build_dynamic_user_turn(
                query=effective_query,
                lang=lang,
                chunks=rag_result.chunks,
                hot_data=hot_data,
            ),
            images=images,
        ),
    ]

    max_steps = max(1, deps.config.max_agent_steps)
    cache_key = resolve_cache_key(kb_version)
    usage = empty_usage()
    tools_used: list[str] = []
    handoff_card: HandoffCard | None = None
    active_model = deps.primary_model
    escalated = False
    has_error = False
    llm_calls = 0
    steps_used = 0
    finish_reason: LLMFinishReason = "stop"
    final_answer = ""
    provider_used: ProviderKind | None = None
    model_used: str | None = None
    route_id: str | None = None
    fallback_used = False

    timeout_sec = max(0.05, deps.config.tool_timeout_ms / 1000.0)

    for step in range(1, max_steps + 1):
        steps_used = step
        is_final_step = step == max_steps
        response, did_escalate, threw = await _call_llm_with_escalation(
            deps,
            model=active_model,
            messages=messages,
            cache_key=cache_key,
            include_tools=True,
        )

        step_attempts = (
            len(response.routing_meta.attempts)
            if response.routing_meta and response.routing_meta.attempts
            else 0
        )
        llm_calls += step_attempts if step_attempts else (2 if did_escalate else 1)
        provider_used = (
            response.routing_meta.provider if response.routing_meta else response.provider
        )
        model_used = response.routing_meta.model if response.routing_meta else response.model
        if response.routing_meta and response.routing_meta.route_id:
            route_id = response.routing_meta.route_id
        if response.routing_meta and response.routing_meta.fallback_used:
            fallback_used = True
        if did_escalate:
            escalated = True
            if deps.llm_router is None:
                active_model = deps.escalation_model
        _add_usage(usage, response.usage)
        finish_reason = response.finish_reason

        if threw or response.finish_reason == "error":
            has_error = True
            final_answer = response.content.strip() or build_fallback_answer(lang)
            break

        if not response.tool_calls:
            final_answer = response.content.strip()
            break

        messages.append(
            LLMMessage(
                role="assistant",
                content=response.content,
                tool_calls=list(response.tool_calls),
            )
        )

        step_had_tool_error = False
        for tool_call in response.tool_calls:
            tools_used.append(tool_call.name)
            try:
                outcome = await asyncio.wait_for(
                    _execute_single_tool_call(tool_call, deps),
                    timeout=timeout_sec,
                )
            except TimeoutError:
                step_had_tool_error = True
                outcome = _ExecutedToolOutcome(
                    ok=False,
                    output={
                        "error": f'Tool "{tool_call.name}" timed out after {deps.config.tool_timeout_ms}ms.'
                    },
                )
            except Exception as exc:  # noqa: BLE001
                step_had_tool_error = True
                outcome = _ExecutedToolOutcome(
                    ok=False,
                    output={"error": str(exc)},
                )

            if not outcome.ok:
                step_had_tool_error = True
            if outcome.handoff_card is not None:
                handoff_card = outcome.handoff_card
            if outcome.added_sources:
                for src in outcome.added_sources:
                    if src not in sources:
                        sources.append(src)

            messages.append(
                LLMMessage(
                    role="tool",
                    tool_call_id=tool_call.id,
                    tool_name=tool_call.name,
                    content=json.dumps(outcome.output, ensure_ascii=False),
                )
            )

        if step_had_tool_error and deps.escalation_model != active_model:
            active_model = deps.escalation_model
            escalated = True

        if response.content.strip():
            final_answer = response.content.strip()

        if is_final_step:
            synth_resp, synth_esc, synth_threw = await _call_llm_with_escalation(
                deps,
                model=active_model,
                messages=messages,
                cache_key=cache_key,
                include_tools=False,
            )
            llm_calls += 2 if synth_esc else 1
            if synth_esc:
                escalated = True
            _add_usage(usage, synth_resp.usage)
            finish_reason = synth_resp.finish_reason
            if synth_threw or synth_resp.finish_reason == "error":
                has_error = True
            if synth_resp.content.strip():
                final_answer = synth_resp.content.strip()

    if not final_answer:
        has_error = True
        final_answer = build_fallback_answer(lang)
        finish_reason = "error"

    # -------------------------------------------------------------------------
    # Post-Response Pipeline (background)
    # -------------------------------------------------------------------------
    used_non_cacheable_tool = any(t in NON_CACHEABLE_TOOLS for t in tools_used)
    live_intent = is_bypass_hot_query
    can_cache = (
        is_single_turn
        and not has_images
        and not has_error
        and finish_reason not in ("error", "length")
        and not used_non_cacheable_tool
        and not live_intent
        and bool(final_answer.strip())
    )

    async def _post_tasks() -> None:
        tasks: list[Awaitable[Any]] = [
            record_daily_usage_metrics(
                deps.db,
                day=day,
                layer="l3",
                llm_calls=llm_calls,
                usage=usage,
            )
        ]
        if can_cache:
            tasks.append(
                put_exact_cache(
                    deps.kv,
                    kb_version=cache_version,
                    lang=lang,
                    query=query,
                    answer=final_answer,
                    sources=sources,
                    ttl_seconds=deps.config.exact_cache_ttl_seconds,
                    now=now_fn,
                )
            )
            tasks.append(
                write_semantic_cache(
                    deps.db,
                    deps.vector_store,
                    embeddings=deps.embeddings,
                    query=query,
                    answer=final_answer,
                    lang=lang,
                    kb_version=cache_version,
                    history=history,
                    query_vector=query_vector,
                    sources=sources,
                    tools_used=tools_used,
                    finish_reason=finish_reason,
                    has_error=has_error,
                    ttl_seconds=deps.config.exact_cache_ttl_seconds,
                    now=now_fn,
                    extra_bypass_keywords=bypass_hot_keywords,
                )
            )
        await asyncio.gather(*tasks, return_exceptions=True)

    _schedule_background(_post_tasks(), deps)

    return SupportAgentResult(
        answer=final_answer,
        lang=lang,
        layer="l3",
        kb_version=kb_version,
        sources=sources,
        tools_used=tools_used,
        handoff_card=handoff_card,
        usage=usage,
        finish_reason=finish_reason,
        steps_used=steps_used,
        escalated=escalated,
        has_error=has_error,
        cache_written=can_cache,
        provider_used=provider_used,
        model_used=model_used,
        route_id=route_id,
        fallback_used=fallback_used,
    )
