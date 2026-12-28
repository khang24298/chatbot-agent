"""4-layer cost-defense funnel & agentic LLM loop (parity with src/agent/loop.ts)."""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import logging
import re
import unicodedata
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, Literal

import httpx
from pydantic import ValidationError

from app.agent.contacts import official_contacts
from app.agent.handoff_guard import contains_phone_number, resolve_missing_handoff
from app.agent.product_facts import LastKnownRelease
from app.agent.profile import (
    HANDOFF_TOOL,
    HOT_DATA_TOOL,
    PROFILE_HISTORY_MESSAGES,
    WEB_SEARCH_TOOL_NAME,
    AgentProfile,
    build_profile_system_message,
    image_only_query,
    select_profile_tools,
)
from app.agent.prompt import (
    build_action_guidance,
    build_dynamic_user_turn,
    build_static_system_message,
    build_tool_definitions,
)
from app.agent.sanitize import safe_tool_error, sanitize_history_text, sanitize_tool_output
from app.agent.turn_steps import (
    DraftContext,
    PlannedTurn,
    apply_plan_to_decision,
    check_answer,
    plan_customer_turn,
)
from app.agent.verifier import strip_contacts
from app.agent.voice import build_voice_guidance, polish_reply, read_voice_cues
from app.cache.answer_version import channel_notes_version, resolve_answer_cache_version
from app.cache.exact_cache import get_active_kb_version, get_exact_cache, put_exact_cache
from app.cache.semantic_cache import (
    NON_CACHEABLE_TOOLS,
    is_live_data_intent,
    lookup_semantic_cache,
    write_semantic_cache,
)
from app.config import AppConfig
from app.conversations.lead_memory import (
    LeadState,
    format_customer_memory,
    get_lead_state,
    update_lead_state_for_turn,
)
from app.decision.advice import (
    build_tone_guidance,
    build_web_search_hint,
    suggest_effort,
)
from app.decision.router import DECISION_BREAKER, DecisionRouter
from app.decision.turn_plan import PolicyState, TurnPlan
from app.decision.types import (
    DecisionHistoryMessage,
    DecisionInput,
    DecisionOutcome,
    SalesStageChoice,
    get_stage_guidance,
    resolve_dynamic_temperature,
    resolve_effective_route_tier,
)
from app.hot_data.resolver import get_bypass_hot_data_keywords, resolve_hot_data_for_turn
from app.hot_data.types import ResolvedHotDataContext
from app.identity import Principal, public_visitor
from app.llm.embeddings import create_embedding_adapter
from app.llm.factory import create_llm_client_bundle, resolve_cache_key
from app.llm.fallback_router import FallbackLLMRouter, PreferredRouteTier
from app.llm.reasoning import ReasoningEffort
from app.llm.types import (
    EmbeddingAdapter,
    HandoffCard,
    ImageAttachment,
    LLMAdapter,
    LLMFinishReason,
    LLMMessage,
    LLMProviderError,
    LLMRequest,
    LLMResponse,
    LLMStreamChunk,
    LLMUsage,
    ProviderKind,
    RetrievedChunk,
    SupportLang,
    ToolCall,
    ToolDefinition,
)
from app.notify.email import LeadAlert, notify_lead_once
from app.persona.store import get_agent_persona
from app.persona.types import AgentPersonaConfig
from app.rag.golden_qa import search_golden_qa
from app.rag.retriever import HybridSearchResult, hybrid_search
from app.rag.vietnamese import expand_contextual_query
from app.roles.types import EffectiveExecutionPolicy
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
from app.tools.web_search import (
    MAX_WEB_SEARCHES_PER_TURN,
    WEB_SEARCH_TIMEOUT_MS,
    WebSearchArgs,
    WebSearchResult,
    cited_web_sources,
    execute_web_search,
    resolve_web_search_key,
)

logger = logging.getLogger(__name__)

MAX_HISTORY_TURNS = 4  # up to 8 messages (user + assistant)
MAX_HISTORY_MESSAGES = MAX_HISTORY_TURNS * 2
DEFAULT_LLM_MAX_TOKENS = 2048
DEFAULT_LLM_TEMPERATURE = 0.2

_PICTURE_ONLY_SUMMARY: dict[SupportLang, str] = {
    "vi": "Khách gửi ảnh không kèm lời nhắn.",
    "en": "The customer sent a picture without text.",
}

AgentResponseLayer = Literal["l0", "l1", "l3", "budget_degraded"]
AgentStreamPhase = Literal["searching", "thinking", "streaming"]


@dataclass(slots=True)
class ChatHistoryMessage:
    role: Literal["user", "assistant"]
    content: str


@dataclass(slots=True)
class AgentStreamEvent:
    type: Literal["status", "delta", "done"]
    phase: AgentStreamPhase | None = None
    message: str | None = None
    text: str | None = None
    result: SupportAgentResult | None = None


@dataclass(slots=True)
class SupportAgentInput:
    query: str
    lang: SupportLang
    session_id: str | None = None
    history: Sequence[ChatHistoryMessage] | None = None
    images: Sequence[ImageAttachment] | None = None
    budget_exceeded: bool = False
    admin_base_url: str | None = None
    on_stream_event: Callable[[AgentStreamEvent], None] | None = None
    # True: caller persists lead memory and sends the lead alert after recording the turn.
    defer_post_turn: bool = False
    # Who is chatting. Defaults to a public visitor, who can only read public documents.
    principal: Principal = field(default_factory=public_visitor)
    # A custom agent. It answers from its own instructions and the documents `principal` may read,
    # without saved answers, sales stages, golden examples or customer memory.
    profile: AgentProfile | None = None
    # The persona as used where the customer writes. None: the saved one.
    persona: AgentPersonaConfig | None = None
    # Added to the system prompt: what is different where the customer writes.
    channel_notes: str = ""
    # Fail-closed execution policy computed from the user's chat role + agent.
    execution_policy: EffectiveExecutionPolicy | None = None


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
    decision: DecisionOutcome | None = None
    tier_used: PreferredRouteTier | None = None
    est_cost_usd: float | None = None
    lead_memory_hook: Callable[[], Awaitable[LeadState | None]] | None = None
    turn_plan: TurnPlan | None = None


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
    decision_router: DecisionRouter | None = None
    wait_until: Callable[[Awaitable[Any]], None] | None = None
    http_client: httpx.AsyncClient | None = None
    now: Callable[[], datetime] | None = None
    _background_tasks: list[asyncio.Task[Any]] = field(default_factory=list)


class _UnconfiguredLLMAdapter:
    """Placeholder adapter when .env default LLM is unconfigured (DB routes handle traffic)."""

    def __init__(self, kind: ProviderKind, reason: str) -> None:
        self._kind: ProviderKind = kind
        self._reason = reason

    @property
    def kind(self) -> ProviderKind:
        return self._kind

    async def complete(self, req: LLMRequest) -> LLMResponse:
        raise LLMProviderError(
            f"Default LLM provider is not configured ({self._reason}). "
            "Configure a route in /admin -> Model Fallback or set LLM_* in .env.",
            provider=self._kind,
            model=req.model,
            retriable=False,
        )

    async def stream(self, req: LLMRequest) -> AsyncIterator[LLMStreamChunk]:
        raise LLMProviderError(
            f"Default LLM provider is not configured ({self._reason}). "
            "Configure a route in /admin -> Model Fallback or set LLM_* in .env.",
            provider=self._kind,
            model=req.model,
            retriable=False,
        )
        if False:  # pragma: no cover - keeps method an AsyncIterator
            yield LLMStreamChunk(type="done")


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
    try:
        bundle = create_llm_client_bundle(config, db=db, http_client=http_client)
        llm_adapter: LLMAdapter = bundle.adapter
        primary_model = bundle.primary_model
        escalation_model = bundle.escalation_model
    except ValueError as exc:
        logger.info(
            "agent-loop: default .env LLM provider not configured (%s); deferring to FallbackLLMRouter",
            exc,
        )
        llm_adapter = _UnconfiguredLLMAdapter(config.llm_provider, str(exc))
        primary_model = config.llm_model or ""
        escalation_model = config.llm_escalation_model or primary_model
    emb = embeddings or create_embedding_adapter(config, http_client=http_client)
    router = FallbackLLMRouter(
        db=db,
        config=config,
        http_client=http_client,
        now=now,
    )
    decision_router = DecisionRouter(
        db=db,
        config=config,
        http_client=http_client,
        now=now,
        breaker=DECISION_BREAKER,
    )
    return SupportAgentDeps(
        db=db,
        kv=kv,
        vector_store=vector_store,
        embeddings=emb,
        llm=llm_adapter,
        llm_router=router,
        decision_router=decision_router,
        primary_model=primary_model,
        escalation_model=escalation_model,
        config=config,
        wait_until=wait_until,
        http_client=http_client,
        now=now,
    )


def get_utc_day_key(now: datetime | None = None) -> str:
    dt = now.astimezone(UTC) if now is not None else datetime.now(UTC)
    return dt.strftime("%Y-%m-%d")


def estimate_cost_usd(
    usage: LLMUsage,
    cost_input_per_1m: float | None = None,
    cost_output_per_1m: float | None = None,
) -> float:
    """Per-route USD cost estimate for reporting dashboards.

    Cached input tokens are modeled at 10% of standard input price.
    """
    input_rate = 0.15 if cost_input_per_1m is None else cost_input_per_1m
    output_rate = 0.6 if cost_output_per_1m is None else cost_output_per_1m
    uncached_input = max(0, usage.input_tokens - usage.cached_input_tokens)
    input_cost = (uncached_input / 1_000_000) * input_rate
    cached_cost = (usage.cached_input_tokens / 1_000_000) * (input_rate * 0.1)
    output_cost = (usage.output_tokens / 1_000_000) * output_rate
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
    max_messages: int = MAX_HISTORY_MESSAGES,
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
    return valid[-max_messages:]


def format_sources(chunks: Sequence[RetrievedChunk]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for chunk in chunks:
        label = (chunk.title or "").strip() or chunk.id
        if label not in seen:
            seen.add(label)
            out.append(label)
    return out


def build_fallback_answer(lang: SupportLang, persona: AgentPersonaConfig | None = None) -> str:
    contacts = official_contacts(persona).both(lang)
    if lang == "vi":
        return (
            # No pronouns: this is also sent where the agent uses other ones.
            "Hiện chưa thể hoàn tất câu trả lời tự động. "
            f"Vui lòng liên hệ trực tiếp qua {contacts} để được hỗ trợ nhanh nhé."
        )
    return (
        "I could not complete an automated answer right now. "
        f"Please contact support directly via {contacts} for quick help."
    )


def build_unverified_answer(lang: SupportLang, persona: AgentPersonaConfig | None) -> str:
    """Sent in enforce mode when a draft still holds claims the sources do not support."""
    contacts = official_contacts(persona)
    contact = contacts.label(contacts.first(lang))
    if lang == "vi":
        bot = persona.vi_register.bot_pronoun if persona is not None else "em"
        return (
            f"Phần này {bot} chưa có thông tin chắc chắn nên không dám trả lời ẩu ạ. "
            f"Người phụ trách sẽ xác nhận chính xác qua {contact}."
        )
    return (
        "I do not have confirmed information on this, so I would rather not guess. "
        f"The person in charge can confirm it via {contact}."
    )


def build_budget_degraded_answer(
    lang: SupportLang,
    chunks: Sequence[RetrievedChunk],
    persona: AgentPersonaConfig | None = None,
) -> str:
    contacts = official_contacts(persona).both(lang)
    top_snippet = chunks[0].content.strip() if chunks else ""
    if lang == "vi":
        lead = (
            "Hệ thống AI hỗ trợ tạm chạm hạn mức hôm nay nên xin gửi nhanh "
            "thông tin liên quan từ tài liệu và kênh hỗ trợ trực tiếp:"
        )
        body = f"\n\n{top_snippet[:500]}" if top_snippet else ""
        return f"{lead}{body}\n\nLiên hệ trực tiếp: {contacts}."
    lead = (
        "Our AI support assistant has reached today's usage budget. "
        "Here is the most relevant documentation snippet plus direct support contact:"
    )
    body = f"\n\n{top_snippet[:500]}" if top_snippet else ""
    return f"{lead}{body}\n\nDirect support: {contacts}."


async def record_daily_usage_metrics(
    db: Database,
    *,
    day: str,
    layer: AgentResponseLayer,
    llm_calls: int,
    usage: LLMUsage,
    cost_input_per_1m: float | None = None,
    cost_output_per_1m: float | None = None,
) -> None:
    l0_inc = 1 if layer == "l0" else 0
    l1_inc = 1 if layer == "l1" else 0
    cost_delta = estimate_cost_usd(
        usage,
        cost_input_per_1m=cost_input_per_1m,
        cost_output_per_1m=cost_output_per_1m,
    )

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


def _emit_text_deltas(
    emit: Callable[[AgentStreamEvent], None],
    text: str,
    chunk_size: int = 48,
) -> None:
    if not text:
        return
    for i in range(0, len(text), chunk_size):
        emit(AgentStreamEvent(type="delta", text=text[i : i + chunk_size]))


@dataclass(slots=True)
class _ExecutedToolOutcome:
    output: dict[str, Any]
    ok: bool
    handoff_card: HandoffCard | None = None
    added_sources: list[str] | None = None
    # Pages a web search found; the answer decides which of them count as sources.
    web_results: list[WebSearchResult] | None = None


def _tool_timeout_ms(name: str, config: AppConfig) -> int:
    if name == "web_search":
        return max(config.tool_timeout_ms, WEB_SEARCH_TIMEOUT_MS)
    return max(50, config.tool_timeout_ms)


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
    persona: AgentPersonaConfig | None = None,
    *,
    principal: Principal,
    web_search_key: str | None = None,
    allowed_tool_names: frozenset[str] | None = None,
) -> _ExecutedToolOutcome:
    if allowed_tool_names is not None and call.name not in allowed_tool_names:
        return _ExecutedToolOutcome(
            ok=False,
            output={"error": "Tool not permitted for this role"},
        )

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
            principal=principal,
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
        release_override = (
            LastKnownRelease(
                version=persona.last_known_release.version,
                published_at=persona.last_known_release.published_at,
            )
            if persona is not None and persona.last_known_release is not None
            else None
        )
        res = await execute_get_latest_release(
            parsed,
            kv=deps.kv,
            manifest_url=deps.config.update_manifest_url,
            http_client=deps.http_client,
            last_known_release=release_override,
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
        res = execute_diagnose_setup(parsed, persona)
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
            persona=persona,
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
        res = await execute_get_hot_data(deps.db, parsed, principal=principal)
        return _ExecutedToolOutcome(
            ok=True,
            output=res,
            added_sources=[
                f"⚡ {item['name']}"
                for item in res.get("items", [])
                if isinstance(item, dict) and item.get("name")
            ],
        )

    if call.name == "web_search" and web_search_key:
        try:
            parsed = WebSearchArgs.model_validate(raw_args)
        except ValidationError as exc:
            return _ExecutedToolOutcome(
                ok=False,
                output={
                    "error": "Invalid arguments for web_search",
                    "issues": _format_validation_issues(exc),
                },
            )
        found = await execute_web_search(
            parsed,
            api_key=web_search_key,
            http_client=deps.http_client,
            # Gives up just before the loop does, so the model gets the friendly note.
            timeout_ms=_tool_timeout_ms(call.name, deps.config) - 500,
        )
        # A failed search is no reason to switch to the escalation model.
        return _ExecutedToolOutcome(
            ok=True, output=found.to_tool_output(), web_results=found.results
        )

    return _ExecutedToolOutcome(
        ok=False,
        output={"error": f'Unknown tool "{call.name}".'},
    )


_TRANSIENT_ROUTER_ERROR_RE = re.compile(
    r"408|429|500|502|503|504|timeout|timed out|abort|network|fetch failed|"
    r"econnreset|socket|rate limit|temporar|overloaded|unavailable|all.*routes.*failed",
    re.IGNORECASE,
)


def _is_transient_router_error(err: BaseException) -> bool:
    return bool(_TRANSIENT_ROUTER_ERROR_RE.search(str(err or "")))


async def _call_llm_with_escalation(
    deps: SupportAgentDeps,
    *,
    model: str,
    messages: list[LLMMessage],
    cache_key: str,
    tools: Sequence[ToolDefinition],
    temperature: float | None = None,
    max_tokens: int | None = None,
    preferred_tier: PreferredRouteTier | None = None,
    allowed_route_ids: Sequence[str] | None = None,
    suggested_effort: ReasoningEffort | None = None,
) -> tuple[LLMResponse, bool, bool]:
    """Returns `(response, escalated, threw)`."""
    request_tools = list(tools) or None
    eff_max_tokens = (
        max_tokens
        if max_tokens is not None
        else (deps.config.llm_max_tokens or DEFAULT_LLM_MAX_TOKENS)
    )
    eff_temperature = DEFAULT_LLM_TEMPERATURE if temperature is None else temperature

    request = LLMRequest(
        model=model,
        messages=messages,
        tools=request_tools,
        max_tokens=eff_max_tokens,
        temperature=eff_temperature,
        # The router uses each route's own setting instead.
        reasoning_effort=deps.config.llm_reasoning_effort,
        suggested_effort=suggested_effort,
        cache_key=cache_key,
    )
    primary_response: LLMResponse | None = None
    primary_error: BaseException | None = None

    if deps.llm_router is not None:
        for attempt in range(2):
            try:
                routed = await deps.llm_router.complete(
                    request,
                    preferred_tier=preferred_tier,
                    allowed_route_ids=allowed_route_ids,
                )
                if routed.finish_reason != "error" or attempt == 1:
                    did_fallback = bool(routed.routing_meta and routed.routing_meta.fallback_used)
                    return routed, did_fallback, False
                primary_response = routed
            except Exception as exc:  # noqa: BLE001
                primary_error = exc
                if attempt == 1 or not _is_transient_router_error(exc):
                    break
            await asyncio.sleep(0.4)
    else:
        try:
            primary_response = await deps.llm.complete(request)
            if primary_response.finish_reason != "error":
                return primary_response, False, False
        except Exception as exc:  # noqa: BLE001
            primary_error = exc

        if deps.escalation_model and deps.escalation_model != model:
            try:
                esc_response = await deps.llm.complete(
                    replace(request, model=deps.escalation_model)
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
            provider=getattr(deps.llm, "kind", "openai-compatible"),
            model=model,
        ),
        False,
        True,
    )


def _small_model(deps: SupportAgentDeps) -> Callable[[LLMRequest], Awaitable[LLMResponse]]:
    """Cheapest configured route, used to label the customer's message."""
    router = deps.llm_router
    if router is None:
        return deps.llm.complete

    async def _complete(req: LLMRequest) -> LLMResponse:
        return await router.complete(req, preferred_tier="fast")

    return _complete


async def run_support_agent(
    agent_input: SupportAgentInput,
    deps: SupportAgentDeps,
) -> SupportAgentResult:
    """Full 4-layer cost-defense funnel: L0 Exact -> L1 Semantic -> L2 Hybrid RAG -> L3 Agent Loop."""
    now_fn = deps.now or (lambda: datetime.now(UTC))
    day = get_utc_day_key(now_fn())
    query = unicodedata.normalize("NFC", agent_input.query).strip()
    lang = agent_input.lang
    emit = agent_input.on_stream_event
    if emit is not None:
        emit(
            AgentStreamEvent(
                type="status",
                phase="searching",
                message="Đang tra cứu thông tin..."
                if lang == "vi"
                else "Looking up information...",
            )
        )

    profile = agent_input.profile
    policy = agent_input.execution_policy
    role_can_use_cache = True if policy is None else policy.can_use_cache
    history = trim_history(
        agent_input.history, PROFILE_HISTORY_MESSAGES if profile else MAX_HISTORY_MESSAGES
    )
    images = list(agent_input.images) if agent_input.images else None
    has_images = bool(images)
    is_single_turn = len(history) == 0

    kb_version = await get_active_kb_version(deps.kv, deps.db)
    try:
        persona: AgentPersonaConfig | None = agent_input.persona or await get_agent_persona(deps.db)
    except Exception:  # noqa: BLE001
        persona = None
    own_contacts = official_contacts(persona).all()
    web_search_permitted = (profile is None or WEB_SEARCH_TOOL_NAME in profile.tools) and (
        policy is None
        or policy.allowed_tools is None
        or WEB_SEARCH_TOOL_NAME in policy.allowed_tools
    )
    web_search_key = (
        await resolve_web_search_key(deps.db, deps.config) if web_search_permitted else None
    )
    web_search = web_search_key is not None
    cache_version = await resolve_answer_cache_version(
        deps.kv,
        deps.db,
        agent_input.principal,
        web_search=web_search,
        persona=persona,
        channel_notes=agent_input.channel_notes,
        role_version=policy.role_version if policy is not None else None,
        agent_config_version=profile.version if profile is not None else None,
    )

    try:
        bypass_hot_keywords = await get_bypass_hot_data_keywords(
            deps.db, lang, principal=agent_input.principal
        )
    except Exception:  # noqa: BLE001
        bypass_hot_keywords = []
    is_bypass_hot_query = is_live_data_intent(query, bypass_hot_keywords)

    # -------------------------------------------------------------------------
    # Layer 0: Exact / FAQ Chip Cache (KV, single-turn text-only)
    # -------------------------------------------------------------------------
    if (
        role_can_use_cache
        and profile is None
        and is_single_turn
        and not has_images
        and not is_bypass_hot_query
    ):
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
            l0_result = SupportAgentResult(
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
            if emit is not None:
                _emit_text_deltas(emit, l0_result.answer)
                emit(AgentStreamEvent(type="done", result=l0_result))
            return l0_result

    # -------------------------------------------------------------------------
    # Load existing Lead Slot Memory (when session_id is available)
    # -------------------------------------------------------------------------
    existing_lead_state: LeadState | None = None
    if agent_input.session_id and profile is None:
        with contextlib.suppress(Exception):
            existing_lead_state = await get_lead_state(deps.db, agent_input.session_id)

    # -------------------------------------------------------------------------
    # Parallel Decision Router + Query Embedding (L0 miss -> net latency ~0 ms)
    # -------------------------------------------------------------------------
    query_vector: list[float] | None = None
    decision_outcome: DecisionOutcome | None = None
    requested_tier: PreferredRouteTier | None = None
    active_mode: Literal["cost-saver", "sales-pro"] = (
        persona.mode if persona is not None and profile is None else "cost-saver"
    )
    planned: PlannedTurn | None = None
    decision_history = [DecisionHistoryMessage(role=m.role, content=m.content) for m in history]
    customer_memory = format_customer_memory(existing_lead_state, lang)
    rag_search_query = (
        ""
        if not query
        else expand_contextual_query(
            query,
            history=history,
            products_discussed=(
                existing_lead_state.products_discussed if existing_lead_state is not None else None
            ),
        )
    )

    if (
        deps.decision_router is not None
        and query
        and not agent_input.budget_exceeded
        and profile is None
    ):

        async def _run_decision() -> Any:
            try:
                assert deps.decision_router is not None
                return await deps.decision_router.decide(
                    DecisionInput(
                        query=query,
                        lang=lang,
                        recent_history=decision_history,
                        has_images=has_images,
                        budget_exceeded=agent_input.budget_exceeded,
                        brand_name=persona.brand_name if persona is not None else None,
                        mode=active_mode,
                    )
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("agent-loop: decision_router failed: %s", exc)
                return None

        async def _run_embed() -> list[float] | None:
            if has_images:
                return None
            embed_one = getattr(deps.embeddings, "embed_one", None)
            if not callable(embed_one):
                return None
            try:
                vec = await embed_one(rag_search_query)
                return list(vec) if vec else None
            except Exception:  # noqa: BLE001
                return None

        async def _run_plan() -> PlannedTurn | None:
            if active_mode != "sales-pro":
                return None
            try:
                return await plan_customer_turn(
                    query=query,
                    history=decision_history,
                    lang=lang,
                    state=(
                        existing_lead_state.policy
                        if existing_lead_state is not None
                        else PolicyState()
                    ),
                    memory=customer_memory,
                    complete=_small_model(deps),
                    model=deps.primary_model,
                    config=deps.config,
                    own_contacts=own_contacts,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("agent-loop: turn planning failed: %s", exc)
                return None

        dec_res, embedded_vec, planned = await asyncio.gather(
            _run_decision(), _run_embed(), _run_plan()
        )
        if embedded_vec:
            query_vector = embedded_vec
        if dec_res is not None:
            decision_outcome = (
                apply_plan_to_decision(dec_res.outcome, planned.plan)
                if planned is not None
                else dec_res.outcome
            )
            if active_mode == "sales-pro":
                requested_tier = resolve_effective_route_tier(decision_outcome, dec_res.config)

    # -------------------------------------------------------------------------
    # Layer 1: Safe Semantic Cache (Vector + SQLite, single-turn text-only + non-live)
    # -------------------------------------------------------------------------
    voice = read_voice_cues(
        query,
        history,
        lang,
        no_question=planned is not None and planned.plan.forbids_question,
        mirror_address=persona is not None and persona.vi_register.user_pronoun == "anh/chị",
    )
    # A similar question from someone else must not get a reply that says "anh" to a "chị".
    semantic_cache_ok = deps.config.semantic_cache_enabled and voice.customer_address is None
    allow_l1_lookup = (
        role_can_use_cache
        and semantic_cache_ok
        and profile is None
        and is_single_turn
        and not has_images
        and not agent_input.budget_exceeded
        and not is_bypass_hot_query
        and (
            active_mode != "sales-pro"
            or decision_outcome is None
            or decision_outcome.cache_safe is not False
        )
    )

    if allow_l1_lookup:
        try:
            l1_res = await lookup_semantic_cache(
                deps.db,
                deps.vector_store,
                deps.embeddings,
                query=query,
                lang=lang,
                kb_version=cache_version,
                history=history,
                query_vector=query_vector,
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
                l1_result = SupportAgentResult(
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
                if emit is not None:
                    _emit_text_deltas(emit, l1_result.answer)
                    emit(AgentStreamEvent(type="done", result=l1_result))
                return l1_result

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
            if profile is not None:
                rag_result = await hybrid_search(
                    deps.db,
                    deps.vector_store,
                    rag_search_query,
                    principal=agent_input.principal,
                    embeddings=deps.embeddings,
                    lang=lang,
                    query_vector=query_vector,
                    top_k=profile.retrieval_config.top_k,
                    max_tokens=profile.retrieval_config.max_context_tokens,
                    search_mode=profile.retrieval_config.search_mode,
                )
            else:
                rag_result = await hybrid_search(
                    deps.db,
                    deps.vector_store,
                    rag_search_query,
                    principal=agent_input.principal,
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

    hot_data = ResolvedHotDataContext(items=[], catalog=[], total_chars=0)
    if profile is None or HOT_DATA_TOOL in profile.tools:
        try:
            hot_data = await resolve_hot_data_for_turn(
                db=deps.db,
                query=query,
                lang=lang,
                rag_chunks=rag_result.chunks,
                max_total_chars=deps.config.hot_data_max_total_chars,
                principal=agent_input.principal,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("agent-loop: hot-data resolution failed: %s", exc)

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
            ),
            persona=persona,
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
        budget_result = SupportAgentResult(
            answer=build_budget_degraded_answer(lang, rag_result.chunks, persona),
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
        if emit is not None:
            _emit_text_deltas(emit, budget_result.answer)
            emit(AgentStreamEvent(type="done", result=budget_result))
        return budget_result

    # -------------------------------------------------------------------------
    # Layer 3: Agentic LLM Loop (max_steps = 3) with Static Prefix Caching
    # -------------------------------------------------------------------------
    if query:
        effective_query = query
    elif profile is not None:
        effective_query = image_only_query(lang)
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

    use_persona_prompt = profile is None and persona is not None and persona.mode == "sales-pro"
    sales_guidance = (
        get_stage_guidance(decision_outcome.sales_stage, lang)
        if (use_persona_prompt and decision_outcome is not None)
        else None
    )

    # Query Golden QA only when golden_qa_count > 0 (0 vector queries when empty),
    # reusing already-computed query_vector.
    golden_examples = []
    if query and profile is None:
        try:
            golden_examples = await search_golden_qa(
                deps.db,
                deps.vector_store,
                deps.embeddings,
                lang=lang,
                query_vector=query_vector,
                query=query,
                threshold=deps.config.golden_qa_threshold,
                schedule_bg=lambda coro: _schedule_background(coro, deps),
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("agent-loop: search_golden_qa failed: %s", exc)
            golden_examples = []

    plan = planned.plan if planned is not None and use_persona_prompt else None
    suggested_effort = suggest_effort(decision_outcome)
    tone_guidance = build_tone_guidance(decision_outcome, lang)
    voice_guidance = "\n".join(filter(None, [build_voice_guidance(voice, lang), tone_guidance]))

    if profile is not None:
        tools = select_profile_tools(
            profile,
            query,
            history,
            has_hot_data=bool(hot_data.items or hot_data.catalog),
            web_search=web_search,
            own_contacts=own_contacts,
            execution_policy=policy,
        )
        system_message = build_profile_system_message(
            profile,
            web_search=web_search,
            channel_notes=agent_input.channel_notes,
            execution_policy=policy,
        )
    else:
        handoff_card_allowed = (plan is None or plan.card_policy != "blocked") and (
            policy is None or policy.handoff_rule != "disabled"
        )
        tools = build_tool_definitions(
            web_search=web_search,
            handoff_card=handoff_card_allowed,
        )
        if policy is not None and policy.allowed_tools is not None:
            tools = [t for t in tools if t.name in policy.allowed_tools]
        system_message = (
            build_static_system_message(
                persona, lang, web_search=web_search, channel_notes=agent_input.channel_notes
            )
            if use_persona_prompt
            else build_static_system_message(
                web_search=web_search, channel_notes=agent_input.channel_notes
            )
        )
    allowed_tool_names = frozenset(tool.name for tool in tools)

    allowed_route_ids: tuple[str, ...] | None = (
        policy.allowed_route_ids
        if (policy is not None and policy.allowed_route_ids)
        else (
            tuple(profile.model_config.route_ids)
            if (profile is not None and profile.model_config.route_ids)
            else None
        )
    )
    if policy is not None and policy.preferred_tier is not None:
        effective_tier: PreferredRouteTier | None = policy.preferred_tier
    elif profile is not None and profile.model_config.preferred_tier != "auto":
        effective_tier = profile.model_config.preferred_tier
    else:
        effective_tier = requested_tier
    profile_temperature = profile.model_config.temperature if profile is not None else None
    profile_max_tokens = profile.model_config.max_tokens if profile is not None else None

    messages: list[LLMMessage] = [
        system_message,
        *[LLMMessage(role=msg.role, content=sanitize_history_text(msg.content)) for msg in history],
        LLMMessage(
            role="user",
            content=build_dynamic_user_turn(
                query=effective_query,
                lang=lang,
                chunks=rag_result.chunks,
                hot_data=hot_data,
                sales_guidance=sales_guidance,
                customer_memory=customer_memory,
                golden_examples=golden_examples,
                action_guidance=build_action_guidance(plan, lang) if plan is not None else None,
                voice_guidance=voice_guidance if use_persona_prompt else None,
                tool_hint=build_web_search_hint(decision_outcome, lang) if web_search else None,
            ),
            images=images,
        ),
    ]

    if emit is not None:
        emit(
            AgentStreamEvent(
                type="status",
                phase="thinking",
                message="Đang soạn câu trả lời..." if lang == "vi" else "Drafting response...",
            )
        )

    max_steps = max(1, deps.config.max_agent_steps)
    channel_version = (
        channel_notes_version(agent_input.channel_notes) if agent_input.channel_notes else None
    )
    if profile is not None:
        cache_key = resolve_cache_key(
            kb_version, f"{profile.agent_id}-{profile.version}", lang, channel_version
        )
    elif use_persona_prompt and persona is not None:
        cache_key = resolve_cache_key(kb_version, persona.version, lang, channel_version)
    else:
        cache_key = resolve_cache_key(kb_version, channel_version=channel_version)
    usage = empty_usage()
    if planned is not None:
        _add_usage(usage, planned.usage)
    tools_used: list[str] = []
    tool_evidence: list[str] = []
    web_searches = 0
    web_results: list[WebSearchResult] = []
    handoff_card: HandoffCard | None = None
    active_model = deps.primary_model
    escalated = False
    has_error = False
    llm_calls = planned.llm_calls if planned is not None else 0
    steps_used = 0
    finish_reason: LLMFinishReason = "stop"
    final_answer = ""
    provider_used: ProviderKind | None = None
    model_used: str | None = None
    route_id: str | None = None
    fallback_used = False
    route_cache_eligible = True
    cost_input_per_1m: float | None = None
    cost_output_per_1m: float | None = None

    for step in range(1, max_steps + 1):
        steps_used = step
        is_final_step = step == max_steps
        if profile_temperature is not None:
            step_temperature = profile_temperature
        elif decision_outcome is not None:
            step_temperature = resolve_dynamic_temperature(
                decision_outcome.sales_stage, active_mode, step > 1
            )
        else:
            step_temperature = DEFAULT_LLM_TEMPERATURE
        response, did_escalate, threw = await _call_llm_with_escalation(
            deps,
            model=active_model,
            messages=messages,
            cache_key=cache_key,
            tools=tools,
            temperature=step_temperature,
            max_tokens=profile_max_tokens,
            preferred_tier=effective_tier,
            allowed_route_ids=allowed_route_ids,
            suggested_effort=suggested_effort,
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
        if response.routing_meta:
            if response.routing_meta.route_id:
                route_id = response.routing_meta.route_id
            if response.routing_meta.fallback_used:
                fallback_used = True
            if response.routing_meta.cache_eligible is False:
                route_cache_eligible = False
            if (
                response.routing_meta.cost_input_per_1m is not None
                or response.routing_meta.cost_output_per_1m is not None
            ):
                cost_input_per_1m = response.routing_meta.cost_input_per_1m
                cost_output_per_1m = response.routing_meta.cost_output_per_1m

        if did_escalate:
            escalated = True
            if deps.llm_router is None:
                active_model = deps.escalation_model
        _add_usage(usage, response.usage)
        finish_reason = response.finish_reason

        if threw or response.finish_reason == "error":
            has_error = True
            final_answer = response.content.strip() or build_fallback_answer(lang, persona)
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
                if tool_call.name not in allowed_tool_names:
                    outcome = _ExecutedToolOutcome(
                        ok=False,
                        output={"error": "Tool not permitted for this role"},
                    )
                else:
                    web_searches += tool_call.name == "web_search"
                    if tool_call.name == "web_search" and web_searches > MAX_WEB_SEARCHES_PER_TURN:
                        outcome = _ExecutedToolOutcome(
                            ok=True,
                            output={
                                "error": "Search limit for this message reached. "
                                "Answer with what you have."
                            },
                        )
                    else:
                        outcome = await asyncio.wait_for(
                            _execute_single_tool_call(
                                tool_call,
                                deps,
                                persona=persona,
                                principal=agent_input.principal,
                                web_search_key=web_search_key,
                                allowed_tool_names=allowed_tool_names,
                            ),
                            timeout=_tool_timeout_ms(tool_call.name, deps.config) / 1000,
                        )
            except Exception as exc:  # noqa: BLE001
                step_had_tool_error = True
                outcome = _ExecutedToolOutcome(
                    ok=False,
                    output=safe_tool_error(tool_call.name, exc),
                )

            if not outcome.ok:
                step_had_tool_error = True
            if outcome.handoff_card is not None:
                handoff_card = outcome.handoff_card
            if outcome.added_sources:
                for src in outcome.added_sources:
                    if src not in sources:
                        sources.append(src)

            tool_content = sanitize_tool_output(outcome.output)
            if outcome.web_results is not None:
                web_results.extend(outcome.web_results)
                # A stranger's phone number or link in a page must not pass as one of ours.
                tool_evidence.extend(
                    f"{page.url}\n{strip_contacts(f'{page.title} {page.snippet}')}"
                    for page in outcome.web_results
                )
            elif outcome.ok and tool_call.name != "build_handoff_card":
                # The card echoes customer text, so it proves nothing.
                tool_evidence.append(tool_content)
            messages.append(
                LLMMessage(
                    role="tool",
                    tool_call_id=tool_call.id,
                    tool_name=tool_call.name,
                    content=tool_content,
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
                tools=(),
                temperature=profile_temperature,
                max_tokens=profile_max_tokens,
                preferred_tier=effective_tier,
                allowed_route_ids=allowed_route_ids,
                suggested_effort=suggested_effort,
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
        final_answer = build_fallback_answer(lang, persona)
        finish_reason = "error"

    # Auto-build handoff card if model omitted build_handoff_card when promised/ready/phone left.
    # Runs before `can_cache` so responses carrying a handoff card are never cached.
    policy_allows_handoff = policy is None or (
        policy.handoff_rule != "disabled"
        and (policy.allowed_tools is None or HANDOFF_TOOL in policy.allowed_tools)
    )
    if (
        handoff_card is None
        and not has_error
        and policy_allows_handoff
        and (query if profile is None else HANDOFF_TOOL in profile.tools)
    ):
        if profile is not None and profile.handoff_rule == "after_attempts":
            stage: SalesStageChoice | None = "support_escalation"
        else:
            stage = decision_outcome.sales_stage if decision_outcome is not None else None
        missing_intent = resolve_missing_handoff(
            query=query,
            answer=final_answer,
            lang=lang,
            sales_pro=use_persona_prompt,
            sales_stage=stage,
            plan=plan,
            own_contacts=own_contacts,
        )
        if missing_intent is not None:
            card, _ = await execute_build_handoff_card(
                BuildHandoffCardArgs(
                    intent=missing_intent,
                    summary=query[:600] or _PICTURE_ONLY_SUMMARY[lang],
                    lang=lang,
                ),
                db=deps.db,
                persona=persona,
                now=deps.now,
            )
            handoff_card = card

    # Checked after the card guard: "I sent you a card" is only true once the card exists.
    answer_clean = True
    if not has_error:

        async def _repair(instruction: str) -> LLMResponse | None:
            response, _, threw = await _call_llm_with_escalation(
                deps,
                model=active_model,
                messages=[
                    *messages,
                    LLMMessage(role="assistant", content=final_answer),
                    LLMMessage(role="user", content=instruction),
                ],
                cache_key=cache_key,
                tools=(),
                temperature=profile_temperature,
                max_tokens=profile_max_tokens,
                preferred_tier=effective_tier,
                allowed_route_ids=allowed_route_ids,
            )
            return None if threw or response.finish_reason == "error" else response

        checked = await check_answer(
            final_answer,
            DraftContext(
                lang=lang,
                evidence=[
                    messages[0].content,
                    *[chunk.content for chunk in rag_result.chunks],
                    *[item.content for item in hot_data.items],
                    *[example.answer for example in golden_examples],
                    *tool_evidence,
                ],
                user_texts=[query, *[m.content for m in history if m.role == "user"]],
                allowed_contacts=own_contacts,
                handoff_card_created=handoff_card is not None,
            ),
            mode=deps.config.verifier_mode,
            repair=_repair,
        )
        answer_clean = checked.clean
        for extra in checked.responses:
            llm_calls += 1
            _add_usage(usage, extra.usage)
        final_answer = (
            build_unverified_answer(lang, persona) if checked.rejected else checked.answer
        )
        if use_persona_prompt and not checked.rejected:
            final_answer = polish_reply(final_answer, voice, lang)
    sources.extend(cited_web_sources(web_results, final_answer))

    # -------------------------------------------------------------------------
    # Post-Response Pipeline (background callbacks)
    # Anti-Poisoning Cache Policy:
    # never cache fallback responses, non-eligible routes, unsafe decisions, or handoffs.
    # -------------------------------------------------------------------------
    used_non_cacheable_tool = any(t in NON_CACHEABLE_TOOLS for t in tools_used)
    live_intent = is_bypass_hot_query
    decision_cache_safe = (
        decision_outcome.cache_safe is not False
        if (use_persona_prompt and decision_outcome is not None)
        else True
    )
    est_cost_usd = estimate_cost_usd(
        usage,
        cost_input_per_1m=cost_input_per_1m,
        cost_output_per_1m=cost_output_per_1m,
    )
    can_cache = (
        role_can_use_cache
        and profile is None
        and is_single_turn
        and not has_images
        and not has_error
        and not fallback_used
        and route_cache_eligible
        and decision_cache_safe
        and handoff_card is None
        and answer_clean
        and (plan is None or plan.action == "answer")
        and finish_reason not in ("error", "length")
        and not used_non_cacheable_tool
        and not live_intent
        and bool(final_answer.strip())
    )

    lead_memory_hook: Callable[[], Awaitable[LeadState | None]] | None = None
    if agent_input.session_id and profile is None:
        sid = agent_input.session_id
        stage_for_mem = decision_outcome.sales_stage if decision_outcome is not None else None
        ts_for_mem = now_fn()

        async def _update_lead_memory() -> LeadState | None:
            return await update_lead_state_for_turn(
                deps.db,
                session_id=sid,
                user_text=query,
                assistant_text=final_answer,
                sales_stage=stage_for_mem,
                existing_state=existing_lead_state,
                now=ts_for_mem,
                policy_state=plan.next_state if plan is not None else None,
                own_contacts=own_contacts,
            )

        lead_memory_hook = _update_lead_memory

    async def _post_tasks() -> None:
        tasks: list[Awaitable[Any]] = [
            record_daily_usage_metrics(
                deps.db,
                day=day,
                layer="l3",
                llm_calls=llm_calls,
                usage=usage,
                cost_input_per_1m=cost_input_per_1m,
                cost_output_per_1m=cost_output_per_1m,
            )
        ]
        if lead_memory_hook is not None and not agent_input.defer_post_turn:
            tasks.append(lead_memory_hook())

        if handoff_card is not None and agent_input.session_id and not agent_input.defer_post_turn:
            base_url = (agent_input.admin_base_url or "").rstrip("/")
            admin_url = f"{base_url}/admin#conversations/{agent_input.session_id}"
            tasks.append(
                notify_lead_once(
                    deps.config,
                    deps.kv,
                    LeadAlert(
                        session_id=agent_input.session_id,
                        intent=handoff_card.intent,
                        title=handoff_card.title,
                        summary=handoff_card.summary,
                        user_message=query,
                        admin_url=admin_url,
                        timestamp=now_fn().astimezone(UTC).isoformat().replace("+00:00", "Z"),
                    ),
                    http_client=deps.http_client,
                    force=contains_phone_number(query, own_contacts),
                )
            )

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
                    enabled=semantic_cache_ok,
                )
            )
        await asyncio.gather(*tasks, return_exceptions=True)

    _schedule_background(_post_tasks(), deps)

    final_result = SupportAgentResult(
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
        decision=decision_outcome,
        tier_used=effective_tier,
        est_cost_usd=est_cost_usd,
        lead_memory_hook=lead_memory_hook,
        turn_plan=plan,
    )
    if emit is not None:
        _emit_text_deltas(emit, final_result.answer)
        emit(AgentStreamEvent(type="done", result=final_result))
    return final_result


async def run_support_agent_stream(
    agent_input: SupportAgentInput,
    deps: SupportAgentDeps,
) -> AsyncIterator[AgentStreamEvent]:
    """Streaming wrapper over `run_support_agent` yielding SSE-ready `status`, `delta`, and `done` events."""
    queue: asyncio.Queue[AgentStreamEvent | None] = asyncio.Queue()
    run_error: BaseException | None = None

    def _push(ev: AgentStreamEvent) -> None:
        queue.put_nowait(ev)

    stream_input = dataclasses.replace(agent_input, on_stream_event=_push)

    async def _runner() -> None:
        nonlocal run_error
        try:
            await run_support_agent(stream_input, deps)
        except BaseException as exc:  # noqa: BLE001
            run_error = exc
        finally:
            queue.put_nowait(None)

    task = asyncio.create_task(_runner())
    try:
        while True:
            item = await queue.get()
            if item is None:
                break
            yield item
        await task
        if run_error is not None:
            raise run_error
    finally:
        if not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
