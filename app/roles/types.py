"""Shared types and contracts for chat roles, per-channel user overrides, and execution policies."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator

from app.agent.profile import OPTIONAL_TOOLS
from app.rag.kb_admin import INTERNAL_POLICY

DEFAULT_GUEST_ROLE_ID = "guest"
ROLE_ID_PATTERN = r"^[a-z0-9][a-z0-9-]{0,39}$"

KbAccessMode = Literal["all_agent_kbs", "allowlist"]
ToolsMode = Literal["inherit_agent", "allowlist"]
RoleHandoffRule = Literal["inherit", "always", "after_attempts", "disabled"]
RolePreferredTier = Literal["inherit", "fast", "closer"]
EffectiveHandoffRule = Literal["always", "after_attempts", "disabled"]
EffectivePreferredTier = Literal["fast", "closer"]
RoleSource = Literal["override", "channel_default"]

ALL_AGENT_TOOLS: tuple[str, ...] = ("search_kb", *OPTIONAL_TOOLS)


def _blank_to_none(value: Any) -> Any:
    return None if isinstance(value, str) and not value.strip() else value


_BlankToNone = BeforeValidator(_blank_to_none)


class ChatRoleInput(BaseModel):
    """Admin input for creating or updating a chat role."""

    model_config = ConfigDict(populate_by_name=True, str_strip_whitespace=True, extra="forbid")

    id: Annotated[str | None, _BlankToNone] = Field(default=None, pattern=ROLE_ID_PATTERN)
    name: str = Field(..., min_length=1, max_length=80)
    description: str = Field(default="", max_length=500)
    kb_access_mode: KbAccessMode = Field(default="allowlist", alias="kbAccessMode")
    knowledge_base_ids: list[str] = Field(
        default_factory=list, max_length=50, alias="knowledgeBaseIds"
    )
    tools_mode: ToolsMode = Field(default="inherit_agent", alias="toolsMode")
    allowed_tools: list[str] = Field(default_factory=list, max_length=20, alias="allowedTools")
    handoff_rule: RoleHandoffRule = Field(default="inherit", alias="handoffRule")
    preferred_tier: RolePreferredTier = Field(default="inherit", alias="preferredTier")
    allowed_route_ids: list[str] = Field(
        default_factory=list, max_length=20, alias="allowedRouteIds"
    )
    rate_limit_per_10_min: int | None = Field(
        default=None, ge=1, le=10_000, alias="rateLimitPer10Min"
    )
    rate_limit_per_day: int | None = Field(default=None, ge=1, le=100_000, alias="rateLimitPerDay")
    can_use_cache: bool = Field(default=True, alias="canUseCache")
    instructions: str = Field(default="", max_length=4000)

    @field_validator("knowledge_base_ids")
    @classmethod
    def _reject_internal_policy(cls, ids: list[str]) -> list[str]:
        cleaned = [kb_id.strip() for kb_id in ids if isinstance(kb_id, str) and kb_id.strip()]
        if INTERNAL_POLICY in cleaned:
            raise ValueError("Internal documents cannot be granted to a chat role")
        return sorted(set(cleaned))

    @field_validator("allowed_tools")
    @classmethod
    def _known_tools(cls, tools: list[str]) -> list[str]:
        if unknown := set(tools) - set(ALL_AGENT_TOOLS):
            raise ValueError(f"Unknown tools: {', '.join(sorted(unknown))}")
        return sorted(set(tools))

    @field_validator("allowed_route_ids")
    @classmethod
    def _clean_route_ids(cls, route_ids: list[str]) -> list[str]:
        cleaned = [rid.strip() for rid in route_ids if isinstance(rid, str) and rid.strip()]
        return list(dict.fromkeys(cleaned))


@dataclass(frozen=True, slots=True)
class ChatRole:
    id: str
    name: str
    description: str
    is_system: bool
    kb_access_mode: KbAccessMode
    knowledge_base_ids: tuple[str, ...]
    tools_mode: ToolsMode
    allowed_tools: tuple[str, ...]
    handoff_rule: RoleHandoffRule
    preferred_tier: RolePreferredTier
    allowed_route_ids: tuple[str, ...]
    rate_limit_per_10_min: int | None
    rate_limit_per_day: int | None
    can_use_cache: bool
    instructions: str
    created_at: str
    updated_at: str

    @property
    def version(self) -> str:
        payload = json.dumps(
            [
                self.id,
                self.kb_access_mode,
                list(self.knowledge_base_ids),
                self.tools_mode,
                list(self.allowed_tools),
                self.handoff_rule,
                self.preferred_tier,
                list(self.allowed_route_ids),
                self.rate_limit_per_10_min,
                self.rate_limit_per_day,
                self.can_use_cache,
                self.instructions,
            ],
            separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode()).hexdigest()[:12]

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "isSystem": self.is_system,
            "kbAccessMode": self.kb_access_mode,
            "knowledgeBaseIds": list(self.knowledge_base_ids),
            "toolsMode": self.tools_mode,
            "allowedTools": list(self.allowed_tools),
            "handoffRule": self.handoff_rule,
            "preferredTier": self.preferred_tier,
            "allowedRouteIds": list(self.allowed_route_ids),
            "rateLimitPer10Min": self.rate_limit_per_10_min,
            "rateLimitPerDay": self.rate_limit_per_day,
            "canUseCache": self.can_use_cache,
            "instructions": self.instructions,
            "version": self.version,
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
        }


class ChannelUserRoleInput(BaseModel):
    """Admin input for assigning a role override to a specific user on a channel connection."""

    model_config = ConfigDict(populate_by_name=True, str_strip_whitespace=True, extra="forbid")

    role_id: str = Field(..., pattern=ROLE_ID_PATTERN, alias="roleId")
    display_name: Annotated[str | None, _BlankToNone] = Field(
        default=None, max_length=120, alias="displayName"
    )
    note: str = Field(default="", max_length=500)


@dataclass(frozen=True, slots=True)
class ChannelUserRole:
    connection_id: str
    user_id: str
    role_id: str
    display_name: str | None
    note: str
    updated_by: str
    created_at: str
    updated_at: str

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "connectionId": self.connection_id,
            "userId": self.user_id,
            "roleId": self.role_id,
            "displayName": self.display_name,
            "note": self.note,
            "updatedBy": self.updated_by,
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
        }


@dataclass(frozen=True, slots=True)
class EffectiveExecutionPolicy:
    """Computed fail-closed policy for a single turn after intersecting Agent and ChatRole."""

    role_id: str
    role_version: str
    role_source: RoleSource
    policy_ids: frozenset[str]
    allowed_tools: frozenset[str] | None
    handoff_rule: EffectiveHandoffRule | None
    allowed_route_ids: tuple[str, ...]
    preferred_tier: EffectivePreferredTier | None
    rate_limit_per_10_min: int | None
    rate_limit_per_day: int | None
    can_use_cache: bool
    role_instructions: str

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "roleId": self.role_id,
            "roleVersion": self.role_version,
            "roleSource": self.role_source,
            "effectivePolicyIds": sorted(self.policy_ids),
            "effectiveTools": sorted(self.allowed_tools)
            if self.allowed_tools is not None
            else None,
            "effectiveHandoffRule": self.handoff_rule,
            "effectiveRouteIds": list(self.allowed_route_ids),
            "preferredTier": self.preferred_tier,
            "rateLimitPer10Min": self.rate_limit_per_10_min,
            "rateLimitPerDay": self.rate_limit_per_day,
            "canUseCache": self.can_use_cache,
            "roleInstructions": self.role_instructions,
        }
