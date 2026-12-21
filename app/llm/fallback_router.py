"""Ordered cross-provider fallback router with modality-aware cooldowns."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Callable
from datetime import UTC, datetime

import httpx

from app.config import AppConfig
from app.llm.factory import create_llm_adapter_for_route, is_route_api_key_configured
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
    RoutingMeta,
)
from app.llm.secret_vault import load_vault_key_map
from app.llm.types import LLMAdapter, LLMProviderError, LLMRequest, LLMResponse
from app.storage.db import Database

logger = logging.getLogger(__name__)
_HTTP_STATUS_RE = re.compile(r"HTTP\s+(\d{3})")


def extract_error_status(err: BaseException | None) -> int | None:
    if isinstance(err, LLMProviderError):
        return err.status
    if err is not None:
        match = _HTTP_STATUS_RE.search(str(err))
        if match:
            return int(match.group(1))
    return None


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
    """Routes LLM calls across ordered cross-provider routes with modality-aware cooldowns."""

    def __init__(
        self,
        *,
        db: Database,
        config: AppConfig,
        http_client: httpx.AsyncClient | None = None,
        now: Callable[[], datetime] | None = None,
        adapter_factory: Callable[[ModelRouteConfig], LLMAdapter] | None = None,
    ) -> None:
        self._db = db
        self._config = config
        self._http_client = http_client
        self._now = now or (lambda: datetime.now(UTC))
        self._custom_adapter_factory = adapter_factory

    async def resolve_candidate_routes(
        self,
        routing_config: ModelRoutingConfig,
        modality: RouteModality,
        vault_keys: dict[str, str] | None = None,
    ) -> list[ModelRouteConfig]:
        now_ms = int(self._now().timestamp() * 1000)
        enabled_routes = [
            route
            for route in routing_config.routes
            if route.enabled
            and (modality != "vision" or route.supports_vision)
            and is_route_api_key_configured(route, self._config, vault_keys)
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

        return [*active, *cooled_down]

    async def complete(self, req: LLMRequest) -> LLMResponse:
        routing_res, vault_keys = await asyncio.gather(
            load_effective_routing_config(self._db, self._config, now=self._now),
            load_vault_key_map(self._db, self._config, now=self._now),
        )
        routing_config = routing_res.config
        modality: RouteModality = "vision" if request_has_images(req) else "text"

        candidates = await self.resolve_candidate_routes(routing_config, modality, vault_keys)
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

        for route in candidates:
            try:
                adapter = (
                    self._custom_adapter_factory(route)
                    if self._custom_adapter_factory is not None
                    else create_llm_adapter_for_route(
                        route,
                        self._config,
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
                        cache_key=req.cache_key,
                        stream=req.stream,
                        timeout_ms=(
                            route.timeout_ms
                            if route.timeout_ms is not None
                            else (req.timeout_ms or DEFAULT_ROUTE_TIMEOUT_MS)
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

                    primary_route = next((r for r in routing_config.routes if r.enabled), None)
                    response.routing_meta = RoutingMeta(
                        route_id=route.id,
                        provider=route.provider,
                        model=response.model or route.model,
                        fallback_used=(
                            len(attempts) > 1
                            or (primary_route is not None and route.id != primary_route.id)
                        ),
                        attempts=attempts,
                    )
                    return response
                except Exception as exc:  # noqa: BLE001
                    latency_ms = max(0, int((time.monotonic() - started) * 1000))
                    status = extract_error_status(exc)
                    err_msg = str(exc)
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

                    should_retry_same = (retry + 1 < max_attempts_per_route) and (
                        status == 429 or (status is not None and status >= 500) or status is None
                    )
                    if not should_retry_same:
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
