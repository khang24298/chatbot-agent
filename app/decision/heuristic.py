"""Zero-cost, <1 ms rule-based DecisionAdapter for cost-saver and fail-open fallback.

Parity with local-mcp-support-agent/src/decision/heuristic.ts.
"""

from __future__ import annotations

import re
import time
from collections.abc import Sequence

from app.decision.types import (
    DecisionInput,
    DecisionOutcome,
    DecisionProviderKind,
    ModelTierChoice,
    SalesStageChoice,
)
from app.rag.vietnamese import expand_vietnamese_slang, fold_vietnamese

ESCALATION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(khieu nai|hoan tien|lua dao|gap nguoi that|nhan vien|support truc tiep|"
        r"buc minh|qua te|ky thuat vien that|noi chuyen voi)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(refund|complaint|scam|speak to (a )?human|talk to (a )?person|"
        r"real person|escalate)\b",
        re.IGNORECASE,
    ),
)

OBJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(dat qua|mac qua|cao qua|hoi dat|hoi chat|hoi sep|so sanh|doi thu|"
        r"khac gi|sao phai mua|ton tien|lo bi ban|khoa acc|bao mat|giam gia|free hay pro)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(too expensive|pricey|overpriced|compare|competitor|why pay|"
        r"worth it|account ban)\b",
        re.IGNORECASE,
    ),
)

READY_TO_BUY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(mua goi|mua ban|mua kieu gi|dat mua|dang ky (goi|pro|mua|ban)|nang cap|"
        r"chuyen khoan|thanh toan|xuat vat|hoa don|hop dong|bao gia|gia bao nhieu|"
        r"doanh nghiep|so luong lon|team \d+|\d+ dev|cai ho|dich vu cai)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(buy pro|order pro|purchase|upgrade|invoice|vat|enterprise|"
        r"contract|bulk|quote|setup service)\b",
        re.IGNORECASE,
    ),
)

DISCOVERY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(tu van|nen dung|phu hop|goi nao|ban nao|cho team|cong ty|dung thu)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(recommend|which plan|best for|for my team|advice)\b",
        re.IGNORECASE,
    ),
)

FAQ_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(cai dat|link tai|huong dan|glibc|401|403|tunnel|smartscreen|"
        r"gatekeeper|windows|macos|linux|wsl|install|download)\b",
        re.IGNORECASE,
    ),
)


def _matches_any(text: str, patterns: Sequence[re.Pattern[str]]) -> bool:
    return any(pattern.search(text) is not None for pattern in patterns)


class HeuristicDecisionAdapter:
    """Zero-cost, <1 ms rule-based DecisionAdapter for `cost-saver` mode and final fallback."""

    @property
    def kind(self) -> DecisionProviderKind:
        return "heuristic"

    async def decide(self, input_data: DecisionInput) -> DecisionOutcome:
        started = time.monotonic()
        expanded = expand_vietnamese_slang(input_data.query)
        folded = fold_vietnamese(expanded)

        tier: ModelTierChoice = "standard_consult"
        sales_stage: SalesStageChoice = "browsing"
        tier_probs: dict[ModelTierChoice, float] = {
            "faq_simple": 0.25,
            "standard_consult": 0.65,
            "high_stakes_closer": 0.1,
        }
        sales_stage_probs: dict[SalesStageChoice, float] = {
            "browsing": 0.6,
            "discovery": 0.2,
            "objection": 0.08,
            "ready_to_buy": 0.07,
            "support_escalation": 0.05,
        }
        cache_safe = True
        cache_safe_prob = 0.7
        needs_human = False
        needs_human_prob = 0.05

        if _matches_any(folded, ESCALATION_PATTERNS):
            tier = "high_stakes_closer"
            sales_stage = "support_escalation"
            tier_probs = {
                "faq_simple": 0.05,
                "standard_consult": 0.15,
                "high_stakes_closer": 0.8,
            }
            sales_stage_probs = {
                "browsing": 0.03,
                "discovery": 0.04,
                "objection": 0.13,
                "ready_to_buy": 0.05,
                "support_escalation": 0.75,
            }
            cache_safe = False
            cache_safe_prob = 0.05
            needs_human = True
            needs_human_prob = 0.82
        elif _matches_any(folded, READY_TO_BUY_PATTERNS):
            tier = "high_stakes_closer"
            sales_stage = "ready_to_buy"
            tier_probs = {
                "faq_simple": 0.05,
                "standard_consult": 0.25,
                "high_stakes_closer": 0.7,
            }
            sales_stage_probs = {
                "browsing": 0.05,
                "discovery": 0.1,
                "objection": 0.05,
                "ready_to_buy": 0.75,
                "support_escalation": 0.05,
            }
            cache_safe = False
            cache_safe_prob = 0.15
            needs_human = True
            needs_human_prob = 0.6
        elif _matches_any(folded, OBJECTION_PATTERNS):
            tier = "high_stakes_closer"
            sales_stage = "objection"
            tier_probs = {
                "faq_simple": 0.05,
                "standard_consult": 0.3,
                "high_stakes_closer": 0.65,
            }
            sales_stage_probs = {
                "browsing": 0.05,
                "discovery": 0.15,
                "objection": 0.72,
                "ready_to_buy": 0.05,
                "support_escalation": 0.03,
            }
            cache_safe = False
            cache_safe_prob = 0.15
            needs_human = False
            needs_human_prob = 0.2
        elif _matches_any(folded, DISCOVERY_PATTERNS):
            tier = "standard_consult"
            sales_stage = "discovery"
            tier_probs = {
                "faq_simple": 0.15,
                "standard_consult": 0.7,
                "high_stakes_closer": 0.15,
            }
            sales_stage_probs = {
                "browsing": 0.15,
                "discovery": 0.7,
                "objection": 0.05,
                "ready_to_buy": 0.08,
                "support_escalation": 0.02,
            }
            cache_safe = False
            cache_safe_prob = 0.35
        elif _matches_any(folded, FAQ_PATTERNS):
            tier = "faq_simple"
            sales_stage = "browsing"
            tier_probs = {
                "faq_simple": 0.8,
                "standard_consult": 0.17,
                "high_stakes_closer": 0.03,
            }
            sales_stage_probs = {
                "browsing": 0.8,
                "discovery": 0.1,
                "objection": 0.03,
                "ready_to_buy": 0.04,
                "support_escalation": 0.03,
            }
            cache_safe = True
            cache_safe_prob = 0.88

        latency_ms = max(0, int((time.monotonic() - started) * 1000))
        return DecisionOutcome(
            provider="heuristic",
            model="heuristic-v1",
            tier=tier,
            tier_probs=tier_probs,
            tier_confidence=tier_probs[tier],
            sales_stage=sales_stage,
            sales_stage_probs=sales_stage_probs,
            cache_safe=cache_safe,
            cache_safe_prob=cache_safe_prob,
            needs_human=needs_human,
            needs_human_prob=needs_human_prob,
            latency_ms=latency_ms,
            fallback_to_default=False,
        )
