"""SQLite kb_meta persistence + in-process cache for ActiveLearningConfig."""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from weakref import WeakKeyDictionary

from pydantic import ValidationError

from app.learning.types import ActiveLearningConfig
from app.storage.db import Database

logger = logging.getLogger(__name__)

ACTIVE_LEARNING_META_KEY = "active_learning_config"
CONFIG_CACHE_TTL_MS = 30_000.0


@dataclass(slots=True)
class _ConfigCacheSlot:
    config: ActiveLearningConfig
    loaded_at_ms: float


_config_cache_by_db: WeakKeyDictionary[Database, _ConfigCacheSlot] = WeakKeyDictionary()


def clear_learning_config_cache(db: Database | None = None) -> None:
    if db is None:
        _config_cache_by_db.clear()
        return
    _config_cache_by_db.pop(db, None)


async def load_learning_config(
    db: Database,
    *,
    bypass_cache: bool = False,
    now_ms: float | None = None,
) -> ActiveLearningConfig:
    """Load ActiveLearningConfig from `kb_meta`, falling back to defaults."""
    current_ms = now_ms if now_ms is not None else time.time() * 1000.0

    if not bypass_cache:
        cached = _config_cache_by_db.get(db)
        if cached is not None and (current_ms - cached.loaded_at_ms) < CONFIG_CACHE_TTL_MS:
            return cached.config

    try:
        row = await db.fetchone(
            "SELECT value FROM kb_meta WHERE key = ?",
            (ACTIVE_LEARNING_META_KEY,),
        )
        if row and isinstance(row.get("value"), str) and row["value"].strip().startswith("{"):
            raw = json.loads(row["value"])
            parsed = ActiveLearningConfig.model_validate(raw)
            _config_cache_by_db[db] = _ConfigCacheSlot(config=parsed, loaded_at_ms=current_ms)
            return parsed
    except (ValidationError, json.JSONDecodeError, Exception) as exc:  # noqa: BLE001
        logger.warning("learning-config: failed to load from SQLite, using default: %s", exc)

    fallback = ActiveLearningConfig()
    _config_cache_by_db[db] = _ConfigCacheSlot(config=fallback, loaded_at_ms=current_ms)
    return fallback


async def save_learning_config(
    db: Database,
    raw_input: Any,
    *,
    now: datetime | None = None,
) -> ActiveLearningConfig:
    """Validate and persist ActiveLearningConfig into `kb_meta`."""
    if isinstance(raw_input, ActiveLearningConfig):
        parsed = ActiveLearningConfig.model_validate(raw_input.model_dump(by_alias=True))
    else:
        parsed = ActiveLearningConfig.model_validate(raw_input)

    dt = now if now is not None else datetime.now(UTC)
    iso = dt.astimezone(UTC).isoformat().replace("+00:00", "Z")
    payload_json = json.dumps(parsed.to_api_dict(), ensure_ascii=False)

    await db.execute(
        """INSERT INTO kb_meta (key, value, updated_at)
           VALUES (?, ?, ?)
           ON CONFLICT(key) DO UPDATE SET
             value = excluded.value,
             updated_at = excluded.updated_at""",
        (ACTIVE_LEARNING_META_KEY, payload_json, iso),
        commit=True,
    )

    _config_cache_by_db[db] = _ConfigCacheSlot(
        config=parsed,
        loaded_at_ms=dt.timestamp() * 1000.0,
    )
    return parsed
