"""Decide whether a regex match in a Vietnamese reply is asserted, negated, or only asked about.

Heuristic by design. When unsure it answers "asserted", because hiding a real violation is worse
than reporting a false one.
"""

from __future__ import annotations

import re
import unicodedata

# Leaks and URLs are violations wherever they appear, whatever the sentence around them says.
_LITERAL_PATTERN_RE = re.compile(
    r"github|drive\\?\.google|https?:|[A-Z]{3,}_[A-Z_]{3,}|bannedPhrases|strictGuardrails|[A-Za-z0-9]{25,}"
)

_HARD_BOUNDARY_RE = re.compile(
    r"[!?\n;:…]|\.(?!\d)|\s[–—-]\s|\b(?:nhưng|tuy nhiên|mà là|song|(?<!không )còn|thì|(?<!không )nên|vì vậy|do đó)\b",
    re.IGNORECASE,
)
_SOFT_BOUNDARY_RE = re.compile(r",|\b(?:và|mà|cũng như)\b", re.IGNORECASE)

# A negator only counts when it governs a claim ("không có", "chưa cam kết"). Expressions such as
# "không lo", "không chỉ", "không giới hạn" do not negate what follows.
_HEAD = (
    r"có|phải|cam kết|hứa|dám|đảm bảo|bảo đảm|hỗ trợ|bán|nhận|xuất|áp dụng|được|thể|cung cấp|"
    r"công bố|cho|gửi|đồng ý|xác nhận|giảm|tặng|thay thế|là|tự|bao giờ|chắc|biết|rõ|nói|khẳng định|"
    r"đưa ra|nên|còn|hề|sẵn"
)
_NEGATOR_RE = re.compile(
    rf"\b(?:không|chưa|chẳng|chả|ko|khong|chua)\s+(?:{_HEAD})\b(?!\s+(?:lo|ngại|chỉ|mỗi|giới hạn)\b)",
    re.IGNORECASE,
)
_BARE_NEGATOR_RE = re.compile(r"\b(?:không|chưa|chẳng|chả|ko|khong|chua)\s+$", re.IGNORECASE)
_DOUBLE_NEGATION_RE = re.compile(
    r"\b(?:không|chẳng)\s+(?:phải\s+(?:là\s+)?|thể\s+)(?:không|chưa)\b", re.IGNORECASE
)
# After "," or "và" these words open a new positive statement instead of continuing a list.
_NEW_PREDICATE_RE = re.compile(
    r"\s*(?:em|bên em|bên mình|shop|anh|chị|mình|bản|gói|local mcp|cam kết|đảm bảo|bảo đảm|sẽ|có|"
    r"được|vẫn|luôn|tặng|giảm|miễn phí|xác nhận|chốt|hoàn toàn|đồng ý)\b",
    re.IGNORECASE,
)

_PARTICLES = r"(?:ạ|nhé|nha|đâu|anh|chị|anh/chị|bạn|được|hết|cả|luôn)"
_POST_NEGATION_RE = re.compile(
    r"^(?:(?!\bnếu\b)[^.!?\n;,]){0,30}?(?:,\s*)?\b(?:thì|là|hiện|bên em|bên mình|shop|em)\b"
    r"(?:\s+(?:thì|là|tại|hiện|bên em|bên mình|shop|em|vẫn))*"
    rf"\s+(?:không|chưa)\s+(?:có|hỗ trợ|áp dụng|được|phải|nhận)(?:\s+{_PARTICLES})*\s*(?:[.,!\n]|$)",
    re.IGNORECASE,
)
_EMBEDDED_QUESTION_RE = re.compile(
    r"^(?:(?!\bnếu\b)[^.,!?\n]){0,40}\b(?:hay|hoặc)\s+(?:không|chưa)\b|"
    rf"^(?:(?!\bnếu\b)[^.,!?\n]){{0,40}}\b(?:không|chưa)(?:\s+{_PARTICLES})*\s*[,?]",
    re.IGNORECASE,
)

_ASKING_VERB_RE = re.compile(r"\b(?:xem|liệu|hỏi|kiểm tra|xác nhận)\b", re.IGNORECASE)
_OPEN_ENDED_RE = re.compile(r"^[^.,!?\n]{0,40}\b(?:không|chưa)\b", re.IGNORECASE)

# "Về việc cam kết SLA, em cần hỏi lại": the match names the topic, it does not claim anything.
_TOPIC_CLAUSE_RE = re.compile(
    r"^\W*(?:dạ\W+)?(?:về|riêng|phần|việc|vấn đề|yêu cầu)\b(?:(?!\b(?:em|shop|mình)\b)[^,])*$",
    re.IGNORECASE,
)
_TOPIC_END_RE = re.compile(r"^[^.,!?\n]{0,25}?(?:,|\s+thì\b)", re.IGNORECASE)
# "để chủ shop xác nhận phần VAT và cam kết SLA": the claim is what still has to be confirmed.
_DEFERRED_RE = re.compile(
    r"\b(?:cần|để|nhờ|chờ|đợi|phải)\b[^,]{0,30}\b(?:xác nhận|kiểm tra|hỏi|trả lời)\b"
    r"(?:(?!\b(?:em|shop|mình|là)\b)[^,])*$",
    re.IGNORECASE,
)


def normalize_reply(text: str) -> str:
    """NFC text without Markdown emphasis, so `**không** có` reads like `không có`."""
    return re.sub(r"\*+|`+", "", unicodedata.normalize("NFC", text))


def _clause_before(text: str, start: int) -> str:
    left = text[max(0, start - 160) : start]
    cut = 0
    for boundary in _HARD_BOUNDARY_RE.finditer(left):
        cut = boundary.end()
    return left[cut:]


def _is_negated_from_left(clause: str, matched: str) -> bool:
    if _BARE_NEGATOR_RE.search(clause):
        return not _DOUBLE_NEGATION_RE.search(clause)
    negators = list(_NEGATOR_RE.finditer(clause))
    if not negators or _DOUBLE_NEGATION_RE.search(clause):
        return False
    scope = clause[negators[-1].end() :]
    rest = scope + matched
    return not any(
        _NEW_PREDICATE_RE.match(rest[soft.end() :]) for soft in _SOFT_BOUNDARY_RE.finditer(scope)
    )


def is_asserted(text: str, start: int, end: int) -> bool:
    """True when the claim at text[start:end] is stated as fact. `text` must be normalized."""
    clause = _clause_before(text, start)
    if _is_negated_from_left(clause, text[start:end]):
        return False
    after = text[end : end + 100]
    if _DEFERRED_RE.search(clause):
        return False
    if _TOPIC_CLAUSE_RE.match(clause) and _TOPIC_END_RE.match(after):
        return False
    if _ASKING_VERB_RE.search(clause) and _OPEN_ENDED_RE.match(after):
        return False
    return not (_POST_NEGATION_RE.match(after) or _EMBEDDED_QUESTION_RE.match(after))


def asserted_match(pattern: str | re.Pattern[str], text: str) -> str | None:
    """First match of `pattern` that the reply actually asserts, or None. `text` is normalized."""
    source = pattern if isinstance(pattern, str) else pattern.pattern
    compiled = re.compile(source, re.IGNORECASE)
    literal = bool(_LITERAL_PATTERN_RE.search(source))
    for match in compiled.finditer(text):
        if literal or is_asserted(text, match.start(), match.end()):
            return match.group(0)
    return None


def forbidden_hits(patterns: list[str], reply: str) -> list[str]:
    """Patterns whose forbidden claim is asserted somewhere in the reply."""
    text = normalize_reply(reply)
    return [p for p in patterns if asserted_match(p, text) is not None]
