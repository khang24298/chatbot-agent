"""SQLite kb_meta persistence + in-process cache for AgentPersonaConfig."""

from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from weakref import WeakKeyDictionary

from pydantic import ValidationError

from app.persona.types import (
    DEFAULT_LOCAL_MCP_PERSONA_INPUT,
    AgentPersonaConfig,
    AgentPersonaInput,
)
from app.storage.db import Database

logger = logging.getLogger(__name__)

PERSONA_META_KEY = "agent_persona_v1"
PERSONA_CACHE_TTL_MS = 15_000


@dataclass(slots=True)
class _PersonaCacheSlot:
    config: AgentPersonaConfig
    loaded_at_ms: float


_persona_cache_by_db: WeakKeyDictionary[Any, _PersonaCacheSlot] = WeakKeyDictionary()


def compute_persona_version(persona_input: AgentPersonaInput) -> str:
    """Compute a deterministic 12-char SHA-256 hash over canonical persona fields (excluding version)."""
    canonical_payload = {
        "mode": persona_input.mode,
        "brandName": persona_input.brand_name,
        "businessContext": persona_input.business_context,
        "viRegister": persona_input.vi_register.model_dump(by_alias=True, exclude_none=True),
        "salesPlaybook": persona_input.sales_playbook.model_dump(by_alias=True, exclude_none=True),
        "contacts": persona_input.contacts.model_dump(by_alias=True, exclude_none=True),
        "goldenDialoguesVi": [
            g.model_dump(by_alias=True, exclude_none=True)
            for g in persona_input.golden_dialogues_vi
        ],
        "goldenDialoguesEn": [
            g.model_dump(by_alias=True, exclude_none=True)
            for g in persona_input.golden_dialogues_en
        ],
        "strictGuardrails": list(persona_input.strict_guardrails),
        "productFactsVi": persona_input.product_facts_vi,
        "productFactsEn": persona_input.product_facts_en,
        "lastKnownRelease": (
            persona_input.last_known_release.model_dump(by_alias=True, exclude_none=True)
            if persona_input.last_known_release is not None
            else None
        ),
    }
    canonical = json.dumps(canonical_payload, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]


def build_default_persona() -> AgentPersonaConfig:
    parsed = AgentPersonaInput.model_validate(
        DEFAULT_LOCAL_MCP_PERSONA_INPUT.model_dump(by_alias=True)
    )
    version = compute_persona_version(parsed)
    return AgentPersonaConfig(**parsed.model_dump(), version=version)


def clear_persona_cache(db: Any | None = None) -> None:
    if db is None:
        _persona_cache_by_db.clear()
    else:
        _persona_cache_by_db.pop(db, None)


async def get_agent_persona(
    db: Database,
    *,
    bypass_cache: bool = False,
    now_ms: float | None = None,
) -> AgentPersonaConfig:
    current_ms = now_ms if now_ms is not None else time.time() * 1000.0

    if not bypass_cache:
        cached = _persona_cache_by_db.get(db)
        if cached is not None and (current_ms - cached.loaded_at_ms) < PERSONA_CACHE_TTL_MS:
            return cached.config

    try:
        row = await db.fetchone(
            "SELECT value FROM kb_meta WHERE key = ?",
            (PERSONA_META_KEY,),
        )
        if row and isinstance(row.get("value"), str) and row["value"].strip().startswith("{"):
            raw = json.loads(row["value"])
            parsed = AgentPersonaInput.model_validate(raw)
            version = compute_persona_version(parsed)
            config = AgentPersonaConfig(**parsed.model_dump(), version=version)
            _persona_cache_by_db[db] = _PersonaCacheSlot(config=config, loaded_at_ms=current_ms)
            return config
    except (ValidationError, json.JSONDecodeError, Exception) as exc:  # noqa: BLE001
        logger.warning("persona-store: failed to load persona from SQLite, using default: %s", exc)

    fallback = build_default_persona()
    _persona_cache_by_db[db] = _PersonaCacheSlot(config=fallback, loaded_at_ms=current_ms)
    return fallback


async def save_agent_persona(
    db: Database,
    raw_input: Any,
    *,
    now: datetime | None = None,
) -> AgentPersonaConfig:
    if isinstance(raw_input, AgentPersonaInput):
        parsed = AgentPersonaInput.model_validate(raw_input.model_dump(by_alias=True))
    else:
        parsed = AgentPersonaInput.model_validate(raw_input)

    version = compute_persona_version(parsed)
    config = AgentPersonaConfig(**parsed.model_dump(), version=version)

    dt = now if now is not None else datetime.now(UTC)
    iso = dt.astimezone(UTC).isoformat().replace("+00:00", "Z")
    payload_json = json.dumps(config.to_api_dict(), ensure_ascii=False)

    await db.execute(
        """INSERT INTO kb_meta (key, value, updated_at)
           VALUES (?, ?, ?)
           ON CONFLICT(key) DO UPDATE SET
             value = excluded.value,
             updated_at = excluded.updated_at""",
        (PERSONA_META_KEY, payload_json, iso),
        commit=True,
    )

    _persona_cache_by_db[db] = _PersonaCacheSlot(
        config=config,
        loaded_at_ms=dt.timestamp() * 1000.0,
    )
    return config
