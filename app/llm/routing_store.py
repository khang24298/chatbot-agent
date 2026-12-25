"""SQLite model routing config store & modality-aware cooldown health tracking."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from app.config import AppConfig
from app.llm.factory import resolve_models
from app.llm.routing_types import (
    DEFAULT_COOLDOWN_SECONDS,
    DEFAULT_MAX_RETRIES_PER_ROUTE,
    DEFAULT_ROUTE_TIMEOUT_MS,
    ModelRouteConfig,
    ModelRoutingConfig,
    ModelRoutingConfigInput,
    RouteHealthRecord,
    RouteModality,
)
from app.llm.types import ProviderKind
from app.storage.db import Database

logger = logging.getLogger(__name__)

LLM_ROUTING_META_KEY = "llm_routing_config"
_ISOLATE_CACHE_TTL_MS = 15_000
_VALIDATION_TIMEOUT_SECONDS = 3.0


@dataclass(slots=True)
class _CachedRoutingEntry:
    source: Literal["db", "env"]
    config: ModelRoutingConfig
    expires_at_ms: int


@dataclass(slots=True)
class _IsolateCooldownState:
    cooldown_until_ms: int
    consecutive_failures: int


@dataclass(slots=True)
class IsolateCooldownInfo:
    in_cooldown: bool
    cooldown_until_ms: int
    consecutive_failures: int


@dataclass(slots=True)
class EffectiveRoutingResult:
    source: Literal["db", "env"]
    config: ModelRoutingConfig


_isolate_routing_cache: _CachedRoutingEntry | None = None
_isolate_cooldowns: dict[str, _IsolateCooldownState] = {}
# The last configuration that passed validation, with the raw text it came from.
_last_validated: dict[Literal["db", "env"], tuple[str, ModelRoutingConfig]] = {}


def make_route_health_key(route_id: str, modality: RouteModality) -> str:
    return f"{route_id}:{modality}"


def clear_isolate_routing_cache() -> None:
    global _isolate_routing_cache
    _isolate_routing_cache = None


def clear_isolate_cooldowns(route_id: str | None = None) -> None:
    if not route_id:
        _isolate_cooldowns.clear()
        return
    _isolate_cooldowns.pop(make_route_health_key(route_id, "text"), None)
    _isolate_cooldowns.pop(make_route_health_key(route_id, "vision"), None)


def get_isolate_cooldown(
    route_id: str,
    modality: RouteModality,
    now_ms: int | None = None,
) -> IsolateCooldownInfo:
    current_ms = int(time.time() * 1000) if now_ms is None else now_ms
    entry = _isolate_cooldowns.get(make_route_health_key(route_id, modality))
    if entry is None:
        return IsolateCooldownInfo(in_cooldown=False, cooldown_until_ms=0, consecutive_failures=0)
    return IsolateCooldownInfo(
        in_cooldown=entry.cooldown_until_ms > current_ms,
        cooldown_until_ms=entry.cooldown_until_ms,
        consecutive_failures=entry.consecutive_failures,
    )


def set_isolate_cooldown(
    route_id: str,
    modality: RouteModality,
    cooldown_until_ms: int,
    consecutive_failures: int,
) -> None:
    _isolate_cooldowns[make_route_health_key(route_id, modality)] = _IsolateCooldownState(
        cooldown_until_ms=cooldown_until_ms,
        consecutive_failures=consecutive_failures,
    )


def _default_api_key_env_for_provider(provider: ProviderKind) -> str | None:
    if provider == "openai-codex":
        return None  # Uses the ChatGPT account connected in /admin.
    if provider == "gemini":
        return "GEMINI_API_KEY"
    if provider == "openai":
        return "OPENAI_API_KEY"
    return "LLM_API_KEY"


def _iso_utc(dt: datetime | None = None) -> str:
    return (dt or datetime.now(UTC)).isoformat().replace("+00:00", "Z")


def build_env_default_routing_config(
    config: AppConfig,
    now: datetime | None = None,
) -> ModelRoutingConfig:
    models = resolve_models(config)
    now_iso = _iso_utc(now)

    routes: list[ModelRouteConfig] = [
        ModelRouteConfig.model_construct(
            id="primary",
            label=f"Primary ({config.llm_provider})",
            provider=config.llm_provider,
            model=models.primary_model,
            base_url=config.llm_base_url if config.llm_provider == "openai-compatible" else None,
            wire_api=config.llm_wire_api,
            send_cache_key=config.llm_send_cache_key,
            api_key_env=_default_api_key_env_for_provider(config.llm_provider),
            supports_vision=True,
            supports_tools=True,
            max_tokens=config.llm_max_tokens,
            timeout_ms=DEFAULT_ROUTE_TIMEOUT_MS,
            reasoning_effort=config.llm_reasoning_effort,
            enabled=True,
        )
    ]

    if models.escalation_model and models.escalation_model != models.primary_model:
        routes.append(
            ModelRouteConfig.model_construct(
                id="escalation",
                label=f"Escalation ({config.llm_provider})",
                provider=config.llm_provider,
                model=models.escalation_model,
                base_url=config.llm_base_url
                if config.llm_provider == "openai-compatible"
                else None,
                wire_api=config.llm_wire_api,
                send_cache_key=config.llm_send_cache_key,
                api_key_env=_default_api_key_env_for_provider(config.llm_provider),
                supports_vision=True,
                supports_tools=True,
                max_tokens=config.llm_max_tokens,
                timeout_ms=DEFAULT_ROUTE_TIMEOUT_MS,
                reasoning_effort=config.llm_reasoning_effort,
                enabled=True,
            )
        )

    if config.llm_fallback_models_json:
        try:
            parsed_json = json.loads(config.llm_fallback_models_json)
            if isinstance(parsed_json, list):
                combined = [r.to_api_dict() for r in routes] + parsed_json
                validated = ModelRoutingConfigInput.model_validate(
                    {
                        "cooldownSeconds": DEFAULT_COOLDOWN_SECONDS,
                        "maxRetriesPerRoute": DEFAULT_MAX_RETRIES_PER_ROUTE,
                        "routes": combined,
                    }
                )
                return ModelRoutingConfig(
                    version=1,
                    updated_at=now_iso,
                    updated_by="env-default",
                    cooldown_seconds=validated.cooldown_seconds,
                    max_retries_per_route=validated.max_retries_per_route,
                    routes=validated.routes,
                )
        except Exception:  # noqa: BLE001
            pass

    return ModelRoutingConfig(
        version=1,
        updated_at=now_iso,
        updated_by="env-default",
        cooldown_seconds=DEFAULT_COOLDOWN_SECONDS,
        max_retries_per_route=DEFAULT_MAX_RETRIES_PER_ROUTE,
        routes=routes,
    )


async def _validate_off_loop(
    source: Literal["db", "env"], raw: str, build: Callable[[], ModelRoutingConfig]
) -> ModelRoutingConfig:
    """Run `build` in a thread: it looks up each baseUrl in DNS, and a slow lookup on the event
    loop would freeze every customer's chat. When it takes too long, keep the result it gave for
    the same text before; text that never passed is not used."""
    try:
        config = await asyncio.wait_for(asyncio.to_thread(build), _VALIDATION_TIMEOUT_SECONDS)
    except TimeoutError:
        last = _last_validated.get(source)
        if last is None or last[0] != raw:
            raise
        logger.warning("model routing: DNS is slow, keeping the last %s configuration", source)
        return last[1]
    _last_validated[source] = (raw, config)
    return config


async def load_effective_routing_config(
    db: Database,
    config: AppConfig,
    *,
    bypass_cache: bool = False,
    now: Callable[[], datetime] | None = None,
) -> EffectiveRoutingResult:
    global _isolate_routing_cache
    now_dt = now() if now else datetime.now(UTC)
    now_ms = int(now_dt.timestamp() * 1000)

    if (
        not bypass_cache
        and _isolate_routing_cache is not None
        and _isolate_routing_cache.expires_at_ms > now_ms
    ):
        return EffectiveRoutingResult(
            source=_isolate_routing_cache.source,
            config=_isolate_routing_cache.config,
        )

    try:
        row = await db.fetchone(
            "SELECT value, updated_at FROM kb_meta WHERE key = ?",
            (LLM_ROUTING_META_KEY,),
        )
        if row and row.get("value"):
            text = str(row["value"])
            raw = json.loads(text)

            def _from_db() -> ModelRoutingConfig:
                validated = ModelRoutingConfigInput.model_validate(raw)
                return ModelRoutingConfig(
                    version=1,
                    updated_at=str(
                        raw.get("updatedAt") or row.get("updated_at") or _iso_utc(now_dt)
                    ),
                    updated_by="admin-api",
                    cooldown_seconds=validated.cooldown_seconds,
                    max_retries_per_route=validated.max_retries_per_route,
                    routes=validated.routes,
                )

            resolved = await _validate_off_loop("db", text, _from_db)
            _isolate_routing_cache = _CachedRoutingEntry(
                source="db",
                config=resolved,
                expires_at_ms=now_ms + _ISOLATE_CACHE_TTL_MS,
            )
            return EffectiveRoutingResult(source="db", config=resolved)
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "model routing: saved configuration not usable, using env: %s", type(exc).__name__
        )

    try:
        fallback = await _validate_off_loop(
            "env",
            repr(config),
            lambda: build_env_default_routing_config(config, now=now_dt),
        )
    except TimeoutError:
        # Only the routes in LLM_FALLBACK_MODELS_JSON need DNS; the primary one does not.
        fallback = build_env_default_routing_config(
            config.model_copy(update={"llm_fallback_models_json": None}), now=now_dt
        )
    _isolate_routing_cache = _CachedRoutingEntry(
        source="env",
        config=fallback,
        expires_at_ms=now_ms + _ISOLATE_CACHE_TTL_MS,
    )
    return EffectiveRoutingResult(source="env", config=fallback)


async def save_routing_config(
    db: Database,
    data: dict[str, Any] | ModelRoutingConfigInput,
    now: datetime | None = None,
) -> ModelRoutingConfig:
    parsed = (
        data
        if isinstance(data, ModelRoutingConfigInput)
        else await asyncio.to_thread(ModelRoutingConfigInput.model_validate, data)
    )
    saved = ModelRoutingConfig(
        version=1,
        updated_at=_iso_utc(now),
        updated_by="admin-api",
        cooldown_seconds=parsed.cooldown_seconds,
        max_retries_per_route=parsed.max_retries_per_route,
        routes=parsed.routes,
    )
    await db.execute(
        """
        INSERT INTO kb_meta (key, value, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET
          value = excluded.value,
          updated_at = excluded.updated_at
        """,
        (
            LLM_ROUTING_META_KEY,
            json.dumps(saved.to_api_dict(), ensure_ascii=False),
            saved.updated_at,
        ),
        commit=True,
    )
    clear_isolate_routing_cache()
    return saved


async def delete_routing_config_override(db: Database) -> None:
    await db.execute("DELETE FROM kb_meta WHERE key = ?", (LLM_ROUTING_META_KEY,), commit=True)
    clear_isolate_routing_cache()


async def list_route_health(db: Database) -> list[RouteHealthRecord]:
    try:
        rows = await db.fetchall(
            """
            SELECT route_key, route_id, modality, provider, model, consecutive_failures,
                   total_ok, total_fail, last_ok_at, last_error_at, last_error_status,
                   last_error_msg, cooldown_until, updated_at
            FROM llm_route_health
            ORDER BY route_id ASC, modality ASC
            """
        )
        return [
            RouteHealthRecord(
                route_key=str(r["route_key"]),
                route_id=str(r["route_id"]),
                modality=r["modality"],
                provider=r["provider"],
                model=str(r["model"]),
                consecutive_failures=int(r["consecutive_failures"]),
                total_ok=int(r["total_ok"]),
                total_fail=int(r["total_fail"]),
                last_ok_at=r["last_ok_at"],
                last_error_at=r["last_error_at"],
                last_error_status=r["last_error_status"],
                last_error_msg=r["last_error_msg"],
                cooldown_until=r["cooldown_until"],
                updated_at=str(r["updated_at"]),
            )
            for r in rows
        ]
    except Exception:  # noqa: BLE001
        return []


async def record_route_success(
    db: Database,
    *,
    route_id: str,
    modality: RouteModality,
    provider: ProviderKind,
    model: str,
    now: datetime,
) -> None:
    iso = _iso_utc(now)
    route_key = make_route_health_key(route_id, modality)
    set_isolate_cooldown(route_id, modality, 0, 0)

    with contextlib.suppress(Exception):
        await db.execute(
            """
            INSERT INTO llm_route_health
              (route_key, route_id, modality, provider, model, consecutive_failures,
               total_ok, total_fail, last_ok_at, cooldown_until, updated_at)
            VALUES (?, ?, ?, ?, ?, 0, 1, 0, ?, NULL, ?)
            ON CONFLICT(route_key) DO UPDATE SET
              provider = excluded.provider,
              model = excluded.model,
              consecutive_failures = 0,
              total_ok = total_ok + 1,
              last_ok_at = excluded.last_ok_at,
              cooldown_until = NULL,
              updated_at = excluded.updated_at
            """,
            (route_key, route_id, modality, provider, model, iso, iso),
            commit=True,
        )


async def record_route_failure(
    db: Database,
    *,
    route_id: str,
    modality: RouteModality,
    provider: ProviderKind,
    model: str,
    error_message: str,
    cooldown_seconds: int,
    now: datetime,
    status: int | None = None,
) -> None:
    iso = _iso_utc(now)
    now_ms = int(now.timestamp() * 1000)
    route_key = make_route_health_key(route_id, modality)
    prev = get_isolate_cooldown(route_id, modality, now_ms)
    next_failures = prev.consecutive_failures + 1

    eff_cooldown = cooldown_seconds
    if status in (401, 403):
        eff_cooldown = max(cooldown_seconds, 300)
    elif eff_cooldown > 0:
        multiplier = min(4, 2 ** max(0, next_failures - 1))
        eff_cooldown = min(600, eff_cooldown * multiplier)

    cooldown_until_ms = (now_ms + eff_cooldown * 1000) if eff_cooldown > 0 else 0
    cooldown_until_iso = (
        _iso_utc(now + timedelta(seconds=eff_cooldown)) if eff_cooldown > 0 else None
    )
    set_isolate_cooldown(route_id, modality, cooldown_until_ms, next_failures)

    with contextlib.suppress(Exception):
        await db.execute(
            """
            INSERT INTO llm_route_health
              (route_key, route_id, modality, provider, model, consecutive_failures,
               total_ok, total_fail, last_error_at, last_error_status, last_error_msg,
               cooldown_until, updated_at)
            VALUES (?, ?, ?, ?, ?, 1, 0, 1, ?, ?, ?, ?, ?)
            ON CONFLICT(route_key) DO UPDATE SET
              provider = excluded.provider,
              model = excluded.model,
              consecutive_failures = consecutive_failures + 1,
              total_fail = total_fail + 1,
              last_error_at = excluded.last_error_at,
              last_error_status = excluded.last_error_status,
              last_error_msg = excluded.last_error_msg,
              cooldown_until = excluded.cooldown_until,
              updated_at = excluded.updated_at
            """,
            (
                route_key,
                route_id,
                modality,
                provider,
                model,
                iso,
                status,
                error_message[:300],
                cooldown_until_iso,
                iso,
            ),
            commit=True,
        )


async def reset_route_cooldowns(
    db: Database,
    route_id: str | None = None,
    now: datetime | None = None,
) -> None:
    clear_isolate_cooldowns(route_id)
    iso = _iso_utc(now)
    try:
        if route_id:
            await db.execute(
                """
                UPDATE llm_route_health
                SET consecutive_failures = 0, cooldown_until = NULL, updated_at = ?
                WHERE route_id = ?
                """,
                (iso, route_id),
                commit=True,
            )
        else:
            await db.execute(
                """
                UPDATE llm_route_health
                SET consecutive_failures = 0, cooldown_until = NULL, updated_at = ?
                """,
                (iso,),
                commit=True,
            )
    except Exception:  # noqa: BLE001
        pass
