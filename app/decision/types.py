"""Decision Router types, Pydantic config schemas, and tier/temperature policies.

Parity with local-mcp-support-agent/src/decision/types.ts (zero Cloudflare deps).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.llm.types import SupportLang

DecisionProviderKind = Literal["heuristic", "typesafe-jev"]
IncomingDecisionProviderKind = Literal["heuristic", "typesafe-jev", "workers-ai-clef"]
JevEndpointKind = Literal["typesafe", "openrouter"]

ModelTierChoice = Literal["faq_simple", "standard_consult", "high_stakes_closer"]
SalesStageChoice = Literal[
    "browsing",
    "discovery",
    "objection",
    "ready_to_buy",
    "support_escalation",
]

# See advice.py for what these mean.
ToneChoice = Literal["standard", "empathetic", "concise", "technical", "simple"]
DepthChoice = Literal["quick", "normal", "deep"]

PINNED_JEV_MODEL = "jev-1.16.0"
PINNED_OPENROUTER_JEV_MODEL = "typesafe/jev-1.16"
DEFAULT_DECISION_TIMEOUT_MS = 650
DEFAULT_CLOSER_THRESHOLD = 0.35
DEFAULT_NEEDS_HUMAN_THRESHOLD = 0.65

_API_KEY_ENV_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,47}$")


class DecisionHistoryMessage(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    role: Literal["user", "assistant"]
    content: str


class DecisionInput(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    query: str
    lang: SupportLang = "vi"
    recent_history: list[DecisionHistoryMessage] = Field(
        default_factory=list, alias="recentHistory"
    )
    lead_state_summary: str | None = Field(default=None, alias="leadStateSummary")
    # Tells the model which product is ours and which are other companies'.
    brand_name: str | None = Field(default=None, alias="brandName")
    has_images: bool = Field(default=False, alias="hasImages")
    budget_exceeded: bool = Field(default=False, alias="budgetExceeded")
    l0_hit: bool = Field(default=False, alias="l0Hit")
    mode: Literal["cost-saver", "sales-pro"] | None = None


class DecisionOutcome(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    provider: DecisionProviderKind
    model: str
    tier: ModelTierChoice
    tier_probs: dict[ModelTierChoice, float] = Field(alias="tierProbs")
    tier_confidence: float = Field(alias="tierConfidence")
    sales_stage: SalesStageChoice = Field(alias="salesStage")
    sales_stage_probs: dict[SalesStageChoice, float] = Field(alias="salesStageProbs")
    cache_safe: bool = Field(alias="cacheSafe")
    cache_safe_prob: float = Field(alias="cacheSafeProb")
    needs_human: bool = Field(alias="needsHuman")
    needs_human_prob: float = Field(alias="needsHumanProb")
    # The three below come only from a decision model, and only when it is sure enough.
    tone: ToneChoice | None = None
    depth: DepthChoice | None = None
    web_search_prob: float | None = Field(default=None, alias="webSearchProb")
    latency_ms: int = Field(alias="latencyMs")
    fallback_to_default: bool = Field(default=False, alias="fallbackToDefault")
    bypassed: bool | None = None
    bypass_reason: str | None = Field(default=None, alias="bypassReason")
    # What the turn policy decided, kept for the admin view and debugging.
    turn_action: str | None = Field(default=None, alias="turnAction")
    turn_intent: str | None = Field(default=None, alias="turnIntent")
    understanding_source: str | None = Field(default=None, alias="understandingSource")

    def to_api_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "provider": self.provider,
            "model": self.model,
            "tier": self.tier,
            "tierProbs": dict(self.tier_probs),
            "tierConfidence": self.tier_confidence,
            "salesStage": self.sales_stage,
            "salesStageProbs": dict(self.sales_stage_probs),
            "cacheSafe": self.cache_safe,
            "cacheSafeProb": self.cache_safe_prob,
            "needsHuman": self.needs_human,
            "needsHumanProb": self.needs_human_prob,
            "latencyMs": self.latency_ms,
            "fallbackToDefault": self.fallback_to_default,
        }
        if self.tone is not None:
            out["tone"] = self.tone
        if self.depth is not None:
            out["depth"] = self.depth
        if self.web_search_prob is not None:
            out["webSearchProb"] = self.web_search_prob
        if self.bypassed is not None:
            out["bypassed"] = self.bypassed
        if self.bypass_reason is not None:
            out["bypassReason"] = self.bypass_reason
        if self.turn_action is not None:
            out["turnAction"] = self.turn_action
            out["turnIntent"] = self.turn_intent
            out["understandingSource"] = self.understanding_source
        return out


@runtime_checkable
class DecisionAdapter(Protocol):
    @property
    def kind(self) -> DecisionProviderKind: ...

    async def decide(self, input_data: DecisionInput) -> DecisionOutcome: ...


class DecisionConfigInput(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    provider: IncomingDecisionProviderKind = "heuristic"
    endpoint: JevEndpointKind = "typesafe"
    model: str | None = None
    api_key_env: str | None = Field(default=None, alias="apiKeyEnv")
    timeout_ms: int = Field(default=DEFAULT_DECISION_TIMEOUT_MS, ge=150, le=3000, alias="timeoutMs")
    closer_threshold: float = Field(
        default=DEFAULT_CLOSER_THRESHOLD, ge=0.05, le=0.95, alias="closerThreshold"
    )
    needs_human_threshold: float = Field(
        default=DEFAULT_NEEDS_HUMAN_THRESHOLD, ge=0.1, le=0.95, alias="needsHumanThreshold"
    )

    @field_validator("model")
    @classmethod
    def _validate_model(cls, v: str | None) -> str | None:
        if v is None:
            return None
        trimmed = v.strip()
        if not trimmed:
            return None
        if len(trimmed) > 120:
            raise ValueError("Decision model must be at most 120 characters")
        return trimmed

    @field_validator("api_key_env")
    @classmethod
    def _validate_api_key_env(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        trimmed = v.strip()
        if not _API_KEY_ENV_RE.match(trimmed):
            raise ValueError(
                "apiKeyEnv must be 2-48 uppercase letters, digits, or underscores (starting with A-Z)"
            )
        return trimmed


class DecisionConfig(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    provider: DecisionProviderKind = "heuristic"
    endpoint: JevEndpointKind = "typesafe"
    model: str = "heuristic-v1"
    api_key_env: str = Field(default="TYPESAFE_API_KEY", alias="apiKeyEnv")
    timeout_ms: int = Field(default=DEFAULT_DECISION_TIMEOUT_MS, alias="timeoutMs")
    closer_threshold: float = Field(default=DEFAULT_CLOSER_THRESHOLD, alias="closerThreshold")
    needs_human_threshold: float = Field(
        default=DEFAULT_NEEDS_HUMAN_THRESHOLD, alias="needsHumanThreshold"
    )

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "endpoint": self.endpoint,
            "model": self.model,
            "apiKeyEnv": self.api_key_env,
            "timeoutMs": self.timeout_ms,
            "closerThreshold": self.closer_threshold,
            "needsHumanThreshold": self.needs_human_threshold,
        }


def normalize_decision_config(
    raw: Mapping[str, Any] | DecisionConfigInput | DecisionConfig | None = None,
) -> DecisionConfig:
    """Normalize and validate Decision Router config.

    Docker edition has zero Cloudflare Workers AI dependency: if a stored or incoming
    config specifies `workers-ai-clef`, fail-open cleanly to `heuristic`.
    """
    if isinstance(raw, DecisionConfig):
        parsed = DecisionConfigInput.model_validate(raw.to_api_dict())
    elif isinstance(raw, DecisionConfigInput):
        parsed = raw
    else:
        parsed = DecisionConfigInput.model_validate(dict(raw or {}))

    provider: DecisionProviderKind
    model = parsed.model

    if parsed.provider == "typesafe-jev":
        provider = "typesafe-jev"
        if not model or model == "heuristic-v1" or model.startswith("@cf/"):
            model = (
                PINNED_OPENROUTER_JEV_MODEL if parsed.endpoint == "openrouter" else PINNED_JEV_MODEL
            )
    else:
        # Both "heuristic" and unsupported CF "workers-ai-clef" fail-open cleanly to heuristic
        provider = "heuristic"
        model = "heuristic-v1"

    api_key_env = parsed.api_key_env or (
        "OPENROUTER_API_KEY" if parsed.endpoint == "openrouter" else "TYPESAFE_API_KEY"
    )

    return DecisionConfig(
        provider=provider,
        endpoint=parsed.endpoint,
        model=model,
        api_key_env=api_key_env,
        timeout_ms=parsed.timeout_ms,
        closer_threshold=parsed.closer_threshold,
        needs_human_threshold=parsed.needs_human_threshold,
    )


def resolve_effective_route_tier(
    outcome: DecisionOutcome,
    config: DecisionConfig | None = None,
    *,
    closer_threshold: float | None = None,
    needs_human_threshold: float | None = None,
) -> Literal["fast", "closer"]:
    """Conservative escalation policy:

    Routes to `closer` (Tier 2) whenever explicit tier is `high_stakes_closer`,
    OR `p(high_stakes_closer) >= closer_threshold` (default 0.35),
    OR `needs_human_prob >= needs_human_threshold` (default 0.65).
    """
    resolved_closer = (
        closer_threshold
        if closer_threshold is not None
        else (config.closer_threshold if config is not None else DEFAULT_CLOSER_THRESHOLD)
    )
    resolved_human = (
        needs_human_threshold
        if needs_human_threshold is not None
        else (config.needs_human_threshold if config is not None else DEFAULT_NEEDS_HUMAN_THRESHOLD)
    )

    if (
        outcome.tier == "high_stakes_closer"
        or outcome.tier_probs.get("high_stakes_closer", 0.0) >= resolved_closer
        or outcome.needs_human_prob >= resolved_human
    ):
        return "closer"
    return "fast"


def resolve_dynamic_temperature(
    sales_stage: SalesStageChoice,
    mode: Literal["cost-saver", "sales-pro"],
    is_tool_or_exact_step: bool = False,
) -> float:
    """Dynamic temperature: 0.45 for conversational stages in sales-pro, 0.2 otherwise."""
    if mode != "sales-pro" or is_tool_or_exact_step:
        return 0.2
    if sales_stage in ("browsing", "discovery", "objection"):
        return 0.45
    return 0.2


STAGE_GUIDANCE_VI: dict[SalesStageChoice, str] = {
    "browsing": (
        "Trả lời thẳng, ngắn gọn điều khách đang tìm hiểu, giữ giọng tự nhiên gần gũi; "
        "không cần kết bằng câu hỏi hay lời mời."
    ),
    "discovery": (
        "Giải đáp rõ trọng tâm câu hỏi trước; chỉ khi còn thiếu thông tin để tư vấn đúng mới hỏi "
        "tối đa 1 câu (OS, công cụ AI đang dùng hoặc quy mô team), không thẩm vấn."
    ),
    "objection": (
        "Đồng cảm trước, không phản bác trực diện; làm rõ giá trị/ROI phù hợp quy mô khách, "
        "gợi ý trải nghiệm bản Free trước, không hối thúc."
    ),
    "ready_to_buy": (
        "Khách đã sẵn sàng mua/triển khai: xác nhận rõ gói phù hợp, bước tiếp theo gọn gàng "
        "và gọi build_handoff_card để khách kết nối Zalo/Email chốt nhanh."
    ),
    "support_escalation": (
        "Giữ thái độ bình tĩnh, đồng cảm và hỗ trợ thẳng trọng tâm; nếu lỗi phức tạp hoặc "
        "khách muốn gặp người thật, gọi build_handoff_card kèm tóm tắt rõ ràng."
    ),
}

STAGE_GUIDANCE_EN: dict[SalesStageChoice, str] = {
    "browsing": (
        "Answer directly and concisely in a natural helpful tone; no closing question or offer "
        "is needed."
    ),
    "discovery": (
        "Address the question clearly first; only if a detail is missing to advise well, ask at "
        "most one question (OS, AI client, or team size) without interrogating."
    ),
    "objection": (
        "Empathize first without arguing; clarify practical ROI/value for their use case, "
        "suggest trying Free first, and do not pressure."
    ),
    "ready_to_buy": (
        "The user is ready to proceed: confirm the right tier clearly, state next steps "
        "concisely, and call build_handoff_card for quick human onboarding."
    ),
    "support_escalation": (
        "Stay calm and empathetic; address the issue directly and call build_handoff_card "
        "with a crisp summary if human intervention is needed."
    ),
}


def get_stage_guidance(stage: SalesStageChoice, lang: SupportLang) -> str:
    return STAGE_GUIDANCE_VI[stage] if lang == "vi" else STAGE_GUIDANCE_EN[stage]
