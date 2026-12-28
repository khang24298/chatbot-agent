"""Who answers on a connection: its agent, effective chat role, policy, and 4-tier persona."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.agent.profile import AgentProfile
from app.channels.registry import WEBSITE
from app.channels.store import Connection
from app.custom_agents.store import get_agent
from app.custom_agents.types import AgentPersonaOverride
from app.identity import Principal
from app.identity.principal import Assurance
from app.persona.channel_override import (
    ChannelPersonaOverride,
    apply_override,
    build_channel_notes,
)
from app.persona.store import compute_persona_version, get_agent_persona
from app.persona.types import AgentPersonaConfig, ViRegister
from app.roles.resolver import compute_effective_policy
from app.roles.store import resolve_user_role
from app.roles.types import ChatRole, EffectiveExecutionPolicy
from app.storage.db import Database


@dataclass(frozen=True, slots=True)
class ResolvedBot:
    # None is the default bot.
    profile: AgentProfile | None
    # The documents and hot-data policies this user may read on this connection.
    principal: Principal
    persona: AgentPersonaConfig
    # Added to the system prompt; empty when agent persona, channel override, and role add nothing.
    channel_notes: str
    role: ChatRole
    execution_policy: EffectiveExecutionPolicy


def _given(**values: Any) -> dict[str, Any]:
    return {name: value for name, value in values.items() if value is not None}


def _apply_agent_persona(
    persona: AgentPersonaConfig, agent_persona: AgentPersonaOverride
) -> AgentPersonaConfig:
    """Apply a custom agent's structured persona overrides onto the base persona."""
    if not agent_persona.to_api_dict():
        return persona

    register_updates = _given(
        bot_pronoun=agent_persona.bot_pronoun,
        user_pronoun=agent_persona.user_pronoun,
        warmth_level=agent_persona.warmth_level,
        use_emoji=agent_persona.use_emoji,
    )
    if agent_persona.banned_phrases:
        register_updates["banned_phrases"] = list(
            dict.fromkeys([*persona.vi_register.banned_phrases, *agent_persona.banned_phrases])
        )
    register = (
        persona.vi_register.model_copy(update=register_updates)
        if register_updates
        else persona.vi_register
    )

    playbook_updates = _given(
        closing_style=agent_persona.closing_style,
        max_paragraph_lines=agent_persona.max_paragraph_lines,
    )
    sales_playbook = (
        persona.sales_playbook.model_copy(update=playbook_updates)
        if playbook_updates
        else persona.sales_playbook
    )

    contact_updates = _given(
        zalo_phone=agent_persona.zalo_phone,
        telegram_handle=agent_persona.telegram_handle,
        support_email=agent_persona.support_email,
        hotline=agent_persona.hotline,
        primary_contact=agent_persona.primary_contact,
    )
    contacts = (
        persona.contacts.model_copy(update=contact_updates) if contact_updates else persona.contacts
    )

    strict_guardrails = (
        list(dict.fromkeys([*persona.strict_guardrails, *agent_persona.strict_guardrails]))
        if agent_persona.strict_guardrails
        else persona.strict_guardrails
    )

    merged = persona.model_copy(
        update={
            "vi_register": register,
            "sales_playbook": sales_playbook,
            "contacts": contacts,
            "strict_guardrails": strict_guardrails,
        }
    )
    return merged.model_copy(update={"version": compute_persona_version(merged)})


def _merge_override_for_notes(
    agent_persona: AgentPersonaOverride | None,
    channel_override: ChannelPersonaOverride,
) -> ChannelPersonaOverride:
    """Merge Agent persona + Channel override (channel wins) for `build_channel_notes`."""
    if agent_persona is None or not agent_persona.to_api_dict():
        return channel_override

    note_parts: list[str] = [
        f"- Quy tắc bắt buộc: {rule}" for rule in agent_persona.strict_guardrails
    ]
    if agent_persona.notes:
        note_parts.append(agent_persona.notes)
    if channel_override.notes:
        note_parts.append(channel_override.notes)

    return ChannelPersonaOverride.model_construct(
        bot_pronoun=(
            channel_override.bot_pronoun
            if channel_override.bot_pronoun is not None
            else agent_persona.bot_pronoun
        ),
        user_pronoun=(
            channel_override.user_pronoun
            if channel_override.user_pronoun is not None
            else agent_persona.user_pronoun
        ),
        warmth_level=(
            channel_override.warmth_level
            if channel_override.warmth_level is not None
            else agent_persona.warmth_level
        ),
        use_emoji=(
            channel_override.use_emoji
            if channel_override.use_emoji is not None
            else agent_persona.use_emoji
        ),
        max_paragraph_lines=(
            channel_override.max_paragraph_lines
            if channel_override.max_paragraph_lines is not None
            else agent_persona.max_paragraph_lines
        ),
        closing_style=(
            channel_override.closing_style
            if channel_override.closing_style is not None
            else agent_persona.closing_style
        ),
        extra_banned_phrases=list(
            dict.fromkeys([*agent_persona.banned_phrases, *channel_override.extra_banned_phrases])
        ),
        zalo_phone=(
            channel_override.zalo_phone
            if channel_override.zalo_phone is not None
            else agent_persona.zalo_phone
        ),
        telegram_handle=(
            channel_override.telegram_handle
            if channel_override.telegram_handle is not None
            else agent_persona.telegram_handle
        ),
        support_email=(
            channel_override.support_email
            if channel_override.support_email is not None
            else agent_persona.support_email
        ),
        hotline=(
            channel_override.hotline
            if channel_override.hotline is not None
            else agent_persona.hotline
        ),
        primary_contact=(
            channel_override.primary_contact
            if channel_override.primary_contact is not None
            else agent_persona.primary_contact
        ),
        notes="\n".join(note_parts) if note_parts else None,
    )


async def resolve_bot(
    db: Database,
    connection: Connection,
    *,
    session_id: str,
    external_user_id: str | None = None,
    reply_notes: str = "",
) -> ResolvedBot:
    """Resolve agent, chat role, execution policy, principal, and 4-tier persona for a turn.

    Raises LookupError when the connection's custom agent does not exist: another bot must not
    answer in its place.
    """
    agent = await get_agent(db, connection.agent_id) if connection.agent_id is not None else None
    if connection.agent_id is not None and agent is None:
        raise LookupError(f"agent {connection.agent_id} does not exist")

    clean_user_id = (
        external_user_id.strip() if external_user_id and external_user_id.strip() else None
    )
    role, role_source = await resolve_user_role(
        db, connection.id, connection.default_role_id, clean_user_id
    )

    execution_policy = compute_effective_policy(
        role=role,
        role_source=role_source,
        agent_kb_ids=agent.knowledge_base_ids if agent is not None else None,
        agent_tools=agent.tools if agent is not None else None,
        agent_handoff_rule=agent.handoff_rule if agent is not None else None,
        agent_model_config=agent.model_config if agent is not None else None,
        agent_retrieval_config=agent.retrieval_config if agent is not None else None,
    )

    profile: AgentProfile | None = None
    if agent is not None:
        profile = AgentProfile(
            agent_id=agent.id,
            version=agent.version,
            instructions=agent.instructions,
            tools=frozenset(agent.tools),
            handoff_rule=agent.handoff_rule,
            model_config=agent.model_config,
            retrieval_config=agent.retrieval_config,
        )

    assurance: Assurance = "channel" if (clean_user_id and connection.id != WEBSITE) else "none"
    principal = Principal(
        subject=f"{connection.id}:{clean_user_id}" if clean_user_id else f"visitor:{session_id}",
        policy_ids=execution_policy.policy_ids,
        assurance=assurance,
        role_id=role.id,
    )

    # 4-tier Persona merge: Global -> Agent -> Channel Override -> Role instructions.
    persona = await get_agent_persona(db)
    if agent is not None:
        # A custom agent has its own voice; the default bot's must not show in fixed replies.
        persona = persona.model_copy(update={"vi_register": ViRegister()})
        persona = _apply_agent_persona(persona, agent.persona)
    persona = apply_override(persona, connection.persona_override)

    merged_override = _merge_override_for_notes(
        agent.persona if agent is not None else None,
        connection.persona_override,
    )
    base_notes = build_channel_notes(merged_override, reply_notes)
    role_notes = execution_policy.role_instructions.strip()
    if base_notes and role_notes:
        channel_notes = f"{base_notes}\n\n{role_notes}"
    else:
        channel_notes = base_notes or role_notes

    return ResolvedBot(
        profile=profile,
        principal=principal,
        persona=persona,
        channel_notes=channel_notes,
        role=role,
        execution_policy=execution_policy,
    )
