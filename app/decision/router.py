"""Decision Router orchestration, bypass guards, fail-open fallback, and SQLite persistence.

Parity with local-mcp-support-agent/src/decision/router.ts (zero Cloudflare deps).
"""

from __future__ import annotations

import json
import logging
import re
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from weakref import WeakKeyDictionary

import httpx

from app.config import AppConfig
from app.decision.heuristic import HeuristicDecisionAdapter
from app.decision.jev_adapter import JevDecisionAdapter
from app.decision.types import (
    DecisionAdapter,
    DecisionConfig,
    DecisionInput,
    DecisionOutcome,
    normalize_decision_config,
)
from app.llm.secret_vault import load_vault_key_map
from app.resilience import CircuitBreaker
from app.storage.db import Database

logger = logging.getLogger(__name__)

DECISION_ROUTER_META_KEY = "decision_router_v1"
_DECISION_CONFIG_TTL_MS = 15_000

# Shared by all chat turns: while the model is down, customers do not wait for its timeout.
DECISION_BREAKER = CircuitBreaker(failures=3, cooldown_seconds=60)

TRIVIAL_SHORT_PATTERN = re.compile(
    r"^(ok|oke|okay|hi|hello|hey|alo|chao|chao ban|chao shop|chao em|"
    r"cam on|thanks|thank you|tks|ty|u|uh|vang|da|vang a|da a|oke a|ok a|bye|tam biet)"
    r"[!.,?\s]*$",
    re.IGNORECASE,
)


@dataclass(slots=True)
class _CachedDecisionConfig:
    config: DecisionConfig
    loaded_at_ms: int


@dataclass(slots=True)
class DecisionBypassResult:
    bypass: bool
    reason: str | None = None


@dataclass(slots=True)
class DecisionRouterResult:
    outcome: DecisionOutcome
    config: DecisionConfig


_decision_config_cache_by_db: WeakKeyDictionary[Database, _CachedDecisionConfig] = (
    WeakKeyDictionary()
)


def clear_decision_config_cache(db: Database | None = None) -> None:
    if db is not None:
        _decision_config_cache_by_db.pop(db, None)
    else:
        _decision_config_cache_by_db.clear()


async def get_decision_config(
    db: Database,
    *,
    bypass_cache: bool = False,
    now_ms: int | None = None,
) -> DecisionConfig:
    current_ms = int(time.time() * 1000) if now_ms is None else now_ms

    if not bypass_cache:
        cached = _decision_config_cache_by_db.get(db)
        if cached is not None and (current_ms - cached.loaded_at_ms) < _DECISION_CONFIG_TTL_MS:
            return cached.config

    try:
        row = await db.fetchone(
            "SELECT value FROM kb_meta WHERE key = ?",
            (DECISION_ROUTER_META_KEY,),
        )
        raw_val = str(row["value"]) if row and row.get("value") is not None else ""
        if raw_val.strip().startswith("{"):
            parsed_json = json.loads(raw_val)
            normalized = normalize_decision_config(parsed_json)
            _decision_config_cache_by_db[db] = _CachedDecisionConfig(
                config=normalized,
                loaded_at_ms=current_ms,
            )
            return normalized
    except Exception as exc:  # noqa: BLE001
        logger.warning("decision-router: failed to load config from SQLite, using default: %s", exc)

    fallback = normalize_decision_config()
    _decision_config_cache_by_db[db] = _CachedDecisionConfig(
        config=fallback,
        loaded_at_ms=current_ms,
    )
    return fallback


async def save_decision_config(
    db: Database,
    input_data: Any,
    *,
    now: datetime | None = None,
) -> DecisionConfig:
    normalized = normalize_decision_config(input_data)
    ts_dt = now or datetime.now(UTC)
    ts_iso = ts_dt.isoformat().replace("+00:00", "Z")

    await db.execute(
        """
        INSERT INTO kb_meta (key, value, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET
          value = excluded.value,
          updated_at = excluded.updated_at
        """,
        (
            DECISION_ROUTER_META_KEY,
            json.dumps(normalized.to_api_dict(), ensure_ascii=False),
            ts_iso,
        ),
        commit=True,
    )

    _decision_config_cache_by_db[db] = _CachedDecisionConfig(
        config=normalized,
        loaded_at_ms=int(ts_dt.timestamp() * 1000),
    )
    DECISION_BREAKER.reset()
    return normalized


def check_decision_bypass(input_data: DecisionInput) -> DecisionBypassResult:
    """Code Guards (0 ms): bypass external Decision Model calls when deterministic.

    Bypasses on: L0 cache hit, attached images, budget exceeded, `cost-saver` mode,
    or trivial short greeting/ack <= 12 chars.
    """
    if input_data.l0_hit:
        return DecisionBypassResult(bypass=True, reason="l0_cache_hit")
    if input_data.has_images:
        return DecisionBypassResult(bypass=True, reason="has_images")
    if input_data.budget_exceeded:
        return DecisionBypassResult(bypass=True, reason="budget_exceeded")
    if input_data.mode == "cost-saver":
        return DecisionBypassResult(bypass=True, reason="cost_saver_mode")

    trimmed = unicodedata.normalize("NFC", input_data.query).strip()
    folded_short = "".join(
        ch for ch in unicodedata.normalize("NFD", trimmed) if unicodedata.category(ch) != "Mn"
    )
    folded_short = folded_short.replace("đ", "d").replace("Đ", "d").lower()

    if len(trimmed) == 0 or (
        len(trimmed) <= 12 and TRIVIAL_SHORT_PATTERN.match(folded_short) is not None
    ):
        return DecisionBypassResult(bypass=True, reason="trivial_short_message")

    return DecisionBypassResult(bypass=False, reason=None)


class DecisionRouter:
    """Orchestrates pluggable Decision adapters with bypass guards and fail-open fallback."""

    def __init__(
        self,
        *,
        db: Database,
        config: AppConfig,
        http_client: httpx.AsyncClient | None = None,
        now: Callable[[], datetime] | None = None,
        adapter_override: DecisionAdapter | None = None,
        breaker: CircuitBreaker | None = None,
    ) -> None:
        self._db = db
        self._config = config
        self._http_client = http_client
        self._now = now or (lambda: datetime.now(UTC))
        self._heuristic = HeuristicDecisionAdapter()
        self._adapter_override = adapter_override
        self._breaker = breaker

    async def _resolve_external_api_key(self, api_key_env: str) -> str | None:
        try:
            vault_keys = await load_vault_key_map(self._db, self._config, now=self._now)
            from_vault = (vault_keys.get(api_key_env) or "").strip()
            if from_vault:
                return from_vault
        except Exception:  # noqa: BLE001
            pass

        from_env = (self._config.fallback_api_keys.get(api_key_env) or "").strip()
        return from_env or None

    async def _ask(self, adapter: DecisionAdapter, input_data: DecisionInput) -> DecisionOutcome:
        if self._breaker is None:
            return await adapter.decide(input_data)
        if self._breaker.is_open:
            raise RuntimeError("decision model failed repeatedly, skipping it for now")
        try:
            outcome = await adapter.decide(input_data)
        except Exception:
            self._breaker.record_failure()
            raise
        self._breaker.record_success()
        return outcome

    async def decide(
        self,
        input_data: DecisionInput,
        config_override: DecisionConfig | None = None,
    ) -> DecisionRouterResult:
        decision_cfg = (
            config_override
            if config_override is not None
            else await get_decision_config(
                self._db,
                now_ms=int(self._now().timestamp() * 1000),
            )
        )
        guard = check_decision_bypass(input_data)

        if guard.bypass:
            base = await self._heuristic.decide(input_data)
            return DecisionRouterResult(
                config=decision_cfg,
                outcome=base.model_copy(update={"bypassed": True, "bypass_reason": guard.reason}),
            )

        if self._adapter_override is None and decision_cfg.provider == "heuristic":
            outcome = await self._heuristic.decide(input_data)
            return DecisionRouterResult(config=decision_cfg, outcome=outcome)

        try:
            adapter: DecisionAdapter
            if self._adapter_override is not None:
                adapter = self._adapter_override
            elif decision_cfg.provider == "typesafe-jev":
                api_key = await self._resolve_external_api_key(decision_cfg.api_key_env)
                if not api_key:
                    raise ValueError(
                        f'Missing API key "{decision_cfg.api_key_env}" for typesafe-jev'
                    )
                adapter = JevDecisionAdapter(
                    api_key=api_key,
                    endpoint=decision_cfg.endpoint,
                    model=decision_cfg.model,
                    timeout_ms=decision_cfg.timeout_ms,
                    http_client=self._http_client,
                )
            else:
                raise ValueError(
                    f'Unsupported decision provider "{decision_cfg.provider}" in Docker edition'
                )

            outcome = await self._ask(adapter, input_data)
            return DecisionRouterResult(config=decision_cfg, outcome=outcome)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "decision-router: external decision failed, failing open to heuristic: %s",
                exc,
            )
            fallback = await self._heuristic.decide(input_data)
            # Fail-open to Tier 1 (`standard_consult`) when external decision times out or errors
            safe_tier = "standard_consult" if fallback.tier == "faq_simple" else fallback.tier
            return DecisionRouterResult(
                config=decision_cfg,
                outcome=fallback.model_copy(
                    update={"tier": safe_tier, "fallback_to_default": True}
                ),
            )
