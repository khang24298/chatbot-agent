"""Version tag for cached answers: changes whenever something that shapes an answer changes."""

from __future__ import annotations

import logging
import re

from app.cache.exact_cache import get_active_kb_version
from app.hot_data.store import compose_cache_version, get_active_hot_version
from app.identity import Principal, public_visitor
from app.persona.store import get_agent_persona
from app.storage.db import Database
from app.storage.kv_store import KVStore

logger = logging.getLogger(__name__)

# Bump when a prompt or policy change makes previously cached answers wrong.
ANSWER_REVISION = "4"

_UNSAFE_KEY_CHARS_RE = re.compile(r"[^A-Za-z0-9._:-]")


async def resolve_answer_cache_version(
    kv: KVStore,
    db: Database,
    principal: Principal | None = None,
    *,
    web_search: bool = False,
) -> str:
    """Combine everything that shapes an answer into one KV-key-safe version.

    `web_search`: whether that tool is offered, which changes the prompt.
    """
    scope = (principal or public_visitor()).cache_scope
    data_version = compose_cache_version(
        await get_active_kb_version(kv, db),
        await get_active_hot_version(kv, db),
    )
    try:
        persona_version = (await get_agent_persona(db)).version
    except Exception as exc:  # noqa: BLE001
        logger.warning("answer-version: persona lookup failed: %s", exc)
        persona_version = "unknown"
    return _UNSAFE_KEY_CHARS_RE.sub(
        "_",
        f"{data_version}:p{persona_version}:r{ANSWER_REVISION}:a{scope}"
        + (":web" if web_search else ""),
    )
