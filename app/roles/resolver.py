"""Pure fail-closed policy intersection resolver between an Agent and a ChatRole."""

from __future__ import annotations

from collections.abc import Sequence

from app.agent.profile import HandoffRule
from app.custom_agents.types import AgentModelConfig, AgentRetrievalConfig
from app.identity import PUBLIC_POLICY
from app.rag.kb_admin import INTERNAL_POLICY
from app.roles.types import (
    ChatRole,
    EffectiveExecutionPolicy,
    EffectiveHandoffRule,
    EffectivePreferredTier,
    RoleSource,
)


def build_role_prompt_notes(role: ChatRole) -> str:
    """Format additive role instructions for the system prompt, or empty string when unset."""
    text = role.instructions.strip()
    if not text:
        return ""
    return f"## Chính sách cho vai trò hiện tại\n{text}"


def compute_effective_policy(
    *,
    role: ChatRole,
    role_source: RoleSource,
    agent_kb_ids: Sequence[str] | None,
    agent_tools: Sequence[str] | None,
    agent_handoff_rule: HandoffRule | None,
    agent_model_config: AgentModelConfig | None,
    agent_retrieval_config: AgentRetrievalConfig | None,
) -> EffectiveExecutionPolicy:
    """Intersect Agent capabilities with ChatRole restrictions (pure, fail-closed)."""
    if agent_kb_ids is None:
        if role.kb_access_mode == "all_agent_kbs":
            policy_ids: frozenset[str] = frozenset({PUBLIC_POLICY})
        else:
            policy_ids = frozenset(role.knowledge_base_ids) - {INTERNAL_POLICY}
    else:
        agent_kbs = frozenset(agent_kb_ids)
        if role.kb_access_mode == "all_agent_kbs":
            policy_ids = agent_kbs - {INTERNAL_POLICY}
        else:
            policy_ids = (agent_kbs & frozenset(role.knowledge_base_ids)) - {INTERNAL_POLICY}

    if role.tools_mode == "inherit_agent":
        allowed_tools: frozenset[str] | None = None
    elif agent_tools is not None:
        allowed_tools = (frozenset(agent_tools) | {"search_kb"}) & frozenset(role.allowed_tools)
    else:
        allowed_tools = frozenset(role.allowed_tools)

    handoff_rule: EffectiveHandoffRule | None
    if role.handoff_rule == "disabled":
        handoff_rule = "disabled"
    elif role.handoff_rule in ("always", "after_attempts"):
        handoff_rule = role.handoff_rule
    else:
        handoff_rule = agent_handoff_rule

    agent_routes = tuple(agent_model_config.route_ids) if agent_model_config is not None else ()
    role_routes = tuple(role.allowed_route_ids)
    if agent_routes and role_routes:
        agent_route_set = set(agent_routes)
        allowed_route_ids = tuple(rid for rid in role_routes if rid in agent_route_set)
    elif role_routes:
        allowed_route_ids = role_routes
    elif agent_routes:
        allowed_route_ids = agent_routes
    else:
        allowed_route_ids = ()

    preferred_tier: EffectivePreferredTier | None
    if role.preferred_tier != "inherit":
        preferred_tier = role.preferred_tier
    elif agent_model_config is not None and agent_model_config.preferred_tier != "auto":
        preferred_tier = agent_model_config.preferred_tier
    else:
        preferred_tier = None

    agent_cache_enabled = (
        agent_retrieval_config.semantic_cache_enabled
        if agent_retrieval_config is not None
        else True
    )
    can_use_cache = bool(role.can_use_cache and agent_cache_enabled)

    return EffectiveExecutionPolicy(
        role_id=role.id,
        role_version=role.version,
        role_source=role_source,
        policy_ids=policy_ids,
        allowed_tools=allowed_tools,
        handoff_rule=handoff_rule,
        allowed_route_ids=allowed_route_ids,
        preferred_tier=preferred_tier,
        rate_limit_per_10_min=role.rate_limit_per_10_min,
        rate_limit_per_day=role.rate_limit_per_day,
        can_use_cache=can_use_cache,
        role_instructions=build_role_prompt_notes(role),
    )
