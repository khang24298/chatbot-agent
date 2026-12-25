"""Pipeline steps the agent loop runs before and after the model: plan the turn, check the draft."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field

from app.agent.handoff_guard import contains_phone_number
from app.agent.verifier import (
    VerificationResult,
    build_repair_instruction,
    summarize_issues,
    verify_answer,
)
from app.config import AppConfig, VerifierMode
from app.decision.policy import plan_turn
from app.decision.turn_plan import PolicyState, TurnPlan
from app.decision.types import DecisionHistoryMessage, DecisionOutcome, ModelTierChoice
from app.decision.understanding import to_sales_stage, understand_turn
from app.llm.types import LLMRequest, LLMResponse, LLMUsage, SupportLang

logger = logging.getLogger(__name__)

CompleteFn = Callable[[LLMRequest], Awaitable[LLMResponse]]


@dataclass(slots=True)
class PlannedTurn:
    plan: TurnPlan
    usage: LLMUsage | None = None
    llm_calls: int = 0


async def plan_customer_turn(
    *,
    query: str,
    history: Sequence[DecisionHistoryMessage],
    lang: SupportLang,
    state: PolicyState,
    memory: str | None,
    complete: CompleteFn | None,
    model: str,
    config: AppConfig,
    own_contacts: Sequence[str] = (),
) -> PlannedTurn:
    """Understand the message (small model, or rules), then let code pick one action."""
    result = await understand_turn(
        query,
        history,
        lang,
        complete=complete if config.turn_understanding_llm else None,
        model=model,
        timeout_ms=config.turn_understanding_timeout_ms,
        memory=memory,
    )
    return PlannedTurn(
        plan=plan_turn(
            result.understanding,
            state,
            left_phone=contains_phone_number(query, own_contacts),
        ),
        usage=result.usage,
        llm_calls=1 if result.llm_called else 0,
    )


def apply_plan_to_decision(outcome: DecisionOutcome, plan: TurnPlan) -> DecisionOutcome:
    """Make routing, temperature, cache, and lead stage agree with the plan for this turn."""
    updates: dict[str, object] = {
        "sales_stage": to_sales_stage(plan.understanding),
        "turn_action": plan.action,
        "turn_intent": plan.understanding.intent,
        "understanding_source": plan.understanding.source,
    }
    if plan.action != "answer" or plan.understanding.declines_offer:
        updates["cache_safe"] = False
    # The rules guessed the tier from the same text; a model reading replaces that guess.
    if outcome.provider == "heuristic" and plan.understanding.source == "llm":
        needs_human = plan.card_policy == "required"
        tier: ModelTierChoice = "standard_consult"
        if needs_human or plan.action == "resolve_objection":
            tier = "high_stakes_closer"
        elif outcome.tier == "faq_simple":
            tier = "faq_simple"
        if tier != outcome.tier:
            updates["tier"] = tier
            updates["tier_probs"] = {
                name: 1.0 if name == tier else 0.0
                for name in ("faq_simple", "standard_consult", "high_stakes_closer")
            }
            updates["tier_confidence"] = 1.0
        updates["needs_human"] = needs_human
        updates["needs_human_prob"] = 0.8 if needs_human else 0.05
    return outcome.model_copy(update=updates)


@dataclass(slots=True)
class DraftContext:
    """Everything the verifier may treat as true for this turn."""

    lang: SupportLang
    evidence: list[str]
    user_texts: list[str]
    allowed_contacts: list[str]
    handoff_card_created: bool = False


@dataclass(slots=True)
class CheckedAnswer:
    answer: str
    # False: do not cache, some claim could not be verified.
    clean: bool = True
    # True: enforce mode gave up on the draft; the caller must send its fallback instead.
    rejected: bool = False
    responses: list[LLMResponse] = field(default_factory=list)


def _verify(answer: str, ctx: DraftContext) -> VerificationResult:
    return verify_answer(
        answer,
        lang=ctx.lang,
        evidence=ctx.evidence,
        user_texts=ctx.user_texts,
        handoff_card_created=ctx.handoff_card_created,
        allowed_contacts=ctx.allowed_contacts,
    )


async def check_answer(
    answer: str,
    ctx: DraftContext,
    *,
    mode: VerifierMode,
    repair: Callable[[str], Awaitable[LLMResponse | None]],
) -> CheckedAnswer:
    """Check the draft by code. `log` only reports; `enforce` repairs once, then rejects."""
    if mode == "off" or not answer.strip():
        return CheckedAnswer(answer=answer)
    try:
        result = _verify(answer, ctx)
    except Exception as exc:  # noqa: BLE001
        logger.warning("verifier: check failed, sending the draft unchecked: %s", exc)
        return CheckedAnswer(answer=answer, clean=False)
    if result.ok:
        return CheckedAnswer(answer=answer)

    logger.warning("verifier[%s]: %s", mode, summarize_issues(result.issues))
    if mode == "log":
        return CheckedAnswer(answer=answer, clean=False)

    response = await repair(build_repair_instruction(result.issues, ctx.lang))
    responses = [response] if response is not None else []
    fixed = response.content.strip() if response is not None else ""
    if fixed and _verify(fixed, ctx).ok:
        return CheckedAnswer(answer=fixed, responses=responses)
    logger.warning("verifier[enforce]: repair did not resolve the issues, using the fallback")
    return CheckedAnswer(answer=answer, clean=False, rejected=True, responses=responses)
