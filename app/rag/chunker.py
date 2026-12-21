"""Heading-aware Markdown chunker & metadata parser (parity with src/rag/chunker.ts)."""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass
from typing import Literal

KbLang = Literal["vi", "en", "bilingual"]
KbCategory = Literal[
    "pricing",
    "install",
    "troubleshooting",
    "security",
    "benchmark",
    "faq",
    "general",
]

DEFAULT_CHUNK_TARGET_TOKENS = 420
DEFAULT_CHUNK_MIN_TOKENS = 350
DEFAULT_CHUNK_MAX_TOKENS = 500
DEFAULT_CHUNK_OVERLAP_TOKENS = 60

VALID_LANGS: frozenset[str] = frozenset({"vi", "en", "bilingual"})
VALID_CATEGORIES: frozenset[str] = frozenset(
    {"pricing", "install", "troubleshooting", "security", "benchmark", "faq", "general"}
)

_FRONTMATTER_RE = re.compile(r"^---\n([\s\S]*?)\n---(?:\n|$)")
_KV_LINE_RE = re.compile(r"^\s*([a-zA-Z_-]+)\s*:\s*(.+?)\s*$")
_TOP_META_KEY_RE = re.compile(r"^\s*(lang|language|category|cat|title)\s*:", re.IGNORECASE)
_H1_RE = re.compile(r"^#\s+(.+?)\s*$", re.MULTILINE)
_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
_HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


@dataclass(slots=True)
class KbMetadata:
    lang: KbLang
    category: KbCategory
    body: str
    title: str | None = None


@dataclass(slots=True)
class FilenameMetadata:
    doc_id: str
    lang: KbLang | None = None
    category: KbCategory | None = None


@dataclass(slots=True)
class ChunkOptions:
    target_tokens: int = DEFAULT_CHUNK_TARGET_TOKENS
    min_tokens: int = DEFAULT_CHUNK_MIN_TOKENS
    max_tokens: int = DEFAULT_CHUNK_MAX_TOKENS
    overlap_tokens: int = DEFAULT_CHUNK_OVERLAP_TOKENS
    kb_version: str = "pending"


@dataclass(slots=True)
class KbChunk:
    id: str
    source_id: str
    doc_id: str
    chunk_index: int
    lang: KbLang
    category: KbCategory
    title: str
    content: str
    content_hash: str
    token_count: int
    kb_version: str


@dataclass(slots=True)
class ChunkDocumentResult:
    metadata: KbMetadata
    doc_hash: str
    chunks: list[KbChunk]


def sha256_hex(text: str) -> str:
    """Compute deterministic lowercase SHA-256 hex digest of UTF-8 text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def estimate_tokens(text: str) -> int:
    """Lightweight token estimator tuned for mixed Vietnamese/English Markdown."""
    trimmed = text.strip()
    if not trimmed:
        return 0

    words = trimmed.split()
    non_ascii_chars = sum(1 for ch in trimmed if ord(ch) > 127)

    char_estimate = math.ceil(len(trimmed) / 4)
    non_ascii_ratio = non_ascii_chars / max(1, len(trimmed))
    word_multiplier = 1.4 if non_ascii_ratio > 0.08 else 1.3
    word_estimate = math.ceil(len(words) * word_multiplier)

    # Match JS Math.round((a + b) / 2) for positive integers
    return max(1, (char_estimate + word_estimate + 1) // 2)


def _strip_quotes(raw: str) -> str:
    val = raw.strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
        return val[1:-1]
    return val.strip("'\"")


def _normalize_lang(raw: str | None) -> KbLang | None:
    if not raw:
        return None
    value = _strip_quotes(raw).lower()
    if value in ("vi", "vn", "vietnamese"):
        return "vi"
    if value in ("en", "eng", "english"):
        return "en"
    if value in ("bilingual", "both", "vi-en", "en-vi"):
        return "bilingual"
    if value in VALID_LANGS:
        return value  # type: ignore[return-value]
    return None


def _normalize_category(raw: str | None) -> KbCategory | None:
    if not raw:
        return None
    value = _strip_quotes(raw).lower()
    if value in VALID_CATEGORIES:
        return value  # type: ignore[return-value]
    if any(k in value for k in ("price", "pricing", "plan", "gia")):
        return "pricing"
    if any(k in value for k in ("trouble", "debug", "error", "fix")):
        return "troubleshooting"
    if any(k in value for k in ("install", "setup", "guide", "cai")):
        return "install"
    if any(k in value for k in ("secur", "privacy", "policy", "complian", "safe")):
        return "security"
    if any(k in value for k in ("bench", "perf", "speed", "compare")):
        return "benchmark"
    if any(k in value for k in ("faq", "qa", "q&a")):
        return "faq"
    return None


def parse_metadata_from_filename(filename: str) -> FilenameMetadata:
    """Infer language, category, and doc_id slug from a filename."""
    base = filename.replace("\\", "/").split("/")[-1]
    base = re.sub(r"\.(md|markdown|txt)$", "", base, flags=re.IGNORECASE)
    lower = base.lower()
    tokens = [t for t in _NON_ALNUM_RE.split(lower) if t]
    token_set = set(tokens)

    lang: KbLang | None = None
    if "bilingual" in token_set or ("vi" in token_set and "en" in token_set):
        lang = "bilingual"
    elif "vi" in token_set or "vn" in token_set:
        lang = "vi"
    elif "en" in token_set:
        lang = "en"

    category: KbCategory | None = None
    if token_set & {"pricing", "price", "plans", "plan"}:
        category = "pricing"
    elif token_set & {"troubleshooting", "troubleshoot", "debug", "errors"}:
        category = "troubleshooting"
    elif token_set & {"install", "setup", "quickstart"}:
        category = "install"
    elif token_set & {"security", "privacy", "compliance", "safety"}:
        category = "security"
    elif token_set & {"benchmark", "benchmarks", "perf"}:
        category = "benchmark"
    elif token_set & {"faq", "qa"}:
        category = "faq"
    elif token_set & {"product", "truth", "overview"}:
        category = "general"

    slug = _NON_ALNUM_RE.sub("-", lower).strip("-") or "doc"
    return FilenameMetadata(doc_id=slug, lang=lang, category=category)


def _parse_kv_lines(lines: list[str]) -> tuple[KbLang | None, KbCategory | None, str | None]:
    lang: KbLang | None = None
    category: KbCategory | None = None
    title: str | None = None

    for line in lines:
        match = _KV_LINE_RE.match(line)
        if not match:
            continue
        key = match.group(1).lower()
        val = _strip_quotes(match.group(2))
        if key in ("lang", "language"):
            lang = _normalize_lang(val) or lang
        elif key in ("category", "cat"):
            category = _normalize_category(val) or category
        elif key == "title" and val:
            title = val

    return lang, category, title


def parse_document_metadata(raw_content: str, filename: str) -> KbMetadata:
    """Parse YAML frontmatter, top-of-doc Google Docs metadata lines, and filename conventions."""
    from_file = parse_metadata_from_filename(filename)
    normalized = raw_content.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")

    body = normalized
    fm_lang: KbLang | None = None
    fm_cat: KbCategory | None = None
    fm_title: str | None = None

    fm_match = _FRONTMATTER_RE.match(normalized)
    if fm_match:
        fm_lang, fm_cat, fm_title = _parse_kv_lines(fm_match.group(1).split("\n"))
        body = normalized[fm_match.end() :]
    else:
        lines = normalized.split("\n")
        header_lines: list[str] = []
        consume_until = 0
        saw_meta = False
        for idx in range(min(len(lines), 6)):
            line = lines[idx]
            if not line.strip():
                if saw_meta:
                    consume_until = idx + 1
                    break
                continue
            if _TOP_META_KEY_RE.match(line):
                header_lines.append(line)
                saw_meta = True
                consume_until = idx + 1
            else:
                break
        if saw_meta:
            fm_lang, fm_cat, fm_title = _parse_kv_lines(header_lines)
            body = "\n".join(lines[consume_until:])

    title = fm_title
    if not title:
        h1_match = _H1_RE.search(body)
        if h1_match:
            title = h1_match.group(1).strip()

    return KbMetadata(
        title=title,
        lang=fm_lang or from_file.lang or "bilingual",
        category=fm_cat or from_file.category or "general",
        body=body.strip(),
    )


def _split_by_headings(markdown: str, fallback_title: str) -> list[tuple[str, str]]:
    lines = markdown.split("\n")
    sections: list[tuple[str, str]] = []
    heading_stack: list[tuple[int, str]] = []
    buf: list[str] = []
    in_fence = False
    fence_marker = ""

    def current_heading_path() -> str:
        if not heading_stack:
            return fallback_title
        return " > ".join(text for _, text in heading_stack)

    def flush() -> None:
        text = "\n".join(buf).strip()
        if text:
            sections.append((current_heading_path(), text))
        buf.clear()

    for line in lines:
        fence_match = _FENCE_RE.match(line)
        if fence_match:
            marker = fence_match.group(1)[0]
            if not in_fence:
                in_fence = True
                fence_marker = marker
            elif marker == fence_marker:
                in_fence = False
                fence_marker = ""
            buf.append(line)
            continue

        if not in_fence:
            heading_match = _HEADING_RE.match(line)
            if heading_match:
                flush()
                level = len(heading_match.group(1))
                text = re.sub(r"\s+#+$", "", heading_match.group(2)).strip()
                while heading_stack and heading_stack[-1][0] >= level:
                    heading_stack.pop()
                heading_stack.append((level, text))
                buf.append(line)
                continue

        buf.append(line)

    flush()
    return sections


def _split_into_blocks(text: str) -> list[str]:
    lines = text.split("\n")
    blocks: list[str] = []
    current: list[str] = []
    in_fence = False
    fence_marker = ""

    def flush() -> None:
        joined = "\n".join(current).strip()
        if joined:
            blocks.append(joined)
        current.clear()

    for line in lines:
        fence_match = _FENCE_RE.match(line)
        if fence_match:
            marker = fence_match.group(1)[0]
            if not in_fence:
                in_fence = True
                fence_marker = marker
            elif marker == fence_marker:
                in_fence = False
                fence_marker = ""
            current.append(line)
            continue

        if not in_fence and line.strip() == "":
            flush()
        else:
            current.append(line)

    flush()
    return blocks


def _split_oversized_block(block: str, max_tokens: int) -> list[str]:
    if estimate_tokens(block) <= max_tokens:
        return [block]

    parts: list[str] = []
    current = ""

    def push_current() -> None:
        nonlocal current
        trimmed = current.strip()
        if trimmed:
            parts.append(trimmed)
        current = ""

    def split_by_words(text: str) -> None:
        words = text.split()
        piece = ""
        for word in words:
            candidate = f"{piece} {word}" if piece else word
            if piece and estimate_tokens(candidate) > max_tokens:
                parts.append(piece)
                piece = word
            else:
                piece = candidate
        if piece:
            parts.append(piece)

    for line in block.split("\n"):
        if estimate_tokens(line) > max_tokens:
            push_current()
            split_by_words(line)
            continue
        candidate = f"{current}\n{line}" if current else line
        if current and estimate_tokens(candidate) > max_tokens:
            push_current()
            current = line
        else:
            current = candidate

    push_current()
    return parts


def _extract_tail_overlap(text: str, overlap_tokens: int) -> str:
    if overlap_tokens <= 0:
        return ""
    words = text.strip().split()
    if not words:
        return ""

    collected: list[str] = []
    for word in reversed(words):
        collected.append(word)
        if estimate_tokens(" ".join(reversed(collected))) >= overlap_tokens:
            break
    collected.reverse()
    return " ".join(collected).strip()


def make_chunk_id(source_id: str, chunk_index: int) -> str:
    """Deterministic vector-store-safe chunk ID (`kb_<12hex>_<0000>`)."""
    source_hash = sha256_hex(source_id)
    return f"kb_{source_hash[:12]}_{chunk_index:04d}"


def chunk_markdown_document(
    raw_content: str,
    *,
    source_id: str,
    name: str,
    lang: KbLang | None = None,
    category: KbCategory | None = None,
    doc_id: str | None = None,
    options: ChunkOptions | None = None,
) -> ChunkDocumentResult:
    """Heading-aware Markdown chunker targeting 350-500 tokens with overlap."""
    opts = options or ChunkOptions()
    target_tokens = opts.target_tokens
    min_tokens = opts.min_tokens
    max_tokens = opts.max_tokens
    overlap_tokens = min(opts.overlap_tokens, max_tokens // 3)
    kb_version = opts.kb_version

    metadata = parse_document_metadata(raw_content, name)
    effective_lang: KbLang = lang or metadata.lang
    effective_category: KbCategory = category or metadata.category
    file_info = parse_metadata_from_filename(name)
    resolved_doc_id = doc_id or file_info.doc_id
    fallback_title = metadata.title or file_info.doc_id.replace("-", " ")
    doc_hash = sha256_hex(raw_content.replace("\r\n", "\n").replace("\r", "\n"))

    resolved_meta = KbMetadata(
        title=metadata.title,
        lang=effective_lang,
        category=effective_category,
        body=metadata.body,
    )

    if not metadata.body:
        return ChunkDocumentResult(metadata=resolved_meta, doc_hash=doc_hash, chunks=[])

    sections = _split_by_headings(metadata.body, fallback_title)
    units: list[tuple[str, str, int]] = []
    for heading_path, section_body in sections:
        for block in _split_into_blocks(section_body):
            for piece in _split_oversized_block(block, max_tokens):
                units.append((heading_path, piece, estimate_tokens(piece)))

    raw_chunks: list[tuple[str, str]] = []
    current_parts: list[str] = []
    current_title = fallback_title
    current_tokens = 0

    def commit_chunk(with_overlap: bool) -> str:
        nonlocal current_tokens
        content = "\n\n".join(current_parts).strip()
        if content:
            raw_chunks.append((current_title, content))
        overlap = _extract_tail_overlap(content, overlap_tokens) if with_overlap else ""
        current_parts.clear()
        current_tokens = 0
        return overlap

    for unit_title, unit_text, unit_tokens in units:
        heading_changed = bool(current_parts) and unit_title != current_title

        if heading_changed and current_tokens >= min_tokens:
            overlap = commit_chunk(True)
            current_title = unit_title
            overlap_tok = estimate_tokens(overlap) if overlap else 0
            if overlap and overlap_tok + unit_tokens <= max_tokens:
                current_parts.append(overlap)
                current_tokens += overlap_tok

        if not current_parts:
            current_title = unit_title

        if current_parts and current_tokens + unit_tokens > max_tokens:
            overlap = commit_chunk(True)
            current_title = unit_title
            overlap_tok = estimate_tokens(overlap) if overlap else 0
            if overlap and overlap_tok + unit_tokens <= max_tokens:
                current_parts.append(overlap)
                current_tokens += overlap_tok

        if current_parts and current_title != unit_title and current_tokens < target_tokens:
            current_title = fallback_title

        current_parts.append(unit_text)
        current_tokens += unit_tokens

    if current_parts:
        commit_chunk(False)

    source_hash_prefix = sha256_hex(source_id)[:12]
    chunks: list[KbChunk] = []
    for idx, (title, content) in enumerate(raw_chunks):
        chunks.append(
            KbChunk(
                id=f"kb_{source_hash_prefix}_{idx:04d}",
                source_id=source_id,
                doc_id=resolved_doc_id,
                chunk_index=idx,
                lang=effective_lang,
                category=effective_category,
                title=title,
                content=content,
                content_hash=sha256_hex(content),
                token_count=estimate_tokens(content),
                kb_version=kb_version,
            )
        )

    return ChunkDocumentResult(metadata=resolved_meta, doc_hash=doc_hash, chunks=chunks)
