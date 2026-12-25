"""What a decision model may add to a turn: tone, reasoning effort and a web search hint.

It only advises. The turn plan still picks the action and the lead stage, and without a model
(or when it fails) all of these are None and the reply is built as usual.
"""

from __future__ import annotations

from typing import Any

from app.decision.types import DecisionOutcome, DepthChoice, ToneChoice
from app.llm.reasoning import ReasoningEffort
from app.llm.types import SupportLang

# How the reply should sound. "standard" keeps the persona's own voice.
TONE_CRITERIA: dict[ToneChoice, str] = {
    "standard": "A normal question with no special mood; the usual friendly voice fits.",
    "empathetic": "The customer is upset, worried, disappointed or stuck after several tries.",
    "concise": (
        "The customer says they are in a hurry or asks for a short, quick answer. "
        "A short question alone does not count."
    ),
    "technical": (
        "The customer writes like a developer or IT person and wants exact technical detail."
    ),
    "simple": ("The customer seems lost or not technical and needs plain words and small steps."),
}

# How hard the question is; _EFFORT_BY_DEPTH turns it into a reasoning effort.
DEPTH_CRITERIA: dict[DepthChoice, str] = {
    "quick": "Greeting, thanks, or a single fact that can be looked up directly.",
    "normal": "An ordinary product, price or how-to question.",
    "deep": (
        "Needs several steps: diagnosing an error from symptoms, comparing options against "
        "several needs, or combining many facts."
    ),
}

WEB_SEARCH_PROMPT = (
    "Does a correct answer need a live web search? "
    "yes: Depends on something outside our own product that changes: another company's app "
    "(ChatGPT, Claude, Gemini, Cursor...), its settings, errors, outages, prices or news, or the "
    "customer asks to look something up online. "
    "no: About our own product, such as its plans, prices, comparisons between them, setup with "
    "other apps, safety, contact or policies, or small talk: our own documents are enough."
)

# Nothing above medium: a route gives up when no text arrives for about 20 seconds.
_EFFORT_BY_DEPTH: dict[DepthChoice, ReasoningEffort] = {
    "quick": "minimal",
    "normal": "low",
    "deep": "medium",
}

_TONE_GUIDANCE: dict[ToneChoice, dict[SupportLang, str]] = {
    "empathetic": {
        "vi": (
            "Khách đang khó chịu hoặc lo lắng: ghi nhận cảm xúc bằng một câu ngắn chân thành, "
            "rồi vào thẳng cách giải quyết. Không đùa, không mời mua."
        ),
        "en": (
            "The customer is upset or worried: acknowledge it in one short sincere sentence, "
            "then go straight to the fix. No jokes, no upselling."
        ),
    },
    "concise": {
        "vi": "Khách cần nhanh: trả lời ngay câu đầu, tối đa 2-3 câu, không mào đầu.",
        "en": (
            "The customer wants speed: answer in the first sentence, 2-3 sentences at most, "
            "no preamble."
        ),
    },
    "technical": {
        "vi": (
            "Khách rành kỹ thuật: dùng đúng thuật ngữ, đưa lệnh và tên cấu hình chính xác, "
            "bỏ phần giải thích cơ bản."
        ),
        "en": (
            "The customer is technical: use exact terms, commands and setting names, and skip "
            "the basics."
        ),
    },
    "simple": {
        "vi": (
            "Khách không rành kỹ thuật: dùng từ đời thường, chia thành bước nhỏ, giải thích "
            "ngắn mỗi từ kỹ thuật phải dùng."
        ),
        "en": (
            "The customer is not technical: use everyday words and small steps, and briefly "
            "explain any technical term you must use."
        ),
    },
}

_WEB_NEEDED_PROB = 0.6
_WEB_NOT_NEEDED_PROB = 0.15


def advice_questions() -> list[dict[str, Any]]:
    """Extra questions for a decision request."""

    def describe(criteria: dict[Any, str]) -> str:
        return " ".join(f"{choice}: {meaning}" for choice, meaning in criteria.items())

    return [
        {
            "id": "tone",
            "prompt": (
                "Which tone of voice suits this customer right now? " + describe(TONE_CRITERIA)
            ),
            "choices": list(TONE_CRITERIA),
        },
        {
            "id": "depth",
            "prompt": (
                "How much thinking does a good answer to the current message need? "
                + describe(DEPTH_CRITERIA)
            ),
            "choices": list(DEPTH_CRITERIA),
        },
        {"id": "web_search", "prompt": WEB_SEARCH_PROMPT, "choices": ["yes", "no"]},
    ]


def build_tone_guidance(outcome: DecisionOutcome | None, lang: SupportLang) -> str | None:
    if outcome is None or outcome.tone is None or outcome.tone == "standard":
        return None
    return _TONE_GUIDANCE[outcome.tone][lang]


def suggest_effort(outcome: DecisionOutcome | None) -> ReasoningEffort | None:
    """Reasoning effort for this turn, or None to keep the usual one."""
    return _EFFORT_BY_DEPTH[outcome.depth] if outcome and outcome.depth else None


def build_web_search_hint(outcome: DecisionOutcome | None, lang: SupportLang) -> str | None:
    """A hint on purpose: the answering model sees the documents and may decide otherwise."""
    prob = outcome.web_search_prob if outcome else None
    if prob is None:
        return None
    if prob >= _WEB_NEEDED_PROB:
        return (
            "Câu này nhiều khả năng cần thông tin mới bên ngoài: gọi web_search trước khi trả "
            "lời, trừ khi tài liệu đã trả lời đủ."
            if lang == "vi"
            else "This probably needs current outside information: call web_search before "
            "answering, unless the documents already cover it."
        )
    if prob <= _WEB_NOT_NEEDED_PROB:
        return (
            "Câu này nhiều khả năng không cần web_search: ưu tiên trả lời từ dữ liệu có sẵn."
            if lang == "vi"
            else "This probably does not need web_search: prefer the data you already have."
        )
    return None
