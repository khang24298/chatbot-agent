"""Turn policy: turn an understanding into exactly one next action. Pure, no I/O.

Rules are tried in priority order; the first that applies builds the plan. "Turn n" below means
`PolicyState.turn` after the turn was handled, so the previous turn is `state.turn`.
"""

from __future__ import annotations

from typing import Any

from app.decision.turn_plan import (
    CardPolicy,
    HandoffIntentName,
    PolicyState,
    TurnPlan,
    TurnUnderstanding,
)

OFFER_COOLDOWN_TURNS = 3
SUPPORT_TURNS_BEFORE_OFFER = 3
CONFIDENT = 0.7
_MAX_HANDOFF_INTENTS = 8


def _is_warm(u: TurnUnderstanding) -> bool:
    return u.readiness in ("medium", "high")


def _asks_for_contact(u: TurnUnderstanding) -> bool:
    return u.wants_contact or u.intent == "ask_human"


def _still_declined(u: TurnUnderstanding, state: PolicyState) -> bool:
    """A refusal holds until the customer reopens the topic; another question is not enough."""
    reopens = _is_warm(u) or _asks_for_contact(u) or u.intent in ("buy", "book_setup")
    return state.declined and not reopens


def _asks_something(u: TurnUnderstanding) -> bool:
    return u.intent in (
        "ask_info",
        "ask_price",
        "compare",
        "objection",
        "business_request",
        "support_issue",
    )


def _card_sent_last_turn(state: PolicyState, intent: HandoffIntentName) -> bool:
    return (
        state.turn > 0
        and state.last_card_turn == state.turn
        and state.handoff_intents[-1:] == [intent]
    )


def _asked_last_turn(state: PolicyState) -> bool:
    return state.turn > 0 and state.last_question_turn == state.turn


def _offered_recently(state: PolicyState) -> bool:
    if state.last_offer_turn is None:
        return False
    return state.turn + 1 - state.last_offer_turn <= OFFER_COOLDOWN_TURNS


def _contact_intent(u: TurnUnderstanding, state: PolicyState) -> HandoffIntentName:
    if u.intent == "buy":
        return "buy_pro"
    if u.intent == "book_setup":
        return "setup_service"
    in_support = u.intent == "support_issue" or state.support_turns > 0
    if u.intent == "complaint" or in_support:
        return "troubleshooting_escalation"
    return "general_contact"


class _Planner:
    """Shared context for the rules of one turn."""

    def __init__(self, u: TurnUnderstanding, state: PolicyState) -> None:
        self.u = u
        self.state = state
        self.turn = state.turn + 1
        # Buying while turning down something else ("không cần cài hộ, chốt Pro") is still buying.
        self.declines_now = u.declines_offer and u.intent not in ("buy", "book_setup")
        self.declined = self.declines_now or _still_declined(u, state)
        self.support_turns = state.support_turns + 1 if u.intent == "support_issue" else 0

    def _next_state(self, **changes: Any) -> PolicyState:
        return self.state.model_copy(
            update={
                "turn": self.turn,
                "declined": self.declined,
                "support_turns": self.support_turns,
                **changes,
            }
        )

    def handoff(self, intent: HandoffIntentName) -> TurnPlan:
        past = [name for name in self.state.handoff_intents if name != intent]
        return TurnPlan(
            action="handoff",
            card_policy="required",
            handoff_intent=intent,
            no_push=self.declined,
            understanding=self.u,
            next_state=self._next_state(
                last_offer_turn=self.turn,
                last_card_turn=self.turn,
                handoff_intents=[*past, intent][-_MAX_HANDOFF_INTENTS:],
            ),
        )

    def stop(self, *, declined: bool) -> TurnPlan:
        return TurnPlan(
            action="stop",
            card_policy="blocked",
            no_push=True,
            understanding=self.u,
            next_state=self._next_state(declined=declined),
        )

    def answer(self, card: CardPolicy) -> TurnPlan:
        return TurnPlan(
            action="answer",
            card_policy="blocked" if self.declines_now else card,
            # "Để anh thử bản Free trước" (other/low): let them go without a pitch.
            no_push=self.declined or (self.u.intent == "other" and self.u.readiness == "low"),
            understanding=self.u,
            next_state=self._next_state(),
        )

    def resolve_objection(self) -> TurnPlan:
        return TurnPlan(
            action="resolve_objection",
            card_policy="blocked",
            no_push=self.declined,
            understanding=self.u,
            next_state=self._next_state(),
        )

    def offer_next_step(
        self, card: CardPolicy, intent: HandoffIntentName | None = None
    ) -> TurnPlan:
        return TurnPlan(
            action="offer_next_step",
            card_policy=card,
            handoff_intent=intent,
            understanding=self.u,
            next_state=self._next_state(last_offer_turn=self.turn),
        )

    def ask_one(self, card: CardPolicy) -> TurnPlan:
        return TurnPlan(
            action="ask_one",
            card_policy=card,
            ask_about=self.u.missing_info[0],
            understanding=self.u,
            next_state=self._next_state(last_question_turn=self.turn),
        )

    @property
    def can_ask(self) -> bool:
        return bool(self.u.missing_info) and not _asked_last_turn(self.state)


def _plan_purchase(p: _Planner) -> TurnPlan:
    intent = _contact_intent(p.u, p.state)
    # A lukewarm follow-up right after the card is an acknowledgement, not a second order.
    if _card_sent_last_turn(p.state, intent) and p.u.readiness != "high":
        return p.answer("blocked")
    return p.handoff(intent)


def _plan_business(p: _Planner) -> TurnPlan:
    if _is_warm(p.u) and not p.declines_now:
        if _card_sent_last_turn(p.state, "general_contact"):
            return p.answer("blocked")
        return p.handoff("general_contact")
    return p.answer("allowed") if p.declined else p.offer_next_step("allowed")


def _plan_support(p: _Planner) -> TurnPlan:
    if p.declines_now:
        return p.answer("blocked")
    # Offer a person, do not force one: a third turn may just be the customer following steps.
    if p.support_turns % SUPPORT_TURNS_BEFORE_OFFER == 0 and not p.declined:
        return p.offer_next_step("allowed", "troubleshooting_escalation")
    return p.ask_one("blocked") if p.can_ask else p.answer("allowed")


def _plan_conversation(p: _Planner) -> TurnPlan:
    if p.declined:
        return p.answer("blocked")
    card: CardPolicy = "blocked" if p.u.confidence >= CONFIDENT else "allowed"
    if p.can_ask:
        return p.ask_one(card)
    if _is_warm(p.u) and not _offered_recently(p.state):
        return p.offer_next_step(card)
    return p.answer(card)


def plan_turn(
    u: TurnUnderstanding,
    state: PolicyState,
    *,
    left_phone: bool = False,
) -> TurnPlan:
    """Choose the single next action for this turn and the state to store after it."""
    p = _Planner(u, state)
    if left_phone or _asks_for_contact(u) or u.intent == "complaint":
        return p.handoff(_contact_intent(u, state))
    if u.intent in ("refuse", "defer") or (p.declines_now and not _asks_something(u)):
        return p.stop(declined=True)
    if u.intent == "goodbye":
        return p.stop(declined=p.declined)
    if u.intent in ("buy", "book_setup"):
        return _plan_purchase(p)
    if u.intent == "business_request":
        return _plan_business(p)
    if u.intent == "objection":
        return p.resolve_objection()
    if u.intent == "support_issue":
        return _plan_support(p)
    return _plan_conversation(p)
