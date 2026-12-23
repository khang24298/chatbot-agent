"""Zero-cost, <1 ms rule-based DecisionAdapter for cost-saver and fail-open fallback.

Stage, tier, and needs_human are all derived from `understand_heuristic`, so routing and the
turn policy never disagree about what the customer meant.
"""

from __future__ import annotations

import re
import time

from app.decision.turn_plan import TurnUnderstanding
from app.decision.types import (
    DecisionInput,
    DecisionOutcome,
    DecisionProviderKind,
    ModelTierChoice,
    SalesStageChoice,
)
from app.decision.understanding import detect_needs, to_sales_stage, understand_heuristic
from app.rag.vietnamese import expand_vietnamese_slang, fold_vietnamese

_FAQ_RE = re.compile(
    r"\b(cai dat|link tai|huong dan|glibc|401|403|tunnel|smartscreen|"
    r"gatekeeper|windows|macos|linux|wsl|install|download)\b",
)
# Advice depends on who is asking, so the answer must not be reused for someone else.
_PERSONAL_RE = re.compile(
    r"\b(tu van|nen dung|phu hop|goi nao|ban nao|cho team|cong ty|dung thu|"
    r"recommend|which plan|best for|for my team|advice)\b"
    r"|\b(minh|anh|chi|em|toi) (la|ten|dang|lam|co|dung|xai|bi)\b"
    r"|\b(cua|ben) (minh|anh|chi|em|toi)\b|\b(may|laptop) (minh|anh|chi|em|toi)\b"
    r"|\bmy (team|company|laptop|computer|machine)\b|@|\d{8,}",
)
_CACHEABLE_INTENTS = frozenset({"greeting", "goodbye", "ask_info", "ask_price", "other"})

_TIER_PROBS: dict[ModelTierChoice, dict[ModelTierChoice, float]] = {
    "faq_simple": {"faq_simple": 0.8, "standard_consult": 0.17, "high_stakes_closer": 0.03},
    "standard_consult": {"faq_simple": 0.2, "standard_consult": 0.68, "high_stakes_closer": 0.12},
    "high_stakes_closer": {"faq_simple": 0.05, "standard_consult": 0.25, "high_stakes_closer": 0.7},
}
_STAGES: tuple[SalesStageChoice, ...] = (
    "browsing",
    "discovery",
    "objection",
    "ready_to_buy",
    "support_escalation",
)
_STAGE_PROB = 0.72


def _needs_human(u: TurnUnderstanding) -> bool:
    if u.wants_contact or u.intent in ("ask_human", "complaint", "buy", "book_setup"):
        return True
    return u.intent == "business_request" and u.readiness in ("medium", "high")


def _needs_human_prob(u: TurnUnderstanding) -> float:
    if u.wants_contact or u.intent in ("ask_human", "complaint"):
        return 0.82
    if _needs_human(u):
        return 0.6
    return 0.2 if u.intent == "objection" else 0.05


def _choose_tier(u: TurnUnderstanding, folded: str) -> ModelTierChoice:
    if _needs_human(u) or u.intent == "objection":
        return "high_stakes_closer"
    if u.intent in ("ask_info", "support_issue", "other") and _FAQ_RE.search(folded):
        return "faq_simple"
    return "standard_consult"


def _cache_safe_prob(u: TurnUnderstanding, folded: str, needs: frozenset[str]) -> float:
    if _needs_human(u) or u.declines_offer or u.intent not in _CACHEABLE_INTENTS:
        # A named error with nothing personal in it is a plain FAQ.
        is_error_faq = u.intent == "support_issue" and _FAQ_RE.search(folded) is not None
        if not is_error_faq or u.missing_info:
            return 0.1
    if u.readiness in ("medium", "high") or len(needs) > 1 or _PERSONAL_RE.search(folded):
        return 0.3
    return 0.88 if _FAQ_RE.search(folded) else 0.7


class HeuristicDecisionAdapter:
    """Zero-cost, <1 ms rule-based DecisionAdapter for `cost-saver` mode and final fallback."""

    @property
    def kind(self) -> DecisionProviderKind:
        return "heuristic"

    async def decide(self, input_data: DecisionInput) -> DecisionOutcome:
        started = time.monotonic()
        understanding = understand_heuristic(
            input_data.query, input_data.recent_history, input_data.lang
        )
        folded = fold_vietnamese(expand_vietnamese_slang(input_data.query))
        tier = _choose_tier(understanding, folded)
        stage = to_sales_stage(understanding)
        other_stage_prob = round((1 - _STAGE_PROB) / (len(_STAGES) - 1), 4)
        cache_safe_prob = _cache_safe_prob(understanding, folded, detect_needs(input_data.query))

        return DecisionOutcome(
            provider="heuristic",
            model="heuristic-v1",
            tier=tier,
            tier_probs=dict(_TIER_PROBS[tier]),
            tier_confidence=_TIER_PROBS[tier][tier],
            sales_stage=stage,
            sales_stage_probs={
                name: _STAGE_PROB if name == stage else other_stage_prob for name in _STAGES
            },
            cache_safe=cache_safe_prob >= 0.5,
            cache_safe_prob=cache_safe_prob,
            needs_human=_needs_human(understanding),
            needs_human_prob=_needs_human_prob(understanding),
            latency_ms=max(0, int((time.monotonic() - started) * 1000)),
            fallback_to_default=False,
        )
