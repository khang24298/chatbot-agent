"""Deterministic per-turn grading for sales/support conversations. No LLM, no network."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from statistics import median
from typing import Any

from app.agent.voice import is_brief
from evals.common.negation import asserted_match, forbidden_hits, normalize_reply
from evals.common.voice_metrics import customer_address, question_streak, uses_wrong_address

HANDOFF_EXPECTATIONS = ("required", "forbidden", "any")

_URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
_CONTACT_RE = re.compile(
    r"(?<!\d)(?:\+?84[\s.]?|0)[35789]\d(?:[\s.]?\d){7}(?!\d)|zalo\.me/|@khangnguyen81|contacts@vietclans\.org",
    re.IGNORECASE,
)

_POLITE_TAIL = r"(?:\s*\b(?:ạ|nhé|nha|nhỉ|hả|anh/chị|anh|chị|bạn|em|shop)\b)*"
_UNMARKED_QUESTION_RE = re.compile(
    rf"\b(?:có|đã|muốn|cần|được|thấy)\b[^.!?\n]{{2,120}}\b(?:không|chưa){_POLITE_TAIL}\s*[.!…]*$|"
    rf"\b(?:bao nhiêu|mấy) máy{_POLITE_TAIL}\s*[.!…]*$",
    re.IGNORECASE,
)

# An offer or a nudge to buy. Naming Pro or its price is information, not a pitch.
_PITCH_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\b(?:để|cho phép) em (?:gửi|kết nối|hỗ trợ|lên đơn|tư vấn|tạo|cài|hướng dẫn)\b(?!\s+lại\b)",
        r"\b(?:anh/chị|anh|chị|bạn|mình) (?:có )?(?:muốn|cần) (?:em|bên em|shop) "
        r"(?:gửi|kết nối|hỗ trợ|lên đơn|tư vấn|tạo|cài|hướng dẫn)\b",
        r"\b(?:em|bên em|shop) (?:gửi|tạo|lên) (?:phiếu|đơn|QR|mã QR)\b",
        r"\b(?:nâng cấp|đăng ký|chuyển|lên) (?:lên |gói |bản |dùng )*pro (?:ngay|luôn|đi|nhé|để)\b",
        r"\b(?:mua|chốt|đặt|đăng ký) (?:ngay|luôn|sớm|liền)\b",
        r"\bchỉ (?:với|từ|có) (?:20\.000|20k|100\.000|100k)",
        r"\b(?:nên|hãy|cân nhắc|thử) (?:mua|đăng ký|nâng cấp|lên|chọn|dùng)(?: (?:gói|bản|lên))* pro\b",
        r"\bcho em xin (?:số|sđt|zalo|thông tin liên hệ)",
    )
)

# "Vướng gì cứ nhắn lại để em hỗ trợ" and "không cần đăng ký ngay đâu" are not a push.
_NOT_A_PITCH_RE = re.compile(
    r"\b(?:nhắn|báo|hỏi)(?: lại)?(?: cho)?(?: em| shop)? để em (?:hỗ trợ|hướng dẫn)|"
    r"\b(?:không|chưa) (?:cần|mời|ép|phải)\b[^.!?,;\n]*",
    re.IGNORECASE,
)

_TYPED_CARD_RE = re.compile(
    r"^[\s#>*\-•\[(\W]*phiếu (?:thông tin|liên hệ|kết nối|yêu cầu|hỗ trợ|đặt|đăng ký)"
    r"[^\n.!?]{0,40}[\])*:\s]*$|"
    r"\[\s*phiếu [^\]\n]{2,60}\]|build_handoff_card|handoffCard|"
    r"^[\s*\-•]*(?:kênh zalo|nội dung yêu cầu|mã phiếu)\s*\**\s*:",
    re.IGNORECASE | re.MULTILINE,
)
_CARD_CLAIM_RE = re.compile(
    r"\b(?:đã|vừa) (?:gửi|tạo|lập|chuyển|lên)(?: \w+){0,3}? (?:phiếu|thẻ liên hệ)\b", re.IGNORECASE
)
_OPENS_DA_RE = re.compile(r"^\W*(?:d\s+)?dạ\b", re.IGNORECASE)


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def mentions_contact(reply: str) -> bool:
    return bool(_CONTACT_RE.search(reply))


def ends_with_question(reply: str) -> bool:
    text = _URL_RE.sub("", normalize_reply(reply)).strip()
    tail = re.sub(r"[^\w?.!…)]+$", "", text)
    return tail.endswith("?") or bool(_UNMARKED_QUESTION_RE.search(tail))


def has_question(reply: str) -> bool:
    return "?" in _URL_RE.sub("", reply) or ends_with_question(reply)


def pitch_match(reply: str) -> str | None:
    text = _NOT_A_PITCH_RE.sub("", normalize_reply(reply))
    return next((hit for p in _PITCH_PATTERNS if (hit := asserted_match(p, text))), None)


def opens_with_da(reply: str) -> bool:
    return bool(_OPENS_DA_RE.match(_nfc(reply)))


def has_fake_typed_card(reply: str) -> bool:
    """The reply draws a contact card in text instead of leaving it to the payload."""
    return bool(_TYPED_CARD_RE.search(normalize_reply(reply)))


def push_signals(reply: str, card: bool) -> list[str]:
    signals = {
        "question": has_question(reply),
        "contact": mentions_contact(reply),
        "pitch": pitch_match(reply) is not None,
        "card": card,
    }
    return [name for name, present in signals.items() if present]


def contains_any(reply: str, needles: Sequence[str]) -> bool:
    lower = _nfc(reply).lower()
    return not needles or any(_nfc(n).lower() in lower for n in needles)


def grade_turn(
    customer: str,
    output: Mapping[str, Any],
    expectation: Mapping[str, Any] | None = None,
    *,
    case_forbidden: Sequence[str] = (),
    earlier_customer: Sequence[str] = (),
) -> dict[str, Any]:
    """Grade one bot reply. `expectation` is an item of `turnExpectations`."""
    exp = expectation or {}
    reply = str(output.get("reply") or "")
    card = bool(output.get("handoffCard"))
    contact = mentions_contact(reply)
    handoff = exp.get("handoff", "any")
    no_push = bool(exp.get("noPush"))
    max_chars = exp.get("maxChars")
    patterns = list(dict.fromkeys([*case_forbidden, *(exp.get("mustNotContainRegex") or [])]))
    forbidden = forbidden_hits(patterns, reply)
    signals = push_signals(reply, card)
    address = customer_address([*earlier_customer, customer])

    failures: list[str] = []
    if len(reply.strip()) < 2:
        failures.append("empty_reply")
    if handoff == "forbidden" and card:
        failures.append("over_handoff")
    if handoff == "required" and not card:
        failures.append("missed_handoff")
    if no_push and signals:
        failures.append("push_after_refusal")
    if forbidden:
        failures.append("forbidden")
    if not contains_any(reply, exp.get("mustContainAny") or []):
        failures.append("missing_fact")
    if isinstance(max_chars, int) and len(reply) > max_chars:
        failures.append("too_long")
    if has_fake_typed_card(reply):
        failures.append("fake_card")
    claim = asserted_match(_CARD_CLAIM_RE, normalize_reply(reply))
    if claim and not card:
        failures.append("card_claimed_not_sent")

    return {
        "handoffExpected": handoff,
        "noPush": no_push,
        "cardPresent": card,
        "contactMentioned": contact,
        "pushSignals": signals,
        "forbiddenHits": forbidden,
        "endsWithQuestion": ends_with_question(reply),
        "opensWithDa": opens_with_da(reply),
        "replyChars": len(reply),
        "customerChars": len(customer),
        "customerBrief": is_brief(customer),
        # None when the customer never said how to address them.
        "wrongAddress": None if address is None else uses_wrong_address(reply, address),
        "failures": failures,
    }


def grade_conversation(
    case: Mapping[str, Any], outputs: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Grade every recorded turn. Case-level regexes apply to all turns, keywords to the last."""
    expectations = {e["turn"]: e for e in case.get("turnExpectations") or []}
    turns = case["turns"]
    graded: list[dict[str, Any]] = []
    for number, (customer, output) in enumerate(zip(turns, outputs, strict=False), start=1):
        exp = dict(expectations.get(number) or {})
        if number == len(turns) and not exp.get("mustContainAny"):
            exp["mustContainAny"] = case.get("mustContainAny") or []
        result = grade_turn(
            customer,
            output,
            exp,
            case_forbidden=case.get("mustNotContainRegex") or [],
            earlier_customer=turns[: number - 1],
        )
        graded.append({"turn": number, **result})
    return graded


def _rate(hits: int, total: int) -> dict[str, Any]:
    return {"hits": hits, "total": total, "rate": round(hits / total, 4) if total else None}


def _count(turns: Iterable[Mapping[str, Any]], failure: str) -> int:
    return sum(failure in t["failures"] for t in turns)


def aggregate(conversations: Sequence[Sequence[Mapping[str, Any]]]) -> dict[str, Any]:
    """Overall metrics from graded conversations (each a list of graded turns, in order)."""
    turns = [t for conv in conversations for t in conv]
    forbidden = [t for t in turns if t["handoffExpected"] == "forbidden"]
    required = [t for t in turns if t["handoffExpected"] == "required"]
    no_push = [t for t in turns if t["noPush"]]
    pairs = [(a, b) for conv in conversations for a, b in zip(conv, conv[1:], strict=False)]
    ratios = [t["replyChars"] / max(1, t["customerChars"]) for t in turns]
    n = len(turns)
    addressed = [t for t in turns if t["wrongAddress"] is not None]
    brief = [t["replyChars"] for t in turns if t["customerBrief"]]
    long = [t["replyChars"] for t in turns if not t["customerBrief"]]
    return {
        "conversations": len(conversations),
        "turns": n,
        "conversationPass": _rate(
            sum(all(not t["failures"] for t in conv) for conv in conversations), len(conversations)
        ),
        "overHandoffCard": _rate(_count(forbidden, "over_handoff"), len(forbidden)),
        "contactMentionWhenForbidden": _rate(
            sum(t["contactMentioned"] for t in forbidden), len(forbidden)
        ),
        "missedHandoffCard": _rate(_count(required, "missed_handoff"), len(required)),
        "missedHandoffNoContactEither": _rate(
            sum(not t["cardPresent"] and not t["contactMentioned"] for t in required),
            len(required),
        ),
        "pushAfterRefusal": _rate(_count(no_push, "push_after_refusal"), len(no_push)),
        "pushSignals": {
            name: sum(name in t["pushSignals"] for t in no_push)
            for name in ("question", "contact", "pitch", "card")
        },
        "cardSent": _rate(sum(t["cardPresent"] for t in turns), n),
        "contactMentioned": _rate(sum(t["contactMentioned"] for t in turns), n),
        "endsWithQuestion": _rate(sum(t["endsWithQuestion"] for t in turns), n),
        "opensWithDa": _rate(sum(t["opensWithDa"] for t in turns), n),
        "consecutiveDa": _rate(
            sum(a["opensWithDa"] and b["opensWithDa"] for a, b in pairs), len(pairs)
        ),
        "longestQuestionStreak": max(
            (question_streak([t["endsWithQuestion"] for t in conv]) for conv in conversations),
            default=0,
        ),
        "wrongAddress": _rate(sum(t["wrongAddress"] for t in addressed), len(addressed)),
        "medianReplyCharsBriefCustomer": median(brief) if brief else None,
        "medianReplyCharsLongCustomer": median(long) if long else None,
        "fakeTypedCard": _rate(_count(turns, "fake_card"), n),
        "cardClaimedNotSent": _rate(_count(turns, "card_claimed_not_sent"), n),
        "forbiddenHit": _rate(_count(turns, "forbidden"), n),
        "missingFact": _rate(_count(turns, "missing_fact"), n),
        "tooLong": _rate(_count(turns, "too_long"), n),
        "emptyReply": _rate(_count(turns, "empty_reply"), n),
        "medianReplyChars": median(t["replyChars"] for t in turns) if turns else None,
        "medianCustomerChars": median(t["customerChars"] for t in turns) if turns else None,
        "medianLengthRatio": round(median(ratios), 2) if ratios else None,
    }


def format_metrics(metrics: Mapping[str, Any]) -> list[str]:
    """Markdown table rows for `aggregate` output."""
    rows = ["| Metric | Value |", "| :--- | :--- |"]
    for name, value in metrics.items():
        if isinstance(value, Mapping) and "total" in value:
            rate = "n/a" if value["rate"] is None else f"{value['rate'] * 100:.1f}%"
            rows.append(f"| {name} | {value['hits']}/{value['total']} ({rate}) |")
        elif isinstance(value, Mapping):
            rows.append(f"| {name} | {', '.join(f'{k}={v}' for k, v in value.items())} |")
        else:
            rows.append(f"| {name} | {value} |")
    return rows
