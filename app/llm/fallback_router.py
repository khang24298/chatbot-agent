"""Ordered cross-provider fallback router with tier-aware ordering, transient retry, and streaming."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import AsyncIterator, Callable, Sequence
from datetime import UTC, datetime
from typing import Literal

import httpx

from app.config import AppConfig
from app.llm.factory import create_llm_adapter_for_route, is_route_api_key_configured
from app.llm.openai_codex_auth import is_codex_connected
from app.llm.routing_store import (
    get_isolate_cooldown,
    list_route_health,
    load_effective_routing_config,
    make_route_health_key,
    record_route_failure,
    record_route_success,
)
from app.llm.routing_types import (
    DEFAULT_ROUTE_TIMEOUT_MS,
    ModelRouteConfig,
    ModelRoutingConfig,
    RouteAttempt,
    RouteModality,
    RouteTier,
    RoutingMeta,
)
from app.llm.secret_vault import load_vault_key_map
from app.llm.types import (
    LLMAdapter,
    LLMProviderError,
    LLMRequest,
    LLMResponse,
    LLMStreamChunk,
)
from app.storage.db import Database

logger = logging.getLogger(__name__)
_HTTP_STATUS_RE = re.compile(r"HTTP\s+(\d{3})")
_TRANSIENT_ERROR_RE = re.compile(
    r"408|429|500|502|503|504|timeout|timed out|abort|network|fetch failed|"
    r"econnreset|socket|rate limit|temporar|overloaded|unavailable|all.*routes.*failed",
    re.IGNORECASE,
)
_TRANSIENT_STATUS_CODES: frozenset[int] = frozenset({408, 429, 500, 502, 503, 504})

PreferredRouteTier = Literal["fast", "closer"]


def extract_error_status(err: BaseException | None) -> int | None:
    if isinstance(err, LLMProviderError):
        return err.status
    if err is not None:
        match = _HTTP_STATUS_RE.search(str(err))
        if match:
            return int(match.group(1))
    return None


def is_transient_router_error(err: BaseException | None) -> bool:
    """Return True for transient 408/429/5xx/timeout/network errors (commit 94bc388 parity)."""
    if err is None:
        return False
    if isinstance(err, (httpx.TimeoutException, httpx.NetworkError, TimeoutError, ConnectionError)):
        return True
    status = extract_error_status(err)
    if status in _TRANSIENT_STATUS_CODES:
        return True
    if status is not None and status >= 500:
        return True
    return _TRANSIENT_ERROR_RE.search(str(err)) is not None


def request_has_images(req: LLMRequest) -> bool:
    return any(bool(m.images) for m in req.messages)


def _parse_iso_ms(iso_str: str | None) -> int:
    if not iso_str:
        return 0
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        return int(dt.timestamp() * 1000)
    except ValueError:
        return 0


class FallbackLLMRouter:
    """Routes LLM calls across ordered cross-provider routes with tier & modality awareness."""

    def __init__(
        self,
        *,
        db: Database,
        config: AppConfig,
        http_client: httpx.AsyncClient | None = None,
        now: Callable[[], datetime] | None = None,
        adapter_factory: Callable[[ModelRouteConfig], LLMAdapter] | None = None,
        max_transient_rounds: int = 2,
        transient_retry_backoff_ms: int = 400,
    ) -> None:
        self._db = db
        self._config = config
        self._http_client = http_client
        self._now = now or (lambda: datetime.now(UTC))
        self._custom_adapter_factory = adapter_factory
        self._max_transient_rounds = max(1, min(3, int(max_transient_rounds)))
        self._transient_retry_backoff_ms = max(0, int(transient_retry_backoff_ms))

    @staticmethod
    def _sort_routes_by_tier(
        routes: list[ModelRouteConfig],
        preferred_tier: PreferredRouteTier | None = None,
    ) -> list[ModelRouteConfig]:
        if not preferred_tier or len(routes) <= 1:
            return routes

        def _rank_of(route: ModelRouteConfig) -> int:
            tier: RouteTier = route.tier or "any"
            if preferred_tier == "closer":
                if tier == "closer":
                    return 0
                if tier == "any":
                    return 1
                return 2
            # preferred_tier == "fast"
            if tier == "fast":
                return 0
            if tier == "any":
                return 1
            return 2

        return sorted(routes, key=_rank_of)

    async def resolve_candidate_routes(
        self,
        routing_config: ModelRoutingConfig,
        modality: RouteModality,
        vault_keys: dict[str, str] | None = None,
        preferred_tier: PreferredRouteTier | None = None,
        allowed_route_ids: Sequence[str] | None = None,
    ) -> list[ModelRouteConfig]:
        now_ms = int(self._now().timestamp() * 1000)
        cleaned_allowed = (
            list(dict.fromkeys(rid.strip() for rid in allowed_route_ids if rid and rid.strip()))
            if allowed_route_ids
            else []
        )
        if cleaned_allowed:
            by_id = {route.id: route for route in routing_config.routes}
            scoped_routes = [by_id[rid] for rid in cleaned_allowed if rid in by_id]
        else:
            scoped_routes = list(routing_config.routes)

        codex_connected = any(
            r.enabled and r.provider == "openai-codex" for r in scoped_routes
        ) and await is_codex_connected(self._db, self._config, now=self._now)
        enabled_routes = [
            route
            for route in scoped_routes
            if route.enabled
            and (modality != "vision" or route.supports_vision)
            and is_route_api_key_configured(
                route, self._config, vault_keys, codex_connected=codex_connected
            )
        ]

        if len(enabled_routes) <= 1:
            return enabled_routes

        db_health = await list_route_health(self._db)
        db_cooldown_by_key: dict[str, int] = {}
        for h in db_health:
            ts = _parse_iso_ms(h.cooldown_until)
            if ts > now_ms:
                db_cooldown_by_key[h.route_key] = ts

        active: list[ModelRouteConfig] = []
        cooled_down: list[ModelRouteConfig] = []
        for route in enabled_routes:
            iso_state = get_isolate_cooldown(route.id, modality, now_ms)
            db_until = db_cooldown_by_key.get(make_route_health_key(route.id, modality), 0)
            if iso_state.in_cooldown or db_until > now_ms:
                cooled_down.append(route)
            else:
                active.append(route)

        return [
            *self._sort_routes_by_tier(active, preferred_tier),
            *self._sort_routes_by_tier(cooled_down, preferred_tier),
        ]

    @staticmethod
    def _build_routing_meta(
        *,
        route: ModelRouteConfig,
        model_name: str | None,
        attempts: list[RouteAttempt],
        primary_route_id: str | None,
    ) -> RoutingMeta:
        return RoutingMeta(
            route_id=route.id,
            provider=route.provider,
            model=model_name or route.model,
            fallback_used=(
                len(attempts) > 1 or (primary_route_id is not None and route.id != primary_route_id)
            ),
            attempts=list(attempts),
            tier=route.tier or "any",
            cache_eligible=route.cache_eligible is not False,
            cost_input_per_1m=route.cost_input_per_1m,
            cost_output_per_1m=route.cost_output_per_1m,
        )

    async def complete(
        self,
        req: LLMRequest,
        *,
        preferred_tier: PreferredRouteTier | None = None,
        allowed_route_ids: Sequence[str] | None = None,
    ) -> LLMResponse:
        routing_res, vault_keys = await asyncio.gather(
            load_effective_routing_config(self._db, self._config, now=self._now),
            load_vault_key_map(self._db, self._config, now=self._now),
        )
        routing_config = routing_res.config
        modality: RouteModality = "vision" if request_has_images(req) else "text"

        candidates = await self.resolve_candidate_routes(
            routing_config,
            modality,
            vault_keys,
            preferred_tier=preferred_tier,
            allowed_route_ids=allowed_route_ids,
        )
        if not candidates:
            raise LLMProviderError(
                (
                    "No enabled vision-capable LLM route with a configured API key is available."
                    if modality == "vision"
                    else "No enabled LLM route with a configured API key is available."
                ),
                provider=self._config.llm_provider,
                model=req.model or self._config.llm_model or "unknown",
                code="no_eligible_route",
                retriable=False,
            )

        attempts: list[RouteAttempt] = []
        max_attempts_per_route = 1 + max(0, min(1, routing_config.max_retries_per_route))
        last_error: BaseException | None = None
        primary_route_id = (
            candidates[0].id
            if (preferred_tier or allowed_route_ids)
            else next((r.id for r in routing_config.routes if r.enabled), None)
        )

        for transient_round in range(self._max_transient_rounds):
            if transient_round > 0:
                if self._transient_retry_backoff_ms > 0:
                    await asyncio.sleep(self._transient_retry_backoff_ms / 1000.0)
                candidates = await self.resolve_candidate_routes(
                    routing_config,
                    modality,
                    vault_keys,
                    preferred_tier=preferred_tier,
                    allowed_route_ids=allowed_route_ids,
                )

            round_had_transient = False

            for route in candidates:
                try:
                    adapter = (
                        self._custom_adapter_factory(route)
                        if self._custom_adapter_factory is not None
                        else create_llm_adapter_for_route(
                            route,
                            self._config,
                            db=self._db,
                            http_client=self._http_client,
                            vault_keys=vault_keys,
                        )
                    )
                except Exception as exc:  # noqa: BLE001
                    attempts.append(
                        RouteAttempt(
                            route_id=route.id,
                            provider=route.provider,
                            model=route.model,
                            ok=False,
                            latency_ms=0,
                            error=str(exc),
                        )
                    )
                    last_error = exc
                    continue

                for retry in range(max_attempts_per_route):
                    started = time.monotonic()
                    try:
                        route_req = LLMRequest(
                            model=route.model,
                            messages=req.messages,
                            max_tokens=route.max_tokens
                            if route.max_tokens is not None
                            else req.max_tokens,
                            temperature=req.temperature,
                            tools=req.tools if route.supports_tools else None,
                            reasoning_effort=route.reasoning_effort,
                            suggested_effort=req.suggested_effort,
                            cache_key=req.cache_key,
                            stream=req.stream,
                            timeout_ms=(
                                req.timeout_ms
                                if req.timeout_ms is not None
                                else (
                                    route.timeout_ms
                                    if route.timeout_ms is not None
                                    else DEFAULT_ROUTE_TIMEOUT_MS
                                )
                            ),
                        )
                        response = await adapter.complete(route_req)
                        latency_ms = max(0, int((time.monotonic() - started) * 1000))

                        if response.finish_reason == "error" or (
                            not response.content.strip() and not response.tool_calls
                        ):
                            raise LLMProviderError(
                                f'Route "{route.id}" returned empty or error response '
                                f"(finishReason={response.finish_reason}).",
                                provider=route.provider,
                                model=route.model,
                                code="empty_or_error_response",
                                retriable=True,
                            )

                        attempts.append(
                            RouteAttempt(
                                route_id=route.id,
                                provider=route.provider,
                                model=response.model or route.model,
                                ok=True,
                                latency_ms=latency_ms,
                            )
                        )

                        await record_route_success(
                            self._db,
                            route_id=route.id,
                            modality=modality,
                            provider=route.provider,
                            model=route.model,
                            now=self._now(),
                        )

                        response.routing_meta = self._build_routing_meta(
                            route=route,
                            model_name=response.model,
                            attempts=attempts,
                            primary_route_id=primary_route_id,
                        )
                        return response
                    except Exception as exc:  # noqa: BLE001
                        latency_ms = max(0, int((time.monotonic() - started) * 1000))
                        status = extract_error_status(exc)
                        err_msg = str(exc)
                        transient = is_transient_router_error(exc)
                        if transient:
                            round_had_transient = True

                        attempts.append(
                            RouteAttempt(
                                route_id=route.id,
                                provider=route.provider,
                                model=route.model,
                                ok=False,
                                status=status,
                                latency_ms=latency_ms,
                                error=err_msg[:240],
                            )
                        )
                        last_error = exc

                        should_retry_same = (retry + 1 < max_attempts_per_route) and transient
                        if should_retry_same:
                            if self._transient_retry_backoff_ms > 0:
                                await asyncio.sleep(
                                    min(self._transient_retry_backoff_ms, 250) / 1000.0
                                )
                            continue

                        await record_route_failure(
                            self._db,
                            route_id=route.id,
                            modality=modality,
                            provider=route.provider,
                            model=route.model,
                            status=status,
                            error_message=err_msg,
                            cooldown_seconds=routing_config.cooldown_seconds,
                            now=self._now(),
                        )
                        break

            if not round_had_transient:
                break

        summary = " | ".join(
            f"{a.route_id}({a.provider}/{a.model}): {a.status or 'err'} {a.error or ''}"
            for a in attempts
        )
        raise LLMProviderError(
            f"All {len(attempts)} LLM route(s) failed: {summary}",
            provider=candidates[0].provider,
            model=candidates[0].model,
            status=extract_error_status(last_error),
            code="all_routes_failed",
            retriable=False,
            cause=last_error,
        )

    async def stream(
        self,
        req: LLMRequest,
        *,
        preferred_tier: PreferredRouteTier | None = None,
        allowed_route_ids: Sequence[str] | None = None,
    ) -> AsyncIterator[LLMStreamChunk]:
        """Stream chunks from the first eligible route, falling back before the first token.

        If a route's adapter does not implement `stream()`, seamlessly falls back to
        `adapter.complete()` and yields synthetic `text` + `tool_call` + `usage` + `done` chunks.
        """
        routing_res, vault_keys = await asyncio.gather(
            load_effective_routing_config(self._db, self._config, now=self._now),
            load_vault_key_map(self._db, self._config, now=self._now),
        )
        routing_config = routing_res.config
        modality: RouteModality = "vision" if request_has_images(req) else "text"

        candidates = await self.resolve_candidate_routes(
            routing_config,
            modality,
            vault_keys,
            preferred_tier=preferred_tier,
            allowed_route_ids=allowed_route_ids,
        )
        if not candidates:
            raise LLMProviderError(
                (
                    "No enabled vision-capable LLM route with a configured API key is available."
                    if modality == "vision"
                    else "No enabled LLM route with a configured API key is available."
                ),
                provider=self._config.llm_provider,
                model=req.model or self._config.llm_model or "unknown",
                code="no_eligible_route",
                retriable=False,
            )

        attempts: list[RouteAttempt] = []
        last_error: BaseException | None = None
        primary_route_id = (
            candidates[0].id
            if (preferred_tier or allowed_route_ids)
            else next((r.id for r in routing_config.routes if r.enabled), None)
        )

        for route in candidates:
            started = time.monotonic()
            emitted_text = False
            try:
                adapter = (
                    self._custom_adapter_factory(route)
                    if self._custom_adapter_factory is not None
                    else create_llm_adapter_for_route(
                        route,
                        self._config,
                        db=self._db,
                        http_client=self._http_client,
                        vault_keys=vault_keys,
                    )
                )
                route_req = LLMRequest(
                    model=route.model,
                    messages=req.messages,
                    max_tokens=route.max_tokens if route.max_tokens is not None else req.max_tokens,
                    temperature=req.temperature,
                    tools=req.tools if route.supports_tools else None,
                    reasoning_effort=route.reasoning_effort,
                    suggested_effort=req.suggested_effort,
                    cache_key=req.cache_key,
                    stream=True,
                    timeout_ms=(
                        req.timeout_ms
                        if req.timeout_ms is not None
                        else (
                            route.timeout_ms
                            if route.timeout_ms is not None
                            else DEFAULT_ROUTE_TIMEOUT_MS
                        )
                    ),
                )

                stream_fn = getattr(adapter, "stream", None)
                if callable(stream_fn):
                    saw_done = False
                    async for chunk in stream_fn(route_req):
                        if chunk.type == "text" and chunk.delta:
                            emitted_text = True
                        if chunk.type == "done":
                            saw_done = True
                            attempts.append(
                                RouteAttempt(
                                    route_id=route.id,
                                    provider=route.provider,
                                    model=route.model,
                                    ok=True,
                                    latency_ms=max(0, int((time.monotonic() - started) * 1000)),
                                )
                            )
                            await record_route_success(
                                self._db,
                                route_id=route.id,
                                modality=modality,
                                provider=route.provider,
                                model=route.model,
                                now=self._now(),
                            )
                            chunk.routing_meta = self._build_routing_meta(
                                route=route,
                                model_name=route.model,
                                attempts=attempts,
                                primary_route_id=primary_route_id,
                            )
                            yield chunk
                        else:
                            yield chunk

                    if not saw_done:
                        attempts.append(
                            RouteAttempt(
                                route_id=route.id,
                                provider=route.provider,
                                model=route.model,
                                ok=True,
                                latency_ms=max(0, int((time.monotonic() - started) * 1000)),
                            )
                        )
                        await record_route_success(
                            self._db,
                            route_id=route.id,
                            modality=modality,
                            provider=route.provider,
                            model=route.model,
                            now=self._now(),
                        )
                        yield LLMStreamChunk(
                            type="done",
                            finish_reason="stop",
                            routing_meta=self._build_routing_meta(
                                route=route,
                                model_name=route.model,
                                attempts=attempts,
                                primary_route_id=primary_route_id,
                            ),
                        )
                    return

                # Adapter lacks stream() -> graceful fallback to complete()
                response = await adapter.complete(route_req)
                latency_ms = max(0, int((time.monotonic() - started) * 1000))
                if response.finish_reason == "error" or (
                    not response.content.strip() and not response.tool_calls
                ):
                    raise LLMProviderError(
                        f'Route "{route.id}" returned empty or error response.',
                        provider=route.provider,
                        model=route.model,
                        code="empty_or_error_response",
                        retriable=True,
                    )
                attempts.append(
                    RouteAttempt(
                        route_id=route.id,
                        provider=route.provider,
                        model=response.model or route.model,
                        ok=True,
                        latency_ms=latency_ms,
                    )
                )
                await record_route_success(
                    self._db,
                    route_id=route.id,
                    modality=modality,
                    provider=route.provider,
                    model=route.model,
                    now=self._now(),
                )
                if response.content:
                    yield LLMStreamChunk(type="text", delta=response.content)
                for tc in response.tool_calls:
                    yield LLMStreamChunk(type="tool_call", tool_call=tc)
                yield LLMStreamChunk(type="usage", usage=response.usage)
                yield LLMStreamChunk(
                    type="done",
                    finish_reason=response.finish_reason,
                    routing_meta=self._build_routing_meta(
                        route=route,
                        model_name=response.model,
                        attempts=attempts,
                        primary_route_id=primary_route_id,
                    ),
                )
                return
            except Exception as exc:  # noqa: BLE001
                if emitted_text:
                    raise
                status = extract_error_status(exc)
                err_msg = str(exc)
                attempts.append(
                    RouteAttempt(
                        route_id=route.id,
                        provider=route.provider,
                        model=route.model,
                        ok=False,
                        status=status,
                        latency_ms=max(0, int((time.monotonic() - started) * 1000)),
                        error=err_msg[:240],
                    )
                )
                last_error = exc
                await record_route_failure(
                    self._db,
                    route_id=route.id,
                    modality=modality,
                    provider=route.provider,
                    model=route.model,
                    status=status,
                    error_message=err_msg,
                    cooldown_seconds=routing_config.cooldown_seconds,
                    now=self._now(),
                )

        raise LLMProviderError(
            f"All {len(attempts)} streaming LLM route(s) failed",
            provider=candidates[0].provider,
            model=candidates[0].model,
            status=extract_error_status(last_error),
            code="all_routes_failed",
            retriable=False,
            cause=last_error,
        )
