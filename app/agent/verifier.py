"""Pure code check of a drafted answer before it is sent.

It catches unsupported numbers, fake actions, fake cards, invented
"we do not offer X" statements, and unknown contacts. It does not prove an answer is right.
When a rule is unsure it stays silent, because a false alarm may block a good answer.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from itertools import combinations
from typing import Literal
from urllib.parse import urlsplit

from app.agent.handoff_guard import promises_handoff
from app.agent.prompt import _sanitize_untrusted_block
from app.llm.types import SupportLang

VerificationIssueKind = Literal[
    "unsupported_number",
    "false_action_claim",
    "fake_card_markup",
    "unsupported_negative",
    "unknown_contact",
]


@dataclass(frozen=True, slots=True)
class VerificationIssue:
    kind: VerificationIssueKind
    # Raw text from the answer. May hold contact details: log it through summarize_issues.
    detail: str


@dataclass(slots=True)
class VerificationResult:
    issues: list[VerificationIssue] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.issues


# --- Text helpers ---------------------------------------------------------------------------

_SENTENCE_BREAK_RE = re.compile(r"(?<=[!?\n])|(?<=\.)(?=\s)")
_MAX_DETAIL_CHARS = 160


def _fold_char(char: str) -> str:
    if char in "đĐ":
        return "d"
    base = unicodedata.normalize("NFD", char)[0].lower()
    return base if len(base) == 1 else char


def _fold(text: str) -> str:
    """Lowercase and drop Vietnamese diacritics, keeping one output char per input char."""
    return "".join(_fold_char(c) for c in text)


def _plain(text: str) -> str:
    """NFC text without markdown emphasis; `3x20.000` gets spaces so both numbers are readable."""
    out = unicodedata.normalize("NFC", text).replace("\u00a0", " ").replace("\u202f", " ")
    out = re.sub(r"[*`]", "", out)
    out = re.sub(r"(?<=[0-9đĐkK])\s*[xX×]\s*(?=[0-9])", " × ", out)
    return re.sub(r"(?<![^\W_])[xX×](?=[0-9])", "× ", out)


def _clip(text: str) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= _MAX_DETAIL_CHARS else flat[: _MAX_DETAIL_CHARS - 1] + "…"


def _blank(text: str, pattern: re.Pattern[str]) -> str:
    return pattern.sub(lambda m: " " * len(m.group(0)), text)


# --- Contacts -------------------------------------------------------------------------------

_URL_RE = re.compile(r"(?:https?://|www\.)[^\s<>\"'`\])|]+", re.IGNORECASE)
# A bare domain counts only with a path: "claude.ai" or "README.md" are names, not links.
_BARE_URL_RE = re.compile(
    r"(?<![\w@./-])(?:[a-z0-9-]{1,63}\.){1,8}(?:com|vn|net|org|io|me|app|dev|ai|shop|store|info|xyz|ly)"
    r"/[^\s<>\"'`\])|]+",
    re.IGNORECASE,
)
_EMAIL_RE = re.compile(
    r"(?<![a-z0-9._%+-])[a-z0-9._%+-]{1,64}@[a-z0-9-]{1,63}(?:\.[a-z0-9-]{1,63})+", re.IGNORECASE
)
_PHONE_RE = re.compile(
    r"(?<![\w.,])"
    r"(?![0-9]{1,2}[-./][0-9]{1,2}[-./][0-9]{4})"
    r"(?:(?:\+?84[\s.-]?|0)[235789](?:[\s.-]?[0-9]){8,9}|1[89]00(?:[\s.-]?[0-9]){4,6}"
    r"|\+[1-9](?:[\s.-]?[0-9]){7,14})(?![0-9])"
)
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "0.0.0.0", "example.com", "www.example.com"})


@dataclass(frozen=True, slots=True)
class _Url:
    host: str
    path: str


def _parse_url(raw: str) -> _Url | None:
    cleaned = raw.rstrip(".,;:!?…*_")
    if "://" not in cleaned:
        cleaned = f"https://{cleaned}"
    try:
        parts = urlsplit(cleaned)
        host = (parts.hostname or "").removeprefix("www.")
    except ValueError:
        return None
    return _Url(host=host, path=parts.path.rstrip("/"))


def _find_urls(text: str) -> list[str]:
    urls = _URL_RE.findall(text)
    return urls + _BARE_URL_RE.findall(_blank(text, _URL_RE))


def _phone_key(raw: str) -> str:
    digits = re.sub(r"[^0-9]", "", raw)
    return f"0{digits[2:]}" if digits.startswith("84") and len(digits) >= 11 else digits


def _without_links(text: str) -> str:
    return _blank(_blank(_blank(text, _URL_RE), _BARE_URL_RE), _EMAIL_RE)


def strip_contacts(text: str) -> str:
    """Blank links, emails and phone numbers, for text whose contact details are not trusted."""
    return _blank(_without_links(text), _PHONE_RE)


def _check_contacts(
    answer: str,
    trusted: str,
    allowed_urls: Sequence[str],
) -> list[VerificationIssue]:
    known_urls = {u for u in map(_parse_url, _find_urls(trusted)) if u is not None}
    known_hosts = {u.host for u in known_urls}
    owned = [u for u in map(_parse_url, allowed_urls) if u is not None]
    # An allowed URL without a path covers the whole site.
    owned_sites = {u.host for u in owned if not u.path}
    known_urls.update(owned)
    known_hosts.update(u.host for u in owned)
    known_emails = {e.lower().rstrip(".") for e in _EMAIL_RE.findall(trusted)}
    known_phones = {_phone_key(p) for p in _PHONE_RE.findall(_without_links(trusted))}
    trusted_lower = trusted.lower()

    def url_known(raw: str) -> bool:
        url = _parse_url(raw)
        if url is None or not url.host or re.search(r"[{}…]|\.\.\.", raw):
            return True  # A placeholder such as https://{domain}/, not a link.
        if url.host in _LOCAL_HOSTS or url in known_urls or url.host in owned_sites:
            return True
        if not url.path:
            return url.host in known_hosts
        slug = url.path.strip("/").lower()
        if url.host == "zalo.me":
            return _phone_key(slug) in known_phones
        return url.host in ("t.me", "telegram.me") and f"@{slug}" in trusted_lower

    unknown = [u for u in _find_urls(answer) if not url_known(u)]
    without_urls = _blank(_blank(answer, _URL_RE), _BARE_URL_RE)
    unknown += [
        e for e in _EMAIL_RE.findall(without_urls) if e.lower().rstrip(".") not in known_emails
    ]
    unknown += [
        p
        for p in _PHONE_RE.findall(_blank(without_urls, _EMAIL_RE))
        if _phone_key(p) not in known_phones
    ]
    return [VerificationIssue("unknown_contact", _clip(u)) for u in dict.fromkeys(unknown)]


# --- Numbers --------------------------------------------------------------------------------

_NumberKind = Literal["vnd", "usd", "percent", "hours", "months"]

_NUM = r"(?:[0-9]{1,3}(?:[.,][0-9]{3})+(?![0-9])|[0-9]{1,15}(?:[.,][0-9]{1,6})?)"
_START = r"(?<![a-z0-9.,])(?<![0-9][/:–-])"
_RANGE = rf"(?:(?P<low>{_NUM})\s*(?:-|–|—|~|den|toi|to)\s*)?"
_END = r"(?![a-z0-9])"

_SCALES: dict[str, int] = {
    "k": 1_000,
    "nghin": 1_000,
    "ngan": 1_000,
    "thousand": 1_000,
    "tr": 1_000_000,
    "trieu": 1_000_000,
    "million": 1_000_000,
    "ty": 1_000_000_000,
    "ti": 1_000_000_000,
    "billion": 1_000_000_000,
}
_SCALE = "(?P<scale>" + "|".join(sorted(_SCALES, key=len, reverse=True)) + ")"
_CURRENCY = r"(?P<cur>dong|vnd|d|₫)"

# 1tr2 = 1.200.000, 1tr250 = 1.250.000, "1 triệu 200 nghìn".
_MILLION_COMPOUND_RE = re.compile(
    rf"{_START}(?P<whole>[0-9]{{1,6}})\s*(?P<unit>trieu|tr)"
    r"(?:\s*(?P<thousands>[0-9]{1,3})\s*(?:k|nghin|ngan)|(?P<frac>[0-9]{1,3})"
    r"|\s+(?P<tail>[0-9]{1,3})(?=\s*(?:$|[,;!?)/\n]|\.(?:\s|$)|d\b|dong|vnd)))"
    rf"{_END}(?:\s*(?:dong|vnd|d|₫){_END})?"
)
_SPACED_VND_RE = re.compile(rf"{_START}(?P<num>[0-9]{{1,3}}(?:\s[0-9]{{3}})+)\s*{_CURRENCY}{_END}")
_VND_RE = re.compile(
    rf"{_START}{_RANGE}(?P<num>{_NUM})(?P<gap>\s*)"
    rf"(?:{_SCALE}{_END}(?:\s*{_CURRENCY}{_END})?|(?P<only>dong|vnd|d|₫){_END})"
)
_VND_PREFIX_RE = re.compile(rf"(?:\bvnd|₫)\s*(?P<num>{_NUM}){_END}")
_USD_RE = re.compile(
    rf"(?:\bus)?\$\s*(?P<num>{_NUM})(?P<k>k)?{_END}"
    rf"|{_START}(?P<num2>{_NUM})\s*(?:usd|us\$|\$|dollars?){_END}"
)
_PERCENT_RE = re.compile(rf"{_START}{_RANGE}(?P<num>{_NUM})\s*(?:%|phan tram|percent)")

# Unit -> (kind, factor). A month is kept apart from days because its length varies.
_DURATIONS: dict[str, tuple[_NumberKind, int]] = {
    "h": ("hours", 1),
    "gio": ("hours", 1),
    "tieng": ("hours", 1),
    "hour": ("hours", 1),
    "hours": ("hours", 1),
    "hrs": ("hours", 1),
    "ngay": ("hours", 24),
    "day": ("hours", 24),
    "days": ("hours", 24),
    "tuan": ("hours", 168),
    "week": ("hours", 168),
    "weeks": ("hours", 168),
    "thang": ("months", 1),
    "month": ("months", 1),
    "months": ("months", 1),
    "nam": ("months", 12),
    "year": ("months", 12),
    "years": ("months", 12),
}
_DURATION_RE = re.compile(
    rf"{_START}{_RANGE}(?P<num>{_NUM})[\s-]*"
    rf"(?P<unit>{'|'.join(sorted(_DURATIONS, key=len, reverse=True))}){_END}"
)
# "19 tháng 12 năm 2026" is a date, "8 giờ sáng" a clock time, "2 tiếng Anh" a language.
_NOT_DURATION_AFTER: dict[str, re.Pattern[str]] = {
    "thang": re.compile(r"\s*[0-9]{1,2}(?![0-9.,kd])"),
    "nam": re.compile(r"\s*[0-9]{4}\b"),
    "gio": re.compile(r"\s*(?:[0-9]{2}\b|sang|trua|chieu|toi)"),
    "h": re.compile(r"\s*(?:sang|trua|chieu|toi)"),
    "tieng": re.compile(r"\s*(?:anh|viet|noi|trung|nhat|han)\b"),
}
_CLOCK_BEFORE_RE = re.compile(r"\b(?:luc|at)\s*$")

# These units lose their meaning without diacritics ("ngay" = right away, "Nam" = a name), so
# accented text must spell them properly.
_ACCENTED_UNITS: dict[str, frozenset[str]] = {
    "ngay": frozenset({"ngày"}),
    "nam": frozenset({"năm"}),
    "gio": frozenset({"giờ"}),
    "tuan": frozenset({"tuần"}),
    "thang": frozenset({"tháng"}),
    "tieng": frozenset({"tiếng"}),
    "dong": frozenset({"đồng"}),
    "ngan": frozenset({"ngàn"}),
    "ty": frozenset({"tỷ", "tỉ"}),
    "ti": frozenset({"tỷ", "tỉ"}),
}
# "8k token", "2 triệu người dùng" are counts, not money.
_COUNT_NOUN_RE = re.compile(
    r"\s*(?:token|context|nguoi|user|khach|luot|dong\b(?=\s+(?:log|code|lenh))|file|tu\b|chu\b|"
    r"follow|sao\b|star|man hinh|video|download|customer|line|word|request|lan\b|anh\b|san pham)"
)
_RESOLUTION_BEFORE_RE = re.compile(r"(?:man hinh|video|phan giai|\banh|screen|monitor)\s*$")
_YEARLY_RE = re.compile(r"\bnam\b|\byear|\bannual|\b12\s*(?:thang|months?)\b")
_DONG_WORD_RE = re.compile(r"\s+(?:nghiep|thoi|bo|doi|y|ho|hanh|loat)\b")

_NUMBER_WORDS: dict[str, int] = {
    "mot": 1, "hai": 2, "ba": 3, "bon": 4, "nam": 5, "sau": 6, "bay": 7, "tam": 8, "chin": 9,
    "muoi": 10, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "twelve": 12,
}  # fmt: skip
_COUNTED = (
    r"(?:may|thiet bi|nguoi|ban\b|nhan vien|tai khoan|laptop|pc\b|goi|license|cai|chiec|bo\b|"
    r"devices?|machines?|seats?|people|computers?|users?|licenses?|units?|ngay|gio|tieng|tuan|"
    r"thang|nam|hours?|days?|weeks?|months?|years?)"
)
_WORD_QUANTITY_RE = re.compile(rf"\b({'|'.join(_NUMBER_WORDS)})(?=\s+{_COUNTED})")
_DIGIT_QUANTITY_RE = re.compile(rf"{_START}([0-9]{{1,5}})(?=\s*{_COUNTED})")
_FACTOR_RE = re.compile(r"×\s*([0-9]{1,5})(?![0-9.,kd])|(?<![0-9.,])([0-9]{1,5})\s*×")
_PLAIN_INT_RE = re.compile(rf"{_START}([0-9]{{1,5}})(?![0-9a-z%]|[.,][0-9])")
_BARE_NUMBER_RE = re.compile(rf"(?<![0-9.,]){_NUM}")
_PRICE_FIELD_RE = re.compile(
    rf"(?:price|gia|amount|cost|fee|total)[a-z_]*[\"']?\s*[:=]\s*[\"']?(?P<num>{_NUM})"
    r"(?![0-9]|\s*(?:\$|usd|k\b|tr))"
)

_COMMITMENT_RE = re.compile(
    r"bao hanh|hoan (?:tien|phi|lai)|doi tra|giam|boi thuong|den bu|cam ket|dam bao|bao dam|"
    r"warrant|refund|guarantee|discount|compensat|\boff\b"
)
_NEGATED_RE = re.compile(r"\b(?:khong|chua|not|never|cannot|no)\b|n't\b")
_MAX_PRICES_FOR_FREE_PAIRS = 12


@dataclass(frozen=True, slots=True)
class _Number:
    kind: _NumberKind
    values: frozenset[float]  # Several when the separator is ambiguous ("1.250 triệu").
    start: int
    end: int


def _read_number(raw: str, *, ambiguous: bool = False) -> list[float]:
    """Dots and commas in groups of three are thousands; `ambiguous` also allows a decimal."""
    grouped = re.fullmatch(r"[0-9]{1,3}(?:[.,][0-9]{3})+", raw) is not None
    out: list[float] = []
    if grouped:
        out.append(float(re.sub(r"[.,]", "", raw)))
    if not grouped or (ambiguous and len(re.findall(r"[.,]", raw)) == 1):
        out.append(float(raw.replace(",", ".")))
    return out


def _scaled(raw: str, factor: float) -> frozenset[float]:
    return frozenset(round(v * factor, 4) for v in _read_number(raw, ambiguous=factor >= 1_000))


def _is_accented(text: str) -> bool:
    return any(ord(c) > 127 and c.isalpha() and _fold_char(c) != c.lower() for c in text)


def _extract_numbers(text: str, *, strict_accents: bool) -> list[_Number]:
    """Read money, percentages, and durations from `_plain` text.

    Trusted and customer text is read leniently: a unit typed without diacritics still counts.
    """
    folded = _fold(text)
    strict = strict_accents and _is_accented(text)
    found: list[_Number] = []

    def spelled(match: re.Match[str], group: str) -> bool:
        unit = match.group(group)
        allowed = _ACCENTED_UNITS.get(unit or "")
        written = text[match.start(group) : match.end(group)].lower() if unit else ""
        return allowed is None or written in allowed or (not strict and written.isascii())

    def add(kind: _NumberKind, values: Iterable[float], match: re.Match[str]) -> None:
        found.append(_Number(kind, frozenset(values), match.start(), match.end()))

    def consume(pattern: re.Pattern[str], source: str) -> tuple[list[re.Match[str]], str]:
        return list(pattern.finditer(source)), _blank(source, pattern)

    compounds, folded = consume(_MILLION_COMPOUND_RE, folded)
    for m in compounds:
        rest = 0
        if m.group("thousands"):
            rest = int(m.group("thousands")) * 1_000
        else:
            digits = m.group("frac") or m.group("tail")
            rest = int(digits) * 10 ** (6 - len(digits))
        add("vnd", [int(m.group("whole")) * 1_000_000 + rest], m)

    spaced, folded = consume(_SPACED_VND_RE, folded)
    for m in spaced:
        add("vnd", [float(re.sub(r"\s", "", m.group("num")))], m)

    for m in _VND_RE.finditer(folded):
        scale, currency, only = m.group("scale"), m.group("cur"), m.group("only")
        after = folded[m.end() :]
        if (only or currency) == "dong" and _DONG_WORD_RE.match(after):
            continue
        low = m.group("low")
        if scale:
            if not spelled(m, "scale") or (not currency and _COUNT_NOUN_RE.match(after)):
                continue
            if scale in ("k", "tr") and m.group("gap") and not currency:
                continue  # "2 k" is usually the teencode "2 không".
            if scale == "k" and _RESOLUTION_BEFORE_RE.search(folded[: m.start()]):
                continue
            add("vnd", _scaled(m.group("num"), _SCALES[scale]), m)
            if low:
                as_written = [v for v in _read_number(low) if v >= 1_000]
                add("vnd", _scaled(low, _SCALES[scale]) | frozenset(as_written), m)
            continue
        if not spelled(m, "only"):
            continue
        values = _scaled(m.group("num"), 1)
        # "3D" is not three dong.
        if only == "d" and text[m.start("only")] in "dD" and max(values) < 1_000:
            continue
        add("vnd", values, m)
        if low and max(_read_number(low)) >= 1_000:
            add("vnd", _scaled(low, 1), m)

    for m in _VND_PREFIX_RE.finditer(folded):
        add("vnd", _scaled(m.group("num"), 1), m)
    for m in _USD_RE.finditer(folded):
        add("usd", _scaled(m.group("num") or m.group("num2"), 1_000 if m.group("k") else 1), m)
    for m in _PERCENT_RE.finditer(folded):
        for raw in filter(None, (m.group("low"), m.group("num"))):
            add("percent", _scaled(raw, 1), m)

    for m in _DURATION_RE.finditer(folded):
        unit = m.group("unit")
        not_after = _NOT_DURATION_AFTER.get(unit)
        if not spelled(m, "unit") or (not_after and not_after.match(folded, m.end())):
            continue
        if unit in ("h", "gio") and _CLOCK_BEFORE_RE.search(folded[: m.start()]):
            continue
        kind, factor = _DURATIONS[unit]
        for raw in filter(None, (m.group("low"), m.group("num"))):
            add(kind, _scaled(raw, factor), m)
    return found


def _spell_digits(text: str) -> str:
    """Prepare source text: "ba ngày" becomes "3 ngày". Never used on the answer itself."""
    plain = _plain(_without_links(text).replace("\\n", " ").replace("\\t", " "))
    out: list[str] = []
    position = 0
    for match in _WORD_QUANTITY_RE.finditer(_fold(plain)):
        out += [plain[position : match.start()], str(_NUMBER_WORDS[match.group(1)])]
        position = match.end()
    return "".join([*out, plain[position:]])


@dataclass(slots=True)
class _Supported:
    values: dict[_NumberKind, set[float]]
    prices: dict[_NumberKind, set[float]]
    quantities: set[int]
    months: set[int]


def _collect_supported(evidence: str, user: str, answer: str) -> _Supported:
    values: dict[_NumberKind, set[float]] = {
        "vnd": set(), "usd": set(), "percent": set(), "hours": set(), "months": set()
    }  # fmt: skip
    prices: dict[_NumberKind, set[float]] = {"vnd": set(), "usd": set()}
    for number in _extract_numbers(evidence, strict_accents=False):
        values[number.kind].update(number.values)
        if number.kind in prices:
            prices[number.kind].update(number.values)
    for m in _PRICE_FIELD_RE.finditer(_fold(evidence)):
        prices["vnd"].update(_scaled(m.group("num"), 1))

    user_numbers = _extract_numbers(user, strict_accents=False)
    for number in user_numbers:
        values[number.kind].update(number.values)
    for text in (evidence, user):
        for raw in _BARE_NUMBER_RE.findall(text):
            values["vnd"].update(v for v in _read_number(raw) if v >= 1_000)
    if 0.0 in values["vnd"] | values["usd"]:
        values["vnd"].add(0.0)
        values["usd"].add(0.0)

    # A month is close enough to 30 days for "30 ngày" and "1 tháng" to support each other.
    values["hours"].update({m * 720 for m in values["months"]})
    values["months"].update({h / 720 for h in values["hours"] if h % 720 == 0})

    quantities = {1} | {int(q) for q in _PLAIN_INT_RE.findall(_fold(user))}
    quantities.update(int(q) for q in _DIGIT_QUANTITY_RE.findall(_fold(user)))
    # The answer may count what the customer listed ("PC, laptop và máy công ty" = 3 máy).
    quantities.update(int(q) for q in _DIGIT_QUANTITY_RE.findall(answer))
    quantities.update(int(a or b) for a, b in _FACTOR_RE.findall(answer))
    quantities.discard(0)
    # Prices may be one-off, so multiply by 12 only when a year is being discussed.
    months = {1, 12} if _YEARLY_RE.search(f"{_fold(user)}\n{answer}") else {1}
    for number in user_numbers:
        if number.kind == "months":
            months.update(int(v) for v in number.values if v >= 1 and v == int(v))
    return _Supported(values=values, prices=prices, quantities=quantities, months=months)


def _is_computed_total(
    amount: float,
    kind: _NumberKind,
    supported: _Supported,
    stated: set[float],
) -> bool:
    """quantity x unit price (x months), optionally plus a second such line, or a sum of lines."""
    prices = {p for p in supported.prices.get(kind, set()) if p > 0}
    lines = {
        round(price * quantity * months, 4): price
        for price in prices
        for quantity in supported.quantities
        for months in supported.months
    }
    if amount in lines:
        return True
    # With a large price list almost any sum can be built, so only use lines the answer shows.
    if len(prices) > _MAX_PRICES_FOR_FREE_PAIRS:
        lines = {total: p for total, p in lines.items() if total in stated or p in stated}
    if any(lines.get(round(amount - total, 4), price) != price for total, price in lines.items()):
        return True
    shown = sorted(v for v in stated if v > 0 and (v in lines or v in supported.values[kind]))[:8]
    return any(
        round(sum(group), 4) == amount
        for size in range(2, len(shown) + 1)
        for group in combinations(shown, size)
    )


def _sentence_around(text: str, start: int, end: int) -> str:
    left = max(text.rfind(mark, 0, start) for mark in ("\n", ". ", "! ", "? "))
    stops = [i for i in (text.find(mark, end) for mark in ("\n", ". ", "! ", "? ")) if i >= 0]
    return text[left + 1 : min(stops, default=len(text))]


def _check_numbers(answer: str, evidence: str, user: str) -> list[VerificationIssue]:
    text = _plain(_blank(_without_links(answer), _PHONE_RE))
    folded = _fold(text)
    numbers = _extract_numbers(text, strict_accents=True)
    if not numbers:
        return []
    supported = _collect_supported(_spell_digits(evidence), _spell_digits(user), folded)
    stated = {v for n in numbers if n.kind in ("vnd", "usd") for v in n.values}

    issues: list[VerificationIssue] = []
    for number in numbers:
        if number.values & supported.values[number.kind]:
            continue
        sentence = _sentence_around(folded, number.start, number.end)
        if number.kind in ("vnd", "usd"):
            others = stated - number.values
            if any(_is_computed_total(v, number.kind, supported, others) for v in number.values):
                continue
        elif number.kind == "months" and number.values <= {1.0, 12.0}:
            # "20.000đ/1 tháng", "240.000đ cho 12 tháng" only name the billing period.
            has_price = any(
                n.kind in ("vnd", "usd") and _same_line(folded, n, number) for n in numbers
            )
            if has_price and not _COMMITMENT_RE.search(sentence):
                continue
        elif (
            number.kind == "percent"
            and 100.0 in number.values
            and (_NEGATED_RE.search(sentence) or not _COMMITMENT_RE.search(sentence))
        ):
            continue  # "đúng 100%", "không hứa 100%" are figures of speech.
        issues.append(
            VerificationIssue("unsupported_number", _clip(text[number.start : number.end]))
        )
    return list(dict.fromkeys(issues))


def _same_line(text: str, a: _Number, b: _Number) -> bool:
    low, high = sorted((a.start, b.start))
    return "\n" not in text[low:high]


# --- Categorical negatives about commercial terms -------------------------------------------

_NEGATIVE_TOPICS: dict[str, str] = {
    "vat": r"hoa don|\bvat\b|hddt|chung tu|invoices?",
    "sla": r"\bsla\b",
    "contract": r"hop dong(?! (?:sla|bao hanh))|\bcontracts?\b",
    "warranty": r"bao hanh|\bwarrant(?:y|ies)\b",
    "refund": r"hoan (?:lai )?(?:tien|phi)|\brefunds?\b|money[- ]back",
}

# Not knowing is always fine to say: "chưa có thông tin về VAT".
_UNCERTAIN = (
    r"(?!\s+(?:(?:san|du|duoc|bat ky|any|confirmed|specific|enough|the)\s+){0,2}"
    r"(?:thong tin|du lieu|tai lieu|cau tra loi|can cu|co so|xac nhan|nghia|van de|"
    r"information|info|details?|data|confirmation|confirmed|an answer))"
)
_NEG_VI = (
    r"\b(?:khong|chua)(?:\s+(?:he|the|con|duoc|tung|dang|kem|truc tiep)){0,2}\s+"
    r"(?:co|ho tro|cung cap|xuat|ap dung|nhan|ky|lam|ban hanh)\b"
)
_NEG_EN = (
    r"(?:\b(?:do|does|can|could)\s*(?:not|n't)|\bcannot|\bcan't)\s+(?:(?:currently|yet|directly)\s+)?"
    r"(?:have|offer|provide|support|issue|give|accept|include)\b"
    r"|\b(?:there(?:'s| is| are)|has|have|with)\s+(?:currently\s+)?no\b|(?<![a-z] )\bno\b"
)
_NEGATIVE = rf"(?:{_NEG_VI}|{_NEG_EN}){_UNCERTAIN}"
_POLICY_GAP_RE = re.compile(
    r"^\W*(?:(?:san|cac|bat ky|any|a|an)\s+)*(?:chinh sach|quy dinh|policy)"
)
_TURN_RE = re.compile(r"\b(?:nhung|tuy nhien|but|however)\b|[;.]")
_LIST_JOIN_RE = re.compile(r"\b(?:hay|hoac|cung nhu|lan|va|or|nor|and)\b[^,]{0,20}$")
# Words that may follow a negative whose object was named earlier ("Về VAT thì bên em chưa có ạ").
_LIGHT_TAIL_RE = re.compile(
    r"^(?:\s*(?:duoc|san|cac|chinh sach|quy dinh|cong bo|chinh thuc|nay|do|phan|muc|khoan|viec|"
    r"dich vu|loai|hien tai|luc nay|a|nhe|nha|dau|roi|anh|chi|anh/chi|ban|minh|em|cho|khach|it|"
    r"them|that|those|this|yet|at the moment|currently)\b)*\s*(?:[,.;:!?)—–-]|$|cung nhu|nen|nhung)"
)
_TOPIC_UNAVAILABLE_EN = (
    r"[^.;!?\n]{0,30}\b(?:is|are)(?:\s+not|n't)\s+(?:currently\s+|yet\s+)?"
    r"(?:available|offered|supported|provided|possible|included)\b"
    r"|[^.;!?\n]{0,30}\b(?:is|are)\s+(?:currently\s+)?unavailable\b"
)
_DOUBT_BEFORE_RE = re.compile(r"\b(?:neu|if|whether|khong phai(?: la)?|not that)\b[^,.;]*$")
# Rules addressed to the bot quote the forbidden wording; they do not state a fact.
_INSTRUCTION_RE = re.compile(
    r"khong khang dinh|dung (?:noi|khang dinh)|khong (?:duoc )?noi|not confirmed|"
    r"chua (?:duoc )?xac nhan|(?:do not|don't|never) (?:say|claim|state|tell)"
)
# "Tư vấn viên không có quyền giảm giá, hoàn tiền": enough to tell the customer it is not offered.
_NO_AUTHORITY_RE = re.compile(
    r"\b(?:khong co quyen|khong duoc phep|cannot (?:grant|give|offer)|no authority to)\b(?P<rest>.*)"
)
_BARE_NO_RE = re.compile(rf"^\W*(?:da\s+)?(?:khong|chua|no|not yet)\b(?:\s+co\b)?{_UNCERTAIN}")
_NEGATIVE_RE = re.compile(_NEGATIVE)


def _denied_topics(sentence: str) -> set[str]:
    """Topics that one folded sentence says are not available."""
    denied: set[str] = set()
    if not _mentioned_topics(sentence):
        return denied
    for topic, words in _NEGATIVE_TOPICS.items():
        topic_re = re.compile(words)
        mentions = list(topic_re.finditer(sentence))
        if not mentions:
            continue
        if re.search(rf"\b(?:khong|chua)\s+(?:duoc\s+)?(?:{words})", sentence) or any(
            re.match(_TOPIC_UNAVAILABLE_EN, sentence[m.end() :]) for m in mentions
        ):
            denied.add(topic)
            continue
        for neg in _NEGATIVE_RE.finditer(sentence):
            if _DOUBT_BEFORE_RE.search(sentence[: neg.start()]):
                continue
            if any(_negates(sentence, neg, mention) for mention in mentions):
                denied.add(topic)
                break
    return denied


def _negates(sentence: str, neg: re.Match[str], topic: re.Match[str]) -> bool:
    if topic.start() >= neg.end():
        gap = sentence[neg.end() : topic.start()]
        if _TURN_RE.search(gap):
            return False
        if _POLICY_GAP_RE.search(gap):
            return len(gap) <= 120
        if "," in gap and not _LIST_JOIN_RE.search(gap):
            return False
        return len(gap.split()) <= 4 or (len(gap) <= 60 and bool(_LIST_JOIN_RE.search(gap)))
    if topic.end() <= neg.start():
        between = sentence[topic.end() : neg.start()]
        return (
            len(between) <= 100
            and not _TURN_RE.search(between)
            and bool(_LIGHT_TAIL_RE.match(sentence[neg.end() :]))
        )
    return True


def _sentences(text: str) -> list[str]:
    return [s for s in _SENTENCE_BREAK_RE.split(text) if s and s.strip()]


def _mentioned_topics(text: str) -> set[str]:
    return {topic for topic, words in _NEGATIVE_TOPICS.items() if re.search(words, text)}


def _evidence_denied_topics(evidence: str) -> set[str]:
    denied: set[str] = set()
    previous = ""
    for sentence in _sentences(_fold(_plain(evidence)).replace("\\n", "\n")):
        if not _INSTRUCTION_RE.search(sentence):
            denied |= _denied_topics(sentence)
            if authority := _NO_AUTHORITY_RE.search(sentence):
                denied |= _mentioned_topics(authority.group("rest"))
            # "Có xuất hóa đơn VAT không? Chưa có ạ."
            asked = previous.rstrip().endswith("?") or previous.lstrip().startswith("#")
            if asked and _BARE_NO_RE.match(sentence):
                denied |= _mentioned_topics(previous)
        previous = sentence
    return denied


def _check_negatives(answer: str, evidence: str) -> list[VerificationIssue]:
    supported: set[str] | None = None
    issues: list[VerificationIssue] = []
    for sentence in _sentences(_plain(answer)):
        folded = _fold(sentence)
        if folded.rstrip().endswith("?"):
            continue
        denied = _denied_topics(folded)
        if not denied:
            continue
        if supported is None:
            supported = _evidence_denied_topics(evidence)
        if denied - supported:
            issues.append(VerificationIssue("unsupported_negative", _clip(sentence)))
    return issues


# --- Typed contact cards --------------------------------------------------------------------

_CARD_TITLE_RE = re.compile(
    r"^(?:phieu|the)\s+(?:thong tin\s+|yeu cau\s+)?(?:ket noi|lien he|ho tro|dat mua|dat hang|yeu cau)"
    r"|\b(?:contact|handoff|order|support|connection)\s+card$"
)
_FIELD_LINE_RE = re.compile(r"^[\s>|*•-]*[^:|\n]{2,40}(?::|\|)\s*\S")
_HANDLE_RE = re.compile(r"(?<![\w.])@[a-z0-9_]{4,}", re.IGNORECASE)
_CARD_BODY_LINES = 8


def _check_card_markup(answer: str) -> list[VerificationIssue]:
    lines = [line for line in unicodedata.normalize("NFC", answer).splitlines() if line.strip()]
    for index, line in enumerate(lines):
        title = re.sub(r"^[\W_]+|[\W_]+$", "", _fold(line))
        # A sentence that mentions a card is not a card title.
        if len(title) > 80 or line.rstrip(" *").endswith((".", "!", "?")):
            continue
        if not _CARD_TITLE_RE.search(title):
            continue
        body = lines[index + 1 : index + 1 + _CARD_BODY_LINES]
        fields = [b for b in body if _FIELD_LINE_RE.match(b)]
        block = "\n".join(fields)
        has_contact = any(p.search(block) for p in (_PHONE_RE, _EMAIL_RE, _URL_RE, _HANDLE_RE))
        if len(fields) >= 2 and has_contact:
            return [VerificationIssue("fake_card_markup", _clip(line))]
    return []


# --- Public API -----------------------------------------------------------------------------


def verify_answer(
    answer: str,
    *,
    lang: SupportLang,
    evidence: Sequence[str],
    user_texts: Sequence[str],
    handoff_card_created: bool,
    allowed_contacts: Sequence[str],
    allowed_urls: Sequence[str] = (),
) -> VerificationResult:
    """Check a drafted answer against trusted source text and what the customer wrote."""
    if not answer.strip():
        return VerificationResult()
    evidence_text = "\n".join(evidence)
    user_text = "\n".join(user_texts)
    issues = _check_numbers(answer, evidence_text, user_text)
    if not handoff_card_created and promises_handoff(answer, lang):
        issues.append(VerificationIssue("false_action_claim", "handoff"))
    issues += _check_card_markup(answer)
    issues += _check_negatives(answer, evidence_text)
    issues += _check_contacts(
        answer, "\n".join([evidence_text, user_text, *allowed_contacts]), allowed_urls
    )
    return VerificationResult(issues=issues)


_REPAIR_VI: dict[VerificationIssueKind, str] = {
    "unsupported_number": "Các con số này không có trong nguồn: {d}. Bỏ đi hoặc thay bằng số đúng trong nguồn; thiếu nguồn thì nói cần người phụ trách xác nhận.",
    "false_action_claim": "Chưa có phiếu liên hệ nào được tạo. Đừng nói đã gửi, đã tạo hay đã chuyển; chỉ mời khách liên hệ.",
    "fake_card_markup": "Đừng tự gõ phiếu liên hệ trong câu trả lời. Xóa phần phiếu, nói bằng câu văn bình thường.",
    "unsupported_negative": "Nguồn không nói là không có: {d}. Đổi thành chưa có thông tin, cần người phụ trách xác nhận.",
    "unknown_contact": "Link, số điện thoại hoặc email không có trong nguồn: {d}. Xóa đi, chỉ dùng kênh liên hệ chính thức.",
}
_REPAIR_EN: dict[VerificationIssueKind, str] = {
    "unsupported_number": "These figures are not in the sources: {d}. Remove them or use the figure from the sources; if there is none, say the person in charge must confirm.",
    "false_action_claim": "No contact card was created. Do not say you sent, created, or forwarded anything; only invite the customer to get in touch.",
    "fake_card_markup": "Do not type a contact card in the reply. Remove it and use normal sentences.",
    "unsupported_negative": "The sources do not say this is unavailable: {d}. Say you have no information yet and the person in charge must confirm.",
    "unknown_contact": "Link, phone, or email not in the sources: {d}. Remove it and use only the official contacts.",
}
_MAX_DETAILS_PER_KIND = 5


def _group_details(issues: Sequence[VerificationIssue]) -> dict[VerificationIssueKind, list[str]]:
    grouped: dict[VerificationIssueKind, list[str]] = {}
    for issue in issues:
        grouped.setdefault(issue.kind, []).append(issue.detail)
    return grouped


def build_repair_instruction(issues: Sequence[VerificationIssue], lang: SupportLang) -> str:
    """Tell the model what to fix in its draft. Empty when there is nothing to fix."""
    if not issues:
        return ""
    vi = lang == "vi"
    templates = _REPAIR_VI if vi else _REPAIR_EN
    lines = [
        "Bản nháp vừa rồi có lỗi. Viết lại câu trả lời, giữ các ý đúng và sửa:"
        if vi
        else "Your draft has problems. Rewrite the answer, keep what is correct, and fix:"
    ]
    for kind, details in _group_details(issues).items():
        quoted = "; ".join(f'"{d}"' for d in details[:_MAX_DETAILS_PER_KIND])
        lines.append("- " + templates[kind].format(d=_sanitize_untrusted_block(quoted)))
    lines.append(
        "Không thêm thông tin mới ngoài nguồn. Không nhắc đến bản nháp hay việc kiểm tra."
        if vi
        else "Add no facts beyond the sources. Do not mention the draft or this check."
    )
    return "\n".join(lines)


_LONG_DIGITS_RE = re.compile(r"\+?[0-9](?:[\s.-]?[0-9]){7,}")


def _mask(text: str) -> str:
    # URLs lose query and fragment, which may carry keys.
    out = re.sub(r"[?#]\S+", "", text) if _find_urls(text) else text
    out = _EMAIL_RE.sub("[email]", out)

    def mask_digits(match: re.Match[str]) -> str:
        raw = match.group(0)
        # "1.200.000" is an amount, not a phone number.
        if re.fullmatch(r"[0-9]{1,3}(?:[.,][0-9]{3})+", raw):
            return raw
        return f"***{re.sub(r'[^0-9]', '', raw)[-3:]}"

    return _LONG_DIGITS_RE.sub(mask_digits, out)


def summarize_issues(issues: Sequence[VerificationIssue]) -> str:
    """One log line with phone numbers and emails masked."""
    return "; ".join(
        f"{kind}({len(details)}): "
        + " | ".join(" ".join(_mask(d).split())[:80] for d in details[:_MAX_DETAILS_PER_KIND])
        for kind, details in _group_details(issues).items()
    )
