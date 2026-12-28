"""Shared Pydantic configuration contracts for custom agents.

Stored as JSON columns on `agents` (`model_config_json`, `retrieval_config_json`, `persona_json`)
and consumed by the agent store, retrieval pipeline, LLM router, and admin API.
"""

from __future__ import annotations

import json
import logging
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
)

from app.agent.contacts import ContactChannel
from app.persona.types import EmojiPolicy, WarmthLevel

logger = logging.getLogger(__name__)

AgentPreferredTier = Literal["auto", "fast", "closer"]
AgentDecisionRouterMode = Literal["inherit", "heuristic", "typesafe-jev"]
AgentSearchMode = Literal["hybrid", "vector", "fts"]


def _blank_is_inherited(value: Any) -> Any:
    return None if isinstance(value, str) and not value.strip() else value


_Blank = BeforeValidator(_blank_is_inherited)
_Pronoun = Annotated[str | None, _Blank, Field(max_length=32)]
_Phrase = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
_Guardrail = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


class AgentModelConfig(BaseModel):
    """Per-agent model routing and generation parameters."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    route_ids: list[str] = Field(default_factory=list, max_length=20, alias="routeIds")
    preferred_tier: AgentPreferredTier = Field(default="auto", alias="preferredTier")
    decision_router_mode: AgentDecisionRouterMode = Field(
        default="inherit", alias="decisionRouterMode"
    )
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, ge=64, le=32768, alias="maxTokens")

    @field_validator("route_ids")
    @classmethod
    def _clean_route_ids(cls, route_ids: list[str]) -> list[str]:
        cleaned = [rid.strip() for rid in route_ids if isinstance(rid, str) and rid.strip()]
        return list(dict.fromkeys(cleaned))

    def to_api_dict(self) -> dict[str, Any]:
        return self.model_dump(by_alias=True)


class AgentRetrievalConfig(BaseModel):
    """Per-agent RAG retrieval and semantic cache parameters."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    top_k: int = Field(default=4, ge=1, le=20, alias="topK")
    max_context_tokens: int = Field(default=1200, ge=200, le=8000, alias="maxContextTokens")
    search_mode: AgentSearchMode = Field(default="hybrid", alias="searchMode")
    semantic_cache_enabled: bool = Field(default=True, alias="semanticCacheEnabled")

    def to_api_dict(self) -> dict[str, Any]:
        return self.model_dump(by_alias=True)


class AgentPersonaOverride(BaseModel):
    """Structured persona overrides owned by a custom agent. None/empty inherits global default."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid", str_strip_whitespace=True)

    bot_pronoun: _Pronoun = Field(default=None, alias="botPronoun")
    user_pronoun: _Pronoun = Field(default=None, alias="userPronoun")
    warmth_level: Annotated[WarmthLevel | None, _Blank] = Field(default=None, alias="warmthLevel")
    use_emoji: Annotated[EmojiPolicy | None, _Blank] = Field(default=None, alias="useEmoji")
    max_paragraph_lines: Annotated[int | None, _Blank] = Field(
        default=None, ge=1, le=10, alias="maxParagraphLines"
    )
    closing_style: Annotated[str | None, _Blank] = Field(
        default=None, max_length=600, alias="closingStyle"
    )
    banned_phrases: list[_Phrase] = Field(
        default_factory=list, max_length=30, alias="bannedPhrases"
    )
    zalo_phone: Annotated[str | None, _Blank] = Field(
        default=None, max_length=40, alias="zaloPhone"
    )
    telegram_handle: Annotated[str | None, _Blank] = Field(
        default=None, max_length=64, alias="telegramHandle"
    )
    support_email: Annotated[str | None, _Blank] = Field(
        default=None, max_length=120, alias="supportEmail"
    )
    hotline: Annotated[str | None, _Blank] = Field(default=None, max_length=40)
    primary_contact: Annotated[ContactChannel | None, _Blank] = Field(
        default=None, alias="primaryContact"
    )
    strict_guardrails: list[_Guardrail] = Field(
        default_factory=list, max_length=30, alias="strictGuardrails"
    )
    notes: Annotated[str | None, _Blank] = Field(default=None, max_length=1000)

    def to_api_dict(self) -> dict[str, Any]:
        """Only the fields that are set."""
        return self.model_dump(by_alias=True, exclude_defaults=True)


def read_model_config(raw: str) -> AgentModelConfig:
    if not raw or not raw.strip():
        return AgentModelConfig()
    try:
        return AgentModelConfig.model_validate(json.loads(raw))
    except (ValueError, TypeError) as exc:
        logger.error("custom_agents: stored model_config_json is unreadable: %s", exc)
        return AgentModelConfig()


def read_retrieval_config(raw: str) -> AgentRetrievalConfig:
    if not raw or not raw.strip():
        return AgentRetrievalConfig()
    try:
        return AgentRetrievalConfig.model_validate(json.loads(raw))
    except (ValueError, TypeError) as exc:
        logger.error("custom_agents: stored retrieval_config_json is unreadable: %s", exc)
        return AgentRetrievalConfig()


def read_agent_persona(raw: str) -> AgentPersonaOverride:
    if not raw or not raw.strip():
        return AgentPersonaOverride()
    try:
        return AgentPersonaOverride.model_validate(json.loads(raw))
    except (ValueError, TypeError) as exc:
        logger.error("custom_agents: stored persona_json is unreadable: %s", exc)
        return AgentPersonaOverride()
