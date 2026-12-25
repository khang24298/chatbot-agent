"""TypeSafe Jev Decision Adapter (direct TypeSafe API or OpenRouter /api/v1/decisions).

Parity with local-mcp-support-agent/src/decision/jev-adapter.ts.
"""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

import httpx

from app.decision.advice import DEPTH_CRITERIA, TONE_CRITERIA, advice_questions
from app.decision.types import (
    DEFAULT_DECISION_TIMEOUT_MS,
    PINNED_JEV_MODEL,
    PINNED_OPENROUTER_JEV_MODEL,
    DecisionInput,
    DecisionOutcome,
    DecisionProviderKind,
    JevEndpointKind,
    ModelTierChoice,
    SalesStageChoice,
)

TYPESAFE_DECISIONS_URL = "https://api.typesafe.ai/v1/decisions"
OPENROUTER_DECISIONS_URL = "https://openrouter.ai/api/v1/decisions"

TIER_CHOICES: tuple[ModelTierChoice, ...] = (
    "faq_simple",
    "standard_consult",
    "high_stakes_closer",
)

STAGE_CHOICES: tuple[SalesStageChoice, ...] = (
    "browsing",
    "discovery",
    "objection",
    "ready_to_buy",
    "support_escalation",
)


def build_decision_payload(input_data: DecisionInput, model: str) -> dict[str, Any]:
    history_lines = "\n".join(
        f"{'Customer' if m.role == 'user' else 'Agent'}: {m.content[:240]}"
        for m in input_data.recent_history[-4:]
    )

    state_parts: list[str] = []
    if input_data.brand_name:
        state_parts.append(f"Our own product: {input_data.brand_name[:80]}")
    state_parts.append(f"Language: {input_data.lang}")
    if input_data.lead_state_summary:
        state_parts.append(f"Lead Memory: {input_data.lead_state_summary[:300]}")
    if history_lines:
        state_parts.append(f"Recent History:\n{history_lines}")
    state_parts.append(f"Current User Message: {input_data.query[:600]}")

    return {
        "model": model,
        "state": "\n\n".join(state_parts),
        "questions": [
            {
                "id": "tier",
                "prompt": "Which model tier should handle this customer support/sales turn?",
                "choices": list(TIER_CHOICES),
            },
            {
                "id": "sales_stage",
                "prompt": "What is the customer's current sales or support stage?",
                "choices": list(STAGE_CHOICES),
            },
            {
                "id": "cache_safe",
                "prompt": "Is a generic cached answer safe for this turn (static FAQ only)?",
                "choices": ["yes", "no"],
            },
            {
                "id": "needs_human",
                "prompt": "Does this customer need human sales or support escalation?",
                "choices": ["yes", "no"],
            },
            *advice_questions(),
        ],
    }


def _is_finite_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)


def _normalize_prob_map[ChoiceT: str](
    choices: Sequence[ChoiceT],
    raw: Mapping[str, Any] | None,
    fallback_choice: ChoiceT,
) -> dict[ChoiceT, float]:
    out: dict[ChoiceT, float] = {}
    total = 0.0
    for choice in choices:
        raw_val = raw.get(choice) if isinstance(raw, Mapping) else None
        val = max(0.0, float(raw_val)) if _is_finite_number(raw_val) else 0.0
        out[choice] = val
        total += val

    if total <= 0.0:
        for choice in choices:
            out[choice] = 1.0 if choice == fallback_choice else 0.0
        return out

    for choice in choices:
        out[choice] = round(out[choice] / total, 4)
    return out


def _pick_top_choice[ChoiceT: str](
    choices: Sequence[ChoiceT], probs: Mapping[ChoiceT, float]
) -> ChoiceT:
    best = choices[0]
    best_val = -1.0
    for choice in choices:
        val = probs[choice]
        if val > best_val:
            best_val = val
            best = choice
    return best


def _confident_choice[ChoiceT: str](
    answer: Mapping[str, Any], choices: Iterable[ChoiceT]
) -> ChoiceT | None:
    """The chosen option, or None when it is missing, unknown or less likely than not."""
    choice = next((c for c in choices if c == answer.get("choice")), None)
    if choice is None:
        return None
    probabilities = answer.get("probabilities")
    prob = probabilities.get(choice) if isinstance(probabilities, Mapping) else None
    if prob is None:
        prob = answer.get("confidence")
    return choice if _is_finite_number(prob) and prob >= 0.5 else None


def _yes_probability(answer: Mapping[str, Any]) -> float | None:
    value = answer.get("noul")
    if value is None and isinstance(answer.get("probabilities"), Mapping):
        value = answer["probabilities"].get("yes")
    return round(max(0.0, min(1.0, float(value))), 4) if _is_finite_number(value) else None


def parse_structured_decision_response(
    raw_data: Any,
    provider: DecisionProviderKind,
    model: str,
    latency_ms: int,
) -> DecisionOutcome:
    if not isinstance(raw_data, Mapping):
        raise ValueError(f"{provider}: decision response is not a JSON object")

    source = raw_data.get("decisions") or raw_data.get("answers") or raw_data.get("results")
    by_id: dict[str, Mapping[str, Any]] = {}

    if isinstance(source, list):
        for item in source:
            if isinstance(item, Mapping) and isinstance(item.get("id"), str):
                by_id[item["id"]] = item
    elif isinstance(source, Mapping):
        for key, val in source.items():
            if isinstance(val, Mapping):
                by_id[str(key)] = val

    if not by_id:
        raise ValueError(f"{provider}: decision response missing structured answers")

    tier_ans = by_id.get("tier") or {}
    tier_choice_raw = tier_ans.get("choice")
    tier_fallback: ModelTierChoice = (
        tier_choice_raw if tier_choice_raw in TIER_CHOICES else "standard_consult"
    )
    tier_probs = _normalize_prob_map(TIER_CHOICES, tier_ans.get("probabilities"), tier_fallback)
    tier: ModelTierChoice = (
        tier_choice_raw
        if tier_choice_raw in TIER_CHOICES
        else _pick_top_choice(TIER_CHOICES, tier_probs)
    )
    raw_conf = tier_ans.get("confidence")
    tier_confidence = float(raw_conf) if _is_finite_number(raw_conf) else tier_probs[tier]

    stage_ans = by_id.get("sales_stage") or {}
    stage_choice_raw = stage_ans.get("choice")
    stage_fallback: SalesStageChoice = (
        stage_choice_raw if stage_choice_raw in STAGE_CHOICES else "browsing"
    )
    sales_stage_probs = _normalize_prob_map(
        STAGE_CHOICES, stage_ans.get("probabilities"), stage_fallback
    )
    sales_stage: SalesStageChoice = (
        stage_choice_raw
        if stage_choice_raw in STAGE_CHOICES
        else _pick_top_choice(STAGE_CHOICES, sales_stage_probs)
    )

    cache_ans = by_id.get("cache_safe") or {}
    if _is_finite_number(cache_ans.get("noul")):
        cache_safe_prob = round(max(0.0, min(1.0, float(cache_ans["noul"]))), 4)
        cache_safe = cache_safe_prob >= 0.5
    else:
        cache_choice_raw = cache_ans.get("choice")
        cache_probs = _normalize_prob_map(
            ("yes", "no"),
            cache_ans.get("probabilities"),
            "no" if cache_choice_raw == "no" else "yes",
        )
        cache_safe_prob = cache_probs["yes"]
        cache_safe = (
            cache_choice_raw == "yes"
            if isinstance(cache_choice_raw, str) and cache_choice_raw
            else cache_safe_prob >= 0.5
        )

    human_ans = by_id.get("needs_human") or {}
    if _is_finite_number(human_ans.get("noul")):
        needs_human_prob = round(max(0.0, min(1.0, float(human_ans["noul"]))), 4)
        needs_human = needs_human_prob >= 0.5
    else:
        human_choice_raw = human_ans.get("choice")
        human_probs = _normalize_prob_map(
            ("yes", "no"),
            human_ans.get("probabilities"),
            "yes" if human_choice_raw == "yes" else "no",
        )
        needs_human_prob = human_probs["yes"]
        needs_human = (
            human_choice_raw == "yes"
            if isinstance(human_choice_raw, str) and human_choice_raw
            else needs_human_prob >= 0.5
        )

    return DecisionOutcome(
        provider=provider,
        model=model,
        tier=tier,
        tier_probs=tier_probs,
        tier_confidence=tier_confidence,
        sales_stage=sales_stage,
        sales_stage_probs=sales_stage_probs,
        cache_safe=cache_safe,
        cache_safe_prob=cache_safe_prob,
        needs_human=needs_human,
        needs_human_prob=needs_human_prob,
        tone=_confident_choice(by_id.get("tone") or {}, TONE_CRITERIA),
        depth=_confident_choice(by_id.get("depth") or {}, DEPTH_CRITERIA),
        web_search_prob=_yes_probability(by_id.get("web_search") or {}),
        latency_ms=latency_ms,
        fallback_to_default=False,
    )


class JevDecisionAdapter:
    """TypeSafe Jev Decision Adapter (pinned `jev-1.16.0` LTSafe, strict timeout).

    Supports direct TypeSafe API (`https://api.typesafe.ai/v1/decisions`) or
    OpenRouter (`https://openrouter.ai/api/v1/decisions`).
    """

    def __init__(
        self,
        *,
        api_key: str,
        endpoint: JevEndpointKind = "typesafe",
        model: str | None = None,
        timeout_ms: int = DEFAULT_DECISION_TIMEOUT_MS,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = api_key.strip()
        self._endpoint: JevEndpointKind = endpoint
        requested_model = (model or "").strip()
        if not requested_model or "latest" in requested_model.lower():
            self._model = (
                PINNED_OPENROUTER_JEV_MODEL if endpoint == "openrouter" else PINNED_JEV_MODEL
            )
        else:
            self._model = requested_model
        self._timeout_ms = max(150, min(3000, int(timeout_ms)))
        self._http_client = http_client

    @property
    def kind(self) -> DecisionProviderKind:
        return "typesafe-jev"

    @property
    def model(self) -> str:
        return self._model

    async def decide(self, input_data: DecisionInput) -> DecisionOutcome:
        if not self._api_key:
            raise ValueError("typesafe-jev: API key is not configured")

        url = OPENROUTER_DECISIONS_URL if self._endpoint == "openrouter" else TYPESAFE_DECISIONS_URL
        payload = build_decision_payload(input_data, self._model)
        timeout_s = self._timeout_ms / 1000.0
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self._api_key}",
        }
        started = time.monotonic()

        async def _post() -> httpx.Response:
            if self._http_client is not None:
                return await self._http_client.post(
                    url,
                    json=payload,
                    headers=headers,
                    timeout=timeout_s,
                )
            async with httpx.AsyncClient(timeout=timeout_s) as client:
                return await client.post(url, json=payload, headers=headers)

        try:
            response = await asyncio.wait_for(_post(), timeout=timeout_s)
        except TimeoutError as exc:
            raise TimeoutError(
                f"typesafe-jev: decision request timed out after {self._timeout_ms}ms"
            ) from exc

        if response.status_code >= 400:
            err_body = (response.text or "")[:200]
            raise RuntimeError(f"typesafe-jev: HTTP {response.status_code} {err_body}")

        data = response.json()
        latency_ms = max(0, int((time.monotonic() - started) * 1000))
        return parse_structured_decision_response(data, "typesafe-jev", self._model, latency_ms)
