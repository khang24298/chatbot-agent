"""Vietnamese text normalization, accent folding, chat slang expansion,
FTS5 query building, and zero-cost multi-turn contextual query expansion.

Parity with src/rag/vietnamese.ts (including commit 94bc388).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from typing import Any

VI_SLANG_MAP: dict[str, str] = {
    "ko": "không",
    "k": "không",
    "kh": "khách hàng",
    "dc": "được",
    "đc": "được",
    "bn": "bao nhiêu",
    "ib": "nhắn tin",
    "bh": "bảo hành",
    "sp": "sản phẩm",
    "cty": "công ty",
    "hd": "hóa đơn",
    "hđ": "hợp đồng",
    "ck": "chuyển khoản",
    "nt": "nhắn tin",
    "tl": "trả lời",
    "rep": "trả lời",
    "sdt": "số điện thoại",
    "sđt": "số điện thoại",
    "dt": "điện thoại",
    "đt": "điện thoại",
    "sl": "số lượng",
    "gd": "giao dịch",
    "tk": "tài khoản",
    "mk": "mật khẩu",
    "lh": "liên hệ",
    "mn": "mọi người",
    "vs": "với",
    "dk": "đăng ký",
    "đk": "đăng ký",
    "zl": "zalo",
    "fb": "facebook",
    "nv": "nhân viên",
    "tv": "tư vấn",
    "dv": "dịch vụ",
    "gt": "giới thiệu",
    "tt": "thanh toán",
    "km": "khuyến mãi",
    "gg": "giảm giá",
    "nd": "nội dung",
    "pm": "phần mềm",
    "ht": "hỗ trợ",
}

# Full English + Vietnamese raw stopwords (checked ONLY against `raw.lower()`).
# Keeps accented Vietnamese stopwords so important accented nouns like "ảnh", "mã",
# "chi" (chi phí), "tư" (tư vấn), "thẻ", "đồ"/"độ", "vé" are never stripped.
VI_EN_STOPWORDS: frozenset[str] = frozenset(
    {
        # English stopwords
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "are",
        "was",
        "can",
        "how",
        "what",
        "when",
        "where",
        "which",
        "from",
        "into",
        "does",
        "your",
        "you",
        # Vietnamese raw stopwords (accented + unambiguous pronouns/particles)
        "của",
        "cho",
        "với",
        "như",
        "là",
        "và",
        "có",
        "không",
        "được",
        "trong",
        "mình",
        "bên",
        "em",
        "anh",
        "chị",
        "ơi",
        "nhé",
        "ạ",
        "nha",
        "này",
        "cái",
        "đó",
        "kia",
        "thì",
        "mà",
        "ở",
        "từ",
        "để",
        "về",
        "khi",
        "nếu",
        "nhưng",
        "vậy",
        "thế",
        "rồi",
        "đã",
        "đang",
        "sẽ",
        "các",
        "những",
        "một",
        "nào",
        "gì",
    }
)

# Safe folded Vietnamese stopwords (checked ONLY against `folded`).
# Explicitly excludes ambiguous folded forms (`anh`, `chi`, `ma`, `tu`, `de`,
# `ve`, `da`, `do`, `the`, `co`) that collide with meaningful accented nouns.
VI_FOLDED_SAFE_STOPWORDS: frozenset[str] = frozenset(
    {
        "cua",
        "voi",
        "nhu",
        "la",
        "va",
        "khong",
        "duoc",
        "minh",
        "ben",
        "oi",
        "nhe",
        "a",
        "nay",
        "thi",
        "o",
        "neu",
        "nhung",
        "vay",
        "roi",
        "dang",
        "se",
        "cac",
        "mot",
        "nao",
        "gi",
    }
)

_DIACRITIC_RE = re.compile(r"[\u0300-\u036f]")
_D_STROKE_RE = re.compile(r"[đĐ]")
_WHITESPACE_RE = re.compile(r"\s+")
_UPPER_ASCII_RE = re.compile(r"[A-Z]")
_SLANG_TOKEN_RE = re.compile(r"(^|[^\w])(\w+)(?=$|[^\w])", re.UNICODE)
_TOKEN_RE = re.compile(r"\w+", re.UNICODE)

_ANAPHORA_RE = re.compile(
    "|".join(
        [
            r"gói\s+đó",
            r"goi\s+do",
            r"cái\s+đó",
            r"cai\s+do",
            r"bản\s+này",
            r"ban\s+nay",
            r"bản\s+đó",
            r"ban\s+do",
            r"gói\s+này",
            r"goi\s+nay",
            r"cái\s+thứ\s*\d+",
            r"cai\s+thu\s*\d+",
            r"thế\s+còn",
            r"the\s+con",
            r"vậy\s+thì",
            r"vay\s+thi",
            r"còn\s+cái",
            r"con\s+cai",
            r"\bnó\b",
            r"\bthat\s+one\b",
            r"\bthis\s+plan\b",
            r"\bwhat\s+about\b",
            r"\bhow\s+about\b",
        ]
    ),
    re.IGNORECASE | re.UNICODE,
)


def fold_vietnamese(text: str) -> str:
    """Strip Vietnamese diacritics via NFD, map đ/Đ -> d, lowercase, and collapse whitespace."""
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFD", text)
    stripped = _DIACRITIC_RE.sub("", decomposed)
    d_mapped = _D_STROKE_RE.sub("d", stripped)
    return _WHITESPACE_RE.sub(" ", d_mapped.lower()).strip()


def expand_vietnamese_slang(text: str) -> str:
    """Expand common Vietnamese chat abbreviations while preserving technical identifiers."""
    if not text:
        return ""
    normalized = unicodedata.normalize("NFC", text)

    def _replace(match: re.Match[str]) -> str:
        prefix = match.group(1)
        token = match.group(2)
        if "_" in token or (
            len(token) >= 2 and token == token.upper() and _UPPER_ASCII_RE.search(token)
        ):
            return match.group(0)
        mapped = VI_SLANG_MAP.get(token.lower())
        if not mapped:
            return match.group(0)
        return f"{prefix}{mapped}"

    return _SLANG_TOKEN_RE.sub(_replace, normalized)


def build_vietnamese_fts_query(raw_query: str) -> str:
    """Convert raw user query into a safe SQLite FTS5 MATCH OR-expression over
    accent-folded + original tokens, filtering both accented and safe folded stopwords.
    """
    normalized = unicodedata.normalize("NFC", raw_query).strip()
    if not normalized:
        return ""

    expanded = expand_vietnamese_slang(normalized)
    raw_tokens = _TOKEN_RE.findall(expanded)
    raw_kept: list[tuple[str, str]] = []
    seen_raw: set[str] = set()

    for token in raw_tokens:
        raw_lower = token.lower()
        folded = fold_vietnamese(token)
        key = folded or raw_lower
        if len(key) < 2 and not key.isdigit():
            continue
        if raw_lower in seen_raw:
            continue
        seen_raw.add(raw_lower)
        raw_kept.append((token, key))

    def _dedup_by_folded(items: list[tuple[str, str]]) -> list[tuple[str, str]]:
        seen: set[str] = set()
        out: list[tuple[str, str]] = []
        for raw, folded in items:
            if folded in seen:
                continue
            seen.add(folded)
            out.append((raw, folded))
        return out

    filtered = _dedup_by_folded(
        [
            (raw, folded)
            for raw, folded in raw_kept
            if raw.lower() not in VI_EN_STOPWORDS and folded not in VI_FOLDED_SAFE_STOPWORDS
        ]
    )
    kept = _dedup_by_folded(raw_kept)
    chosen = (filtered if filtered else kept)[:12]
    if not chosen:
        return ""

    emitted: list[str] = []
    emitted_lower: set[str] = set()

    def _push(val: str) -> None:
        key = val.lower()
        if key in emitted_lower:
            return
        emitted_lower.add(key)
        emitted.append(val)

    for raw, folded in chosen:
        if len(emitted) >= 16:
            break
        _push(raw)
        if folded != raw.lower() and len(emitted) < 16:
            _push(folded)

    return " OR ".join(f'"{t.replace(chr(34), chr(34) * 2)}"' for t in emitted)


def expand_contextual_query(
    query: str,
    *,
    history: Sequence[Any] | None = None,
    products_discussed: Sequence[str] | None = None,
) -> str:
    """Zero-cost multi-turn contextual query expander.

    When a follow-up turn is short (< 90 chars) or uses Vietnamese/English referential
    pronouns, attaches subject keywords from `products_discussed` and the most recent
    prior user turn.
    """
    clean_query = unicodedata.normalize("NFC", query).strip()
    if not clean_query:
        return ""

    hist = list(history) if history else []
    products = [p.strip() for p in (products_discussed or ()) if isinstance(p, str) and p.strip()]

    if not hist and not products:
        return clean_query

    needs_expansion = len(clean_query) < 90 or bool(_ANAPHORA_RE.search(clean_query))
    if not needs_expansion:
        return clean_query

    context_parts: list[str] = []
    if products:
        context_parts.append(" ".join(products[:3]))

    for msg in reversed(hist):
        if isinstance(msg, Mapping):
            role = str(msg.get("role") or "")
            content = str(msg.get("content") or "")
        else:
            role = str(getattr(msg, "role", "") or "")
            content = str(getattr(msg, "content", "") or "")
        if role == "user" and content.strip():
            prev_snippet = unicodedata.normalize("NFC", content).strip()[:120]
            if fold_vietnamese(prev_snippet) != fold_vietnamese(clean_query):
                context_parts.append(prev_snippet)
            break

    if not context_parts:
        return clean_query

    return f"{clean_query} ({' — '.join(context_parts)})"[:360]
