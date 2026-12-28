"""Version tag for cached answers: changes whenever something that shapes an answer changes."""

from __future__ import annotations

import hashlib
import logging
import re

from app.cache.exact_cache import get_active_kb_version
from app.hot_data.store import compose_cache_version, get_active_hot_version
from app.identity import Principal, public_visitor
from app.persona.store import get_agent_persona
from app.persona.types import AgentPersonaConfig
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
    persona: AgentPersonaConfig | None = None,
    channel_notes: str = "",
    role_version: str | None = None,
    agent_config_version: str | None = None,
) -> str:
    """Combine everything that shapes an answer into one KV-key-safe version.

    `web_search`: whether that tool is offered, which changes the prompt.
    `persona`, `channel_notes`: as used where the customer writes. Channels with other pronouns
    or contacts must not share answers. Without a persona it is the saved one.
    `role_version`, `agent_config_version`: hashed into the version when non-empty so answers are
    never shared across different chat role policies or custom agent configurations.
    """
    scope = (principal or public_visitor()).cache_scope
    data_version = compose_cache_version(
        await get_active_kb_version(kv, db),
        await get_active_hot_version(kv, db),
    )
    try:
        persona_version = (persona or await get_agent_persona(db)).version
    except Exception as exc:  # noqa: BLE001
        logger.warning("answer-version: persona lookup failed: %s", exc)
        persona_version = "unknown"
    clean_role_version = role_version.strip() if role_version else ""
    clean_agent_version = agent_config_version.strip() if agent_config_version else ""
    return _UNSAFE_KEY_CHARS_RE.sub(
        "_",
        f"{data_version}:p{persona_version}:r{ANSWER_REVISION}:a{scope}"
        + (":web" if web_search else "")
        + (f":c{channel_notes_version(channel_notes)}" if channel_notes else "")
        + (f":rv{_short_hash(clean_role_version)}" if clean_role_version else "")
        + (f":ag{_short_hash(clean_agent_version)}" if clean_agent_version else ""),
    )


def _short_hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:8]


def channel_notes_version(channel_notes: str) -> str:
    return _short_hash(channel_notes)
