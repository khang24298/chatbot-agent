"""Shared contract between turn understanding, turn policy, prompt, and agent loop.

Split of duties: a model (or the heuristic fallback) only *understands* the customer and fills
`TurnUnderstanding`. Code decides the single next action and returns a `TurnPlan`.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

TurnIntent = Literal[
    "greeting",
    "ask_info",  # product/feature/how-to question
    "ask_price",  # asks a price or total; NOT a buying signal by itself
    "compare",
    "objection",  # too expensive, risk worries, trust worries
    "business_request",  # VAT invoice, contract, SLA, formal quote, special discount
    "buy",  # explicit commitment: "chốt", "lấy 1 cái", "đăng ký thế nào"
    "book_setup",  # explicitly wants the shop to install it for them
    "support_issue",
    "ask_human",
    "complaint",
    "defer",  # "để anh suy nghĩ", "hỏi sếp đã"
    "refuse",  # "không cần", "đừng gọi", "chưa muốn mua"
    "goodbye",  # thanks / bye / bare acknowledgement
    "other",
]

PurchaseReadiness = Literal["none", "low", "medium", "high"]

TurnAction = Literal[
    "answer",
    "ask_one",
    "resolve_objection",
    "offer_next_step",
    "handoff",
    "stop",
]

# required: loop guarantees a card. allowed: model may create one. blocked: tool is not exposed.
CardPolicy = Literal["required", "allowed", "blocked"]

HandoffIntentName = Literal[
    "buy_pro", "setup_service", "troubleshooting_escalation", "general_contact"
]


class TurnUnderstanding(BaseModel):
    model_config = ConfigDict(frozen=True)

    intent: TurnIntent = "other"
    readiness: PurchaseReadiness = "none"
    # Customer explicitly asks to be contacted / connected / sent a contact card.
    wants_contact: bool = False
    # Customer rejects an offer, being contacted, or buying.
    declines_offer: bool = False
    # Short slugs of facts still needed to answer well, most important first (e.g. "os").
    missing_info: list[str] = Field(default_factory=list, max_length=3)
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    source: Literal["llm", "heuristic"] = "heuristic"


class PolicyState(BaseModel):
    """Per-conversation memory of what the bot already pushed. Persisted in LeadState."""

    model_config = ConfigDict(frozen=True)

    turn: int = 0
    # Any offer, a card included.
    last_offer_turn: int | None = None
    last_card_turn: int | None = None
    last_question_turn: int | None = None
    # Set when the customer refuses or defers; cleared only when they reopen the topic.
    declined: bool = False
    support_turns: int = 0
    handoff_intents: list[str] = Field(default_factory=list)

    @classmethod
    def from_raw(cls, raw: Any) -> PolicyState:
        if not isinstance(raw, Mapping):
            return cls()
        try:
            return cls.model_validate(dict(raw))
        except ValueError:
            return cls()


class TurnPlan(BaseModel):
    model_config = ConfigDict(frozen=True)

    action: TurnAction = "answer"
    card_policy: CardPolicy = "allowed"
    handoff_intent: HandoffIntentName | None = None
    # Slug from `missing_info` to ask about when action == "ask_one".
    ask_about: str | None = None
    # True: the reply must not end by pitching, offering contact, or asking a follow-up question.
    no_push: bool = False
    understanding: TurnUnderstanding = Field(default_factory=TurnUnderstanding)
    next_state: PolicyState = Field(default_factory=PolicyState)

    @property
    def forbids_question(self) -> bool:
        return self.action != "ask_one" and (self.no_push or self.action == "stop")
