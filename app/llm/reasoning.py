"""How much each model should think before it answers (parity with src/llm/reasoning.ts).

A support chat wants quick replies, so "auto" picks a low effort the model is documented to
accept, and sends nothing at all to a model or server we do not know. Sources:
  https://developers.openai.com/api/docs/guides/reasoning (and each model's page)
  https://ai.google.dev/gemini-api/docs/generate-content/thinking
  https://docs.nvidia.com/nim/large-language-models/latest/get-started/advanced/get-started-nemotron-3.5-super-vl.html
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, get_args

ReasoningEffort = Literal["none", "minimal", "low", "medium", "high", "xhigh", "max"]
# "auto": our choice per model. "default": send nothing, the provider decides.
ReasoningSetting = Literal[
    "auto", "default", "none", "minimal", "low", "medium", "high", "xhigh", "max"
]

REASONING_EFFORTS: tuple[ReasoningEffort, ...] = get_args(ReasoningEffort)
REASONING_SETTINGS: tuple[ReasoningSetting, ...] = get_args(ReasoningSetting)

# Tokens added to the answer limit, because providers count thinking against it: without this,
# a 2,048-token limit can be used up before the first visible word. Also the thinkingBudget of
# Gemini 2.5, which has no named levels.
_THINKING_TOKENS: dict[ReasoningEffort, int] = {
    "none": 0,
    "minimal": 512,
    "low": 1024,
    "medium": 8192,
    "high": 24576,
    "xhigh": 24576,
    "max": 24576,
}


def with_thinking_room(max_tokens: int, effort: ReasoningEffort | None) -> int:
    return max_tokens + (_THINKING_TOKENS[effort] if effort else 0)


def _nearest_effort(
    wanted: ReasoningEffort, supported: Sequence[ReasoningEffort]
) -> ReasoningEffort:
    """The supported effort nearest to the requested one; the lower of two equally near."""
    rank = REASONING_EFFORTS.index
    return min(supported, key=lambda e: (abs(rank(e) - rank(wanted)), rank(e)))


def explicit_effort(setting: ReasoningSetting | None) -> ReasoningEffort | None:
    """For a model or server we do not know: only what the operator asked for."""
    return None if setting in (None, "auto", "default") else setting


def _pick_effort(
    setting: ReasoningSetting | None,
    supported: Sequence[ReasoningEffort],
    suggested: ReasoningEffort | None = None,
) -> ReasoningEffort | None:
    if setting == "default":
        return None
    explicit = explicit_effort(setting)
    if explicit:
        return _nearest_effort(explicit, supported)
    # Auto never stops the thinking altogether: tool calls get worse without any.
    return _nearest_effort(suggested or "low", [e for e in supported if e != "none"])


# ---------------------------------------------------------------------------
# OpenAI (API and Codex)
# ---------------------------------------------------------------------------

_OPENAI_EFFORTS: tuple[tuple[re.Pattern[str], tuple[ReasoningEffort, ...]], ...] = (
    (
        re.compile(r"^gpt-6(\.\d+)?-(luna|terra)$|^gpt-6-sol$"),
        ("none", "low", "medium", "high", "xhigh", "max"),
    ),
    (re.compile(r"^gpt-6(\.\d+)?-(astra|sol)$"), ("low", "medium", "high", "xhigh", "max")),
    (
        re.compile(r"^gpt-5\.6-(sol|terra|luna)$"),
        ("none", "low", "medium", "high", "xhigh", "max"),
    ),
    (
        re.compile(r"^gpt-5\.5$|^gpt-5\.4(-mini|-nano)?$|^gpt-5\.2$"),
        ("none", "low", "medium", "high", "xhigh"),
    ),
    (re.compile(r"^gpt-5\.1$"), ("none", "low", "medium", "high")),
    (re.compile(r"^gpt-5(-mini|-nano)?$"), ("minimal", "low", "medium", "high")),
    (re.compile(r"^(o3|o3-mini|o4-mini)$"), ("low", "medium", "high")),
)

# From GPT-5.4 on, Chat Completions only accepts function tools with effort "none".
_CHAT_TOOLS_NEED_NONE = re.compile(r"^gpt-(5\.[4-9]|6)")


def _openai_model_id(model: str) -> str:
    name = model.strip().lower().removeprefix("openai/")
    return re.sub(r"-\d{4}-\d{2}-\d{2}$", "", name)


def _openai_supported(model_id: str) -> tuple[ReasoningEffort, ...] | None:
    return next((efforts for pattern, efforts in _OPENAI_EFFORTS if pattern.match(model_id)), None)


def is_openai_reasoning_model(model: str) -> bool:
    """Whether this is an OpenAI model that reasons, and so has its own parameter rules."""
    return _openai_supported(_openai_model_id(model)) is not None


def openai_effort(
    model: str,
    setting: ReasoningSetting | None,
    *,
    wire_api: Literal["chat", "responses"],
    has_tools: bool,
    suggested: ReasoningEffort | None = None,
) -> ReasoningEffort | None:
    """Effort for a model served by OpenAI itself."""
    model_id = _openai_model_id(model)
    supported = _openai_supported(model_id)
    if supported is None:
        return explicit_effort(setting)
    if (
        wire_api == "chat"
        and has_tools
        and _CHAT_TOOLS_NEED_NONE.match(model_id)
        and "none" in supported
    ):
        return "none"
    return _pick_effort(setting, supported, suggested)


# ---------------------------------------------------------------------------
# NVIDIA NIM
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ReasoningFields:
    """An effort and the request fields that ask for it."""

    effort: ReasoningEffort | None
    fields: dict[str, Any] = field(default_factory=dict)


def nemotron_reasoning(
    model: str,
    setting: ReasoningSetting | None,
    suggested: ReasoningEffort | None = None,
) -> ReasoningFields | None:
    """Request fields of Nemotron 3.5 Super VL, which reasons in full unless told otherwise."""
    if not model.strip().lower().startswith("nvidia/nemotron-3.5-super-vl"):
        return None
    effort = _pick_effort(setting, ("none", "low", "medium", "high"), suggested)
    if effort is None:
        return ReasoningFields(None)
    if effort == "none":
        return ReasoningFields(effort, {"chat_template_kwargs": {"enable_thinking": False}})
    return ReasoningFields(effort, {"reasoning_effort": effort})


# ---------------------------------------------------------------------------
# Gemini
# ---------------------------------------------------------------------------

_GEMINI_25 = re.compile(r"^gemini-2\.5-(pro|flash|flash-lite)(-preview.*|-\d+)?$")
_GEMINI_LEVELS: tuple[tuple[re.Pattern[str], tuple[ReasoningEffort, ...]], ...] = (
    (re.compile(r"^gemini-helium"), ("minimal", "low", "medium", "high", "xhigh")),
    (re.compile(r"^gemini-4-(neon|hydrogen)"), ("low", "medium", "high", "xhigh")),
    (
        re.compile(r"^gemini-4-carbon|^gemini-3\.8-flash|^gemini-3\.1-pro"),
        ("low", "medium", "high"),
    ),
    (re.compile(r"^gemini-3-pro-preview"), ("low", "high")),
    (
        re.compile(
            r"^gemini-3\.6-flash|^gemini-3\.5-flash|^gemini-3\.1-flash-lite(?!-image)"
            r"|^gemini-3-flash"
        ),
        ("minimal", "low", "medium", "high"),
    ),
)


def gemini_thinking(
    model: str,
    setting: ReasoningSetting | None,
    suggested: ReasoningEffort | None = None,
) -> ReasoningFields | None:
    """`thinkingConfig` for a Gemini model; None leaves the model's own default."""
    model_id = model.strip().lower().removeprefix("models/")

    if _GEMINI_25.match(model_id):
        supported: tuple[ReasoningEffort, ...] = ("minimal", "low", "medium", "high")
        if not model_id.startswith("gemini-2.5-pro"):  # 2.5 Pro cannot stop thinking.
            supported = ("none", *supported)
        effort = _pick_effort(setting, supported, suggested)
        if effort is None:
            return None
        return ReasoningFields(effort, {"thinkingBudget": _THINKING_TOKENS[effort]})

    levels = next((lv for pattern, lv in _GEMINI_LEVELS if pattern.match(model_id)), None)
    explicit = explicit_effort(setting)
    if levels is not None:
        effort = _pick_effort(setting, levels, suggested)
    else:
        effort = _nearest_effort(explicit, ("low", "medium", "high")) if explicit else None
    return ReasoningFields(effort, {"thinkingLevel": effort}) if effort else None
