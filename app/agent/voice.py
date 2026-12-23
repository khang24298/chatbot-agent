"""Per-turn voice cues and a small clean-up of replies, so a conversation sounds human.

Pure functions. Precision matters more than recall: calling a customer by the wrong gender is far
worse than falling back to the persona's neutral "anh/chị".
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from app.decision.understanding import _normalize, _vi
from app.llm.types import SupportLang
from app.rag.vietnamese import fold_vietnamese

CUSTOMER_ADDRESSES = ("anh", "chị")


class ChatTurn(Protocol):
    @property
    def role(self) -> str: ...

    @property
    def content(self) -> str: ...


@dataclass(frozen=True, slots=True)
class VoiceCues:
    # One of CUSTOMER_ADDRESSES, or None to keep the persona's default.
    customer_address: str | None = None
    customer_brief: bool = False
    skip_da: bool = False
    skip_question: bool = False
    # The turn plan forbids a closing question; only then may `polish_reply` remove one.
    no_question: bool = False


# ---------------------------------------------------------------------------
# How the customer refers to themselves
# ---------------------------------------------------------------------------

_CODE_RE = re.compile(r"```.*?(?:```|\Z)|`[^`\n]*`", re.DOTALL)
_URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
# "anh/chị" and "a/c" name whoever reads the message, not the writer.
_BOTH_RE = _vi(r"anh\s*/\s*chị|anh chị|a\s*/\s*c")
_CLAUSE_SPLIT_RE = re.compile(r"[,.;:!?()\n…]+")

# "c" must not be drive C, C++ or C#.
_P = r"(?P<p>anh|chị|a|(?<!\u1ed5 )(?<!drive )c(?![+#\\]))"
_J = r"(?:em|e)"
_START = r"^\s*(?:(?:thì|mà|nhưng|vì|nếu|ok|oke|vâng|dạ|ừ|thôi|rồi|còn|chứ|giờ|à|\w+ ơi) )*"
_END = r"(?=\s*$| (?:"


def _frame(pattern: str) -> re.Pattern[str]:
    # `_vi` adds word boundaries around the whole pattern, which "^" cannot sit inside.
    if pattern.startswith("^"):
        return re.compile("^" + _vi(pattern[1:]).pattern)
    return _vi(pattern)


# Each frame only accepts the words that may follow a self-reference, so third parties
# ("chị kế toán", "anh Nam", "anh ấy") never match.
_FOR_ME = _frame(
    rf"cho {_P}{_END}hỏi|xin|mua|đặt|lấy|chốt|đăng ký|biết|xem|thử|tải|tham khảo|\d+|một|hai|ba"
    r"|nhé|nha|nhá|đi|với|luôn|ạ|nhen)(?!\w))"
)
_LET_ME = _frame(
    rf"để {_P}(?= (?:hỏi|bàn|xem|coi|suy|nghĩ|tính|trình|về|tự|cân|thử|check|kiểm|cài|tải"
    r"|chuyển|mua|làm|chạy|xin|đọc|nghiên)(?!\w))"
)
_I_VERB = _frame(
    rf"{_START}{_P}(?= (?P<verb>muốn|mua|lấy|chốt|định|tính|cần|đăng ký|hỏi|tìm hiểu|nói rồi"
    r"|suy nghĩ|về bàn|đang (?:dùng|xài|tìm hiểu)|tự (?:cài|làm|tải)"
    r"|(?:không|chưa|chẳng) (?:mua|muốn|cần|biết|rành|định|chốt)"
    r"|cài(?! (?:giúp|hộ|giùm|dùm|cho))|(?:dùng|xài) (?:\d+|thử|free|pro|gói|bản)|có \d+|\d+ máy"
    r"|là (?:nhân viên|dân|chủ|người mới|giáo viên|sinh viên))(?!\w))"
)
_MY_THING = _frame(
    r"(?P<noun>vợ|chồng|sếp|máy tính|máy|laptop|file|số|sđt|máy của|file của|dữ liệu của"
    rf"|sếp của) {_P}{_END}\d+|bảo|nói|làm|dùng|xài|muốn|chưa|không|đã|ok|duyệt|đồng|chê|hỏi|chạy|dính|bị|hay"
    r"|rồi|nhé|nha|ạ|đang|là|cũng|bị|với|thì|có|đây)(?!\w))"
)
_MY_TEAM = _frame(rf"(?:bên|công ty|cty|phòng|team|nhà) {_P}(?= (?:(?:đang )?có |gồm )?\d+)")
_HELP_ME = _frame(
    rf"(?P<verb>giúp|giùm|dùm|hộ|hỗ trợ|gửi|tư vấn|gọi) {_P}{_END}nhé|nha|nhá|với|đi|ạ|luôn|cái"
    r"|link|báo giá|\d+)(?!\w))"
)

# The customer calls themselves "em", so the shop keeps the persona's neutral address.
_JUNIOR: tuple[re.Pattern[str], ...] = (
    _frame(rf"cho {_J}(?= (?:hỏi|xin|mua|đặt|lấy|đăng ký|biết|\d+|một|với|nhé|ạ)(?!\w))"),
    _frame(
        rf"{_START}{_J}(?= (?:muốn|cần|định|tính|mua|lấy|chốt|hỏi|xin|cảm ơn|cám ơn|sinh viên"
        r"|đang (?:dùng|xài|tìm)|(?:chưa|không) (?:mua|muốn|rành|biết)"
        r"|là (?:nhân viên|sinh viên|sv|dân|người mới|giáo viên|chủ))(?!\w))"
    ),
    _frame(rf"để {_J}(?= (?:hỏi|bàn|suy|nghĩ|xem|coi|trình|về|gửi|chuyển)(?!\w))"),
    _frame(rf"(?:giúp|giùm|dùm|hỗ trợ) {_J}{_END}với|nhé|ạ|đi)(?!\w))"),
)

_UNSET = "unset"


def _senior_hits(clause: str, accented: bool) -> set[str]:
    hits: set[str] = set()
    for frame in (_FOR_ME, _LET_ME, _I_VERB, _MY_THING, _MY_TEAM, _HELP_ME):
        for match in frame.finditer(clause):
            pronoun = match.group("p")
            # Unaccented "chi" is also "chỉ" and "anh" is also "ảnh".
            if frame is _I_VERB and pronoun == "chi":
                continue
            if not accented and frame is _MY_THING and match.group("noun") in ("may", "so"):
                continue
            if not accented and frame is _HELP_ME and match.group("verb") in ("gui", "goi"):
                continue
            hits.add("anh" if pronoun in ("anh", "a") else "chị")
    return hits


def _self_reference(message: str) -> str | None:
    """ "anh"/"chị", None when the message says it is neither, or `_UNSET` when it says nothing."""
    raw = unicodedata.normalize("NFC", _URL_RE.sub(" ", _CODE_RE.sub(" ", message))).lower()
    accented = fold_vietnamese(raw) != " ".join(raw.split())
    text = _BOTH_RE.sub(" _ ", _normalize(raw))
    hits: set[str | None] = set()
    for clause in _CLAUSE_SPLIT_RE.split(text):
        clause = clause.strip()
        if not clause:
            continue
        hits.update(_senior_hits(clause, accented))
        if any(frame.search(clause) for frame in _JUNIOR):
            hits.add(None)
    if not hits:
        return _UNSET
    return hits.pop() if len(hits) == 1 else None


def _customer_address(messages: Sequence[str]) -> str | None:
    for message in reversed(messages):
        found = _self_reference(message)
        if found != _UNSET:
            return found
    return None


# ---------------------------------------------------------------------------
# Cues
# ---------------------------------------------------------------------------

_BRIEF_MAX_WORDS = 8
_BRIEF_MAX_CHARS = 40
_PHONE_RE = re.compile(r"\d(?:[\s.\-]?\d){7,}")
_LOG_RE = re.compile(r"\n|```|\b(?:error|exception|not found|denied|failed)\b|\w_\w", re.IGNORECASE)

_OPENS_DA_RE = re.compile(r"^\W*(?:dạ|da(?= ))(?!\w)", re.IGNORECASE)
_UNMARKED_QUESTION_RE = re.compile(
    r"\b(?:có|muốn|cần|được)\b[^.!?\n]{2,100}\b(?:không|chưa)"
    r"(?: (?:ạ|nhé|nha|anh/chị|anh|chị|bạn|em))*\s*[.!…]*$",
    re.IGNORECASE,
)
_TRAILING_DECORATION_RE = re.compile(r"[^\w?.!…)]+$")


def is_brief(message: str) -> bool:
    text = message.strip()
    if not text or _URL_RE.search(text) or _PHONE_RE.search(text) or _LOG_RE.search(text):
        return False
    return len(text) <= _BRIEF_MAX_CHARS and len(text.split()) <= _BRIEF_MAX_WORDS


def _asks_back(reply: str) -> bool:
    text = _URL_RE.sub("", unicodedata.normalize("NFC", reply)).strip()
    tail = _TRAILING_DECORATION_RE.sub("", text)
    return tail.endswith("?") or bool(_UNMARKED_QUESTION_RE.search(tail))


def read_voice_cues(
    query: str,
    history: Sequence[ChatTurn],
    lang: SupportLang,
    *,
    no_question: bool = False,
    mirror_address: bool = True,
) -> VoiceCues:
    """Read cues from the current message and the earlier turns (which exclude `query`).

    `mirror_address=False` keeps the persona's own word for the customer, such as "bạn".
    """
    customer = [turn.content for turn in history if turn.role == "user"]
    last_reply = next((t.content for t in reversed(history) if t.role == "assistant"), "")
    last_reply = unicodedata.normalize("NFC", last_reply)
    vi = lang == "vi"
    return VoiceCues(
        customer_address=_customer_address([*customer, query]) if vi and mirror_address else None,
        customer_brief=is_brief(query),
        skip_da=vi and bool(_OPENS_DA_RE.match(last_reply)),
        skip_question=no_question or _asks_back(last_reply),
        no_question=no_question,
    )


def build_voice_guidance(cues: VoiceCues, lang: SupportLang) -> str:
    """Trusted prompt text built from fixed strings only; empty when no cue applies."""
    lines: list[str] = []
    if lang == "vi":
        if cues.customer_address in CUSTOMER_ADDRESSES:
            address = cues.customer_address
            lines.append(f'Khách xưng "{address}": gọi khách là "{address}", không gọi "anh/chị".')
        if cues.customer_brief:
            lines.append("Khách nhắn ngắn: đáp 1–2 câu, vào thẳng ý.")
        if cues.skip_da:
            lines.append('Tin trước đã mở bằng "Dạ": tin này vào thẳng nội dung.')
        if cues.skip_question:
            lines.append("Không kết bằng câu hỏi, trừ khi <turn_action> yêu cầu hỏi.")
    else:
        if cues.customer_brief:
            lines.append("The customer wrote briefly: reply in one or two sentences.")
        if cues.skip_question:
            lines.append("Do not end with a question unless <turn_action> asks for one.")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Reply clean-up
# ---------------------------------------------------------------------------

_DA_PREFIX_RE = re.compile(r"^\s*Dạ(?:\s*,\s*|[ \t]+)")
# Short answers built on these words sound curt or broken without "Dạ".
_KEEPS_DA = frozenset({"vâng", "ạ", "thưa", "ok", "vậy", "thế"})
_ANSWER_WORDS = frozenset({"có", "được", "không", "chưa", "đúng", "phải", "rồi"})
_MIN_WORDS = 4

_YOU = r"(?:anh/chị|anh|chị|bạn|mình)"
_AH = r"(?: (?:ạ|nhé|nha))?"
_VI_CLOSERS = (
    rf"(?:{_YOU} )?(?:có )?(?:còn )?(?:cần|muốn) (?:em|bên em|shop) [^?]{{0,80}} không{_AH}",
    rf"(?:{_YOU} )?(?:có )?còn (?:cần |muốn )?(?:hỏi |thắc mắc |băn khoăn )[^?]{{0,60}} không{_AH}",
    rf"(?:{_YOU} )?còn (?:gì|điều gì|chỗ nào) [^?]{{0,60}} không{_AH}",
    rf"còn (?:gì|điều gì) [^?]{{0,60}} không{_AH}",
)
_EN_CLOSERS = (
    r"(?:is there )?anything else[^?]{0,60}",
    r"(?:can|may) i (?:help|assist)[^?]{0,40}anything else",
    r"(?:would you like|do you want) me to [^?]{0,80}",
)
_CLOSER_RE = {
    "vi": re.compile(rf"(?:{'|'.join(_VI_CLOSERS)})\s*\?[^\w?]*", re.IGNORECASE),
    "en": re.compile(rf"(?:{'|'.join(_EN_CLOSERS)})\s*\?[^\w?]*", re.IGNORECASE),
}
# A choice or a quantity asks for information the bot needs.
_NEEDS_ANSWER_RE = re.compile(
    r"(?<!\w)(?:hay|hoặc|nào(?! không)|mấy|bao nhiêu|or|which|how many)(?!\w)|\d|http|`",
    re.IGNORECASE,
)
_SENTENCE_BREAK_RE = re.compile(r"(?<=[.!?…])[ \t]+|\n+")
_LIST_ITEM_RE = re.compile(r"\s*(?:[-*•|>]|\d+[.)])")


def _capitalise(text: str) -> str:
    word = text.split(maxsplit=1)[0]
    # Leave links and names such as "macOS" or "iPhone" alone.
    if word.startswith(("http", "www.")) or word[1:] != word[1:].lower():
        return text
    return text[0].upper() + text[1:]


def _drop_da(answer: str) -> str:
    match = _DA_PREFIX_RE.match(answer)
    if match is None:
        return answer
    rest = answer[match.end() :]
    words = re.findall(r"\w+", rest.lower())
    if len(words) < _MIN_WORDS or not rest[0].isalpha() or words[0] in _KEEPS_DA:
        return answer
    first_clause = re.split(r"[,.!?…\n]", rest, maxsplit=1)[0]
    if words[0] in _ANSWER_WORDS and len(first_clause.split()) < _MIN_WORDS:
        return answer
    return _capitalise(rest)


def _drop_closer(answer: str, lang: SupportLang) -> str:
    text = _TRAILING_DECORATION_RE.sub("", answer)
    breaks = list(_SENTENCE_BREAK_RE.finditer(text))
    if not breaks or text.count("```") % 2:
        return answer
    cut = breaks[-1]
    last, rest = text[cut.end() :], text[: cut.start()].rstrip()
    if (
        _LIST_ITEM_RE.match(last)
        or _NEEDS_ANSWER_RE.search(last)
        or not _CLOSER_RE[lang].fullmatch(last)
        or not re.search(r"\w", rest)
    ):
        return answer
    return rest


def polish_reply(answer: str, cues: VoiceCues, lang: SupportLang) -> str:
    """Drop a repeated "Dạ" and an unwanted generic closing question. Idempotent."""
    out = unicodedata.normalize("NFC", answer)
    if cues.no_question:
        while (shorter := _drop_closer(out, lang)) != out:
            out = shorter
    if cues.skip_da and lang == "vi":
        out = _drop_da(out)
    return out if out != unicodedata.normalize("NFC", answer) else answer
