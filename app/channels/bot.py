"""Who answers on a connection: its one agent, with what the connection changes in the persona."""

from __future__ import annotations

from dataclasses import dataclass

from app.agent.profile import AgentProfile
from app.channels.store import Connection
from app.custom_agents.store import resolve_agent
from app.identity import Principal
from app.persona.channel_override import apply_override, build_channel_notes
from app.persona.store import get_agent_persona
from app.persona.types import AgentPersonaConfig, ViRegister
from app.storage.db import Database


@dataclass(frozen=True, slots=True)
class ResolvedBot:
    # None is the default bot.
    profile: AgentProfile | None
    # The documents it may read. Only the agent decides this, never the connection.
    principal: Principal
    persona: AgentPersonaConfig
    # Added to the system prompt; empty when the channel changes nothing.
    channel_notes: str


async def resolve_bot(
    db: Database, connection: Connection, *, session_id: str, reply_notes: str = ""
) -> ResolvedBot:
    """Raises when the agent is gone: another bot must not answer in its place."""
    profile, principal = await resolve_agent(db, connection.agent_id, session_id=session_id)
    persona = await get_agent_persona(db)
    if profile is not None:
        # A custom agent has its own voice; the default bot's must not show in fixed replies.
        persona = persona.model_copy(update={"vi_register": ViRegister()})
    return ResolvedBot(
        profile=profile,
        principal=principal,
        persona=apply_override(persona, connection.persona_override),
        channel_notes=build_channel_notes(connection.persona_override, reply_notes),
    )
