"""Turn policy: one action per turn, and memory of refusals, offers, and questions."""

from __future__ import annotations

from typing import Any

import pytest

from app.decision.policy import plan_turn
from app.decision.turn_plan import PolicyState, TurnPlan, TurnUnderstanding
from app.decision.understanding import understand_heuristic


def _u(intent: str, readiness: str = "none", **kw: Any) -> TurnUnderstanding:
    return TurnUnderstanding.model_validate(
        {"intent": intent, "readiness": readiness, "confidence": 0.9, **kw}
    )


def _run(*turns: str | TurnUnderstanding) -> list[TurnPlan]:
    """Play turns in order, carrying the state."""
    state = PolicyState()
    plans: list[TurnPlan] = []
    for turn in turns:
        u = understand_heuristic(turn, [], "vi") if isinstance(turn, str) else turn
        plans.append(plan_turn(u, state))
        state = plans[-1].next_state
    return plans


@pytest.mark.parametrize(
    ("u", "action", "card", "handoff"),
    [
        (_u("ask_human"), "handoff", "required", "general_contact"),
        (_u("complaint"), "handoff", "required", "troubleshooting_escalation"),
        (_u("ask_info", wants_contact=True), "handoff", "required", "general_contact"),
        (_u("buy", "high", wants_contact=True), "handoff", "required", "buy_pro"),
        (_u("refuse", declines_offer=True), "stop", "blocked", None),
        (_u("defer"), "stop", "blocked", None),
        (_u("ask_price", declines_offer=True), "answer", "blocked", None),
        (_u("ask_info", confidence=0.4, declines_offer=True), "answer", "blocked", None),
        (_u("business_request", "high", declines_offer=True), "answer", "blocked", None),
        (_u("objection", declines_offer=True), "resolve_objection", "blocked", None),
        (_u("support_issue", declines_offer=True, missing_info=["os"]), "answer", "blocked", None),
        (_u("other", declines_offer=True), "stop", "blocked", None),
        (_u("buy", "high", declines_offer=True), "handoff", "required", "buy_pro"),
        (
            _u("ask_info", declines_offer=True, wants_contact=True),
            "handoff",
            "required",
            "general_contact",
        ),
        (_u("goodbye"), "stop", "blocked", None),
        (_u("buy", "high"), "handoff", "required", "buy_pro"),
        (_u("book_setup", "high"), "handoff", "required", "setup_service"),
        (_u("business_request", "high"), "handoff", "required", "general_contact"),
        (_u("business_request", "medium"), "handoff", "required", "general_contact"),
        (_u("business_request", "low"), "offer_next_step", "allowed", None),
        (_u("objection", "low"), "resolve_objection", "blocked", None),
        (_u("support_issue"), "answer", "allowed", None),
        (_u("support_issue", missing_info=["os"]), "ask_one", "blocked", None),
        (_u("ask_price", "low"), "answer", "blocked", None),
        (_u("ask_price", "medium"), "offer_next_step", "blocked", None),
        (_u("compare", missing_info=["use_case"]), "ask_one", "blocked", None),
        (_u("ask_info", confidence=0.5), "answer", "allowed", None),
        (_u("greeting"), "answer", "blocked", None),
    ],
)
def test_first_turn(u: TurnUnderstanding, action: str, card: str, handoff: str | None) -> None:
    plan = plan_turn(u, PolicyState())
    assert (plan.action, plan.card_policy, plan.handoff_intent) == (action, card, handoff)
    assert plan.next_state.turn == 1
    assert plan.understanding == u


def test_left_phone_always_hands_off() -> None:
    plan = plan_turn(_u("other"), PolicyState(declined=True), left_phone=True)
    assert (plan.action, plan.card_policy) == ("handoff", "required")
    assert plan.handoff_intent == "general_contact"
    assert plan_turn(_u("buy"), PolicyState(), left_phone=True).handoff_intent == "buy_pro"


def test_refuse_then_questions_never_push() -> None:
    plans = _run("không cần đâu em", "giá bao nhiêu vậy", "có xuất hóa đơn không", "đắt quá")
    assert plans[0].action == "stop"
    assert [p.action for p in plans[1:]] == ["answer", "answer", "resolve_objection"]
    assert all(p.no_push and p.next_state.declined for p in plans)


def test_declined_blocks_clarifying_question() -> None:
    plan = plan_turn(_u("compare", "low", missing_info=["use_case"]), PolicyState(declined=True))
    assert (plan.action, plan.no_push) == ("answer", True)


@pytest.mark.parametrize(
    ("text", "intent"),
    [
        ("ok chốt luôn em", "buy_pro"),
        ("cài hộ anh nhé", "setup_service"),
        ("cho anh gặp nhân viên", "general_contact"),
    ],
)
def test_defer_then_explicit_request_hands_off(text: str, intent: str) -> None:
    plans = _run("để anh suy nghĩ thêm", text)
    assert plans[0].next_state.declined is True
    assert (plans[1].action, plans[1].handoff_intent) == ("handoff", intent)
    assert plans[1].next_state.declined is False
    assert plans[1].no_push is False


def test_readiness_reopens_after_refusal() -> None:
    plan = plan_turn(_u("ask_price", "medium"), PolicyState(turn=1, declined=True))
    assert plan.action == "offer_next_step"
    assert plan.next_state.declined is False


def test_goodbye_keeps_declined_as_is() -> None:
    assert _run("cảm ơn em")[0].next_state.declined is False
    assert _run("không cần đâu", "cảm ơn em")[1].next_state.declined is True


@pytest.mark.parametrize("intent", ["ask_price", "ask_info", "objection", "support_issue"])
def test_declining_with_a_question_is_answered_without_a_push(intent: str) -> None:
    plan = plan_turn(_u(intent, "medium", declines_offer=True), PolicyState())
    assert plan.action != "stop"
    assert plan.no_push is True
    assert plan.next_state.declined is True


def test_buying_while_declining_something_else_reopens() -> None:
    plan = plan_turn(_u("buy", "high", declines_offer=True), PolicyState(turn=1, declined=True))
    assert (plan.no_push, plan.next_state.declined) == (False, False)


def test_trying_free_first_is_left_alone_but_is_not_a_refusal() -> None:
    plan = _run("để anh tải bản Free thử trước")[0]
    assert (plan.action, plan.no_push) == ("answer", True)
    assert plan.next_state.declined is False


def test_third_support_turn_offers_a_person_without_forcing_a_card() -> None:
    issue = _u("support_issue", missing_info=["os"])
    plans = _run(issue, issue, issue, issue)
    assert [p.action for p in plans] == [
        "ask_one",
        "answer",
        "offer_next_step",
        "ask_one",
    ]
    assert plans[0].ask_about == "os"
    assert plans[2].handoff_intent == "troubleshooting_escalation"
    assert plans[2].card_policy == "allowed"
    assert all(p.card_policy != "required" for p in plans)


def test_support_counter_resets_on_other_topic() -> None:
    issue = _u("support_issue")
    plans = _run(issue, issue, _u("ask_price"), issue)
    assert plans[2].next_state.support_turns == 0
    assert plans[3].action == "answer"


def test_ask_human_after_support_goes_to_troubleshooting() -> None:
    plans = _run(_u("support_issue"), _u("ask_human"))
    assert plans[1].handoff_intent == "troubleshooting_escalation"


def test_never_asks_two_turns_in_a_row() -> None:
    compare = _u("compare", missing_info=["use_case"])
    assert [p.action for p in _run(compare, compare, compare)] == ["ask_one", "answer", "ask_one"]


def test_offer_cooldown_is_three_turns() -> None:
    warm = _u("ask_price", "medium")
    actions = [p.action for p in _run(warm, warm, warm, warm, warm)]
    assert actions == ["offer_next_step", "answer", "answer", "answer", "offer_next_step"]


def test_card_is_not_repeated_for_an_acknowledgement() -> None:
    plans = _run("chốt nhé", "ok")
    assert plans[1].action == "stop"
    # A model may still label that "ok" as a lukewarm buy.
    after_card = plans[0].next_state
    assert plan_turn(_u("buy", "medium"), after_card).card_policy == "blocked"
    assert plan_turn(_u("buy", "high"), after_card).card_policy == "required"
    assert plan_turn(_u("buy", wants_contact=True), after_card).card_policy == "required"
    # A different request is a new card.
    assert plan_turn(_u("book_setup"), after_card).handoff_intent == "setup_service"


def test_handoff_history_is_bounded_and_state_is_not_mutated() -> None:
    state = PolicyState()
    for _ in range(20):
        nxt = plan_turn(_u("buy", "high"), state).next_state
        assert nxt is not state
        state = plan_turn(_u("complaint"), nxt).next_state
    assert state.handoff_intents == ["buy_pro", "troubleshooting_escalation"]
    assert PolicyState.from_raw(state.model_dump()) == state
