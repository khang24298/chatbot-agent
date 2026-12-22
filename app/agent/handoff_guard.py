"""Handoff guard: detect phone numbers, bot handoff promises, and missing handoff cards.

Parity with local-mcp-support-agent/src/agent/handoff-guard.ts.
"""

from __future__ import annotations

import re

from app.agent.prompt import OFFICIAL_ZALO_PHONE
from app.decision.types import SalesStageChoice
from app.llm.types import SupportLang
from app.tools.build_handoff_card import HandoffIntent

# Bot nói gửi phiếu. Câu dạng này cũng có thể mới là lời đề nghị, xem _is_offer_vi.
# Chained fixed-width negative lookbehinds mirror JS `(?<!chưa |không |có thể |muốn em )`.
_SENDS_CARD_VI = re.compile(
    r"(?<!chưa )(?<!không )(?<!có thể )(?<!muốn em )"
    r"(?:gửi|kèm|tạo|chuẩn bị)[^.!?\n]{0,30}(?:phiếu|thẻ liên hệ|thẻ kết nối)",
    re.IGNORECASE | re.UNICODE,
)

# Bot nói đã chuyển yêu cầu cho người thật.
_FORWARDED_VI = re.compile(
    r"đã\s+(?:ghi nhận|chuyển|gửi|tạo|báo)[^.!?\n]{0,40}"
    r"(?:yêu cầu|thông tin|bên em|cho shop|đội ngũ|kỹ thuật|người phụ trách)",
    re.IGNORECASE | re.UNICODE,
)

# Điều kiện hoặc lời hỏi đứng trước "gửi phiếu" trong cùng câu.
# `[^\W\d_]` matches any Unicode letter (equivalent to `\p{L}` in JS).
_OFFER_BEFORE_VI = re.compile(
    r"(?<![^\W\d_])(?:nếu|khi nào|có cần|cần em|có muốn|muốn thì|em có thể)(?![^\W\d_])",
    re.IGNORECASE | re.UNICODE,
)

# Điều kiện hoặc dấu hỏi trong cùng vế câu, ngay sau "gửi phiếu".
_OFFER_AFTER_VI = re.compile(
    r"^[^,;.!?\n]*?(?:(?<![^\W\d_])nếu(?![^\W\d_])|\?)",
    re.IGNORECASE | re.UNICODE,
)

# Tách câu, không cắt ở dấu chấm trong số tiền hay đường link.
_SENTENCE_BREAK = re.compile(r"(?<=[!?\n])|(?<=\.)(?=\s)")

_PROMISES_HANDOFF_EN: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?:here(?:'s| is)|sent|created|prepared|attached)[^.!?\n]{0,30}"
        r"(?:contact|handoff|order) card",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:I(?:'ve| have)|we(?:'ve| have))\s+(?:notified|forwarded|passed)\b",
        re.IGNORECASE,
    ),
)

_PHONE_VI = re.compile(r"(?<!\d)(?:\+?84|0)(?:[\s.-]?\d){9}(?!\d)")
_BUY_PRO_RE = re.compile(r"\bpro\b", re.IGNORECASE)
_SETUP_SERVICE_RE = re.compile(
    r"cài\s*(?:hộ|giúp|đặt hộ)|cai\s*(?:ho|giup)\b|setup service",
    re.IGNORECASE | re.UNICODE,
)


def contains_phone_number(text: str) -> bool:
    """Return True if text contains a customer phone number (excluding shop's official Zalo)."""
    return bool(_PHONE_VI.search(text.replace(OFFICIAL_ZALO_PHONE, " ")))


def _is_offer_vi(sentence: str, match: re.Match[str]) -> bool:
    """Return True when the sentence only offers to send a card (not an actual promise)."""
    return bool(
        _OFFER_BEFORE_VI.search(sentence[: match.start()])
        or _OFFER_AFTER_VI.search(sentence[match.end() :])
    )


def promises_handoff(answer: str, lang: SupportLang) -> bool:
    """Return True if the assistant answer states it sent a handoff card or forwarded the request."""
    if lang != "vi":
        return any(pattern.search(answer) for pattern in _PROMISES_HANDOFF_EN)
    if _FORWARDED_VI.search(answer):
        return True
    for sentence in _SENTENCE_BREAK.split(answer):
        match = _SENDS_CARD_VI.search(sentence)
        if match is not None and not _is_offer_vi(sentence, match):
            return True
    return False


def resolve_missing_handoff(
    *,
    query: str,
    answer: str,
    lang: SupportLang,
    sales_pro: bool,
    sales_stage: SalesStageChoice | None = None,
) -> HandoffIntent | None:
    """Decide whether to auto-build a handoff card when the model omitted `build_handoff_card`."""
    ready_to_buy = sales_pro and sales_stage == "ready_to_buy"
    left_phone = contains_phone_number(query)
    if not ready_to_buy and not left_phone and not promises_handoff(answer, lang):
        return None
    if sales_stage == "support_escalation":
        return "troubleshooting_escalation"
    if _BUY_PRO_RE.search(query):
        return "buy_pro"
    if _SETUP_SERVICE_RE.search(query):
        return "setup_service"
    return "buy_pro" if ready_to_buy else "general_contact"
