"""Layer 0 Exact Cache with VI/EN NFC normalization and version auto-invalidation."""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from app.config import DEFAULT_EXACT_CACHE_TTL_SECONDS
from app.llm.types import SupportLang
from app.rag.chunker import sha256_hex
from app.storage.db import Database
from app.storage.kv_store import KVStore

EXACT_CACHE_KV_NAMESPACE = "exact_cache"
KV_KB_VERSION_KEY = "meta:kb_version"
DEFAULT_KB_VERSION = "v0"
EXACT_CACHE_KEY_PREFIX = "exact"

_WHITESPACE_RE = re.compile(r"\s+")


@dataclass(slots=True)
class ExactCacheEntry:
    answer: str
    sources: list[str]
    kb_version: str
    lang: SupportLang
    normalized_query: str
    created_at: str


@dataclass(slots=True)
class ExactCacheHit:
    key: str
    entry: ExactCacheEntry


@dataclass(slots=True)
class ExactCacheDeleteResult:
    deleted: bool
    key: str


def normalize_exact_query(query: str) -> str:
    """VI/EN Unicode NFC normalization: keep letters/digits/whitespace, lowercase, collapse spaces."""
    nfc = unicodedata.normalize("NFC", query).lower()
    cleaned_chars = [
        ch if (ch.isspace() or unicodedata.category(ch)[0] in ("L", "N")) else " " for ch in nfc
    ]
    return _WHITESPACE_RE.sub(" ", "".join(cleaned_chars)).strip()


def _effective_version(kb_version: str, hot_version: str | None = None) -> str:
    if hot_version and hot_version.strip():
        return f"{kb_version}:{hot_version.strip()}"
    return kb_version


def build_exact_cache_key(
    kb_version: str,
    lang: SupportLang,
    query: str,
    *,
    hot_version: str | None = None,
) -> tuple[str, str, str]:
    """Compute deterministic KV key `(key, normalized_query, sha256_hash)`."""
    normalized_query = normalize_exact_query(query)
    digest = sha256_hex(normalized_query)
    version_tag = _effective_version(kb_version, hot_version)
    key = f"{EXACT_CACHE_KEY_PREFIX}:{version_tag}:{lang}:{digest}"
    return key, normalized_query, digest


async def get_active_kb_version(
    kv: KVStore,
    db: Database,
    fallback: str = DEFAULT_KB_VERSION,
) -> str:
    """Resolve active kb_version from KV first, then SQLite kb_meta, then fallback."""
    from_kv = await kv.get(EXACT_CACHE_KV_NAMESPACE, KV_KB_VERSION_KEY)
    if from_kv and from_kv.strip():
        return from_kv.strip()

    row = await db.fetchone("SELECT value FROM kb_meta WHERE key = ?", ("kb_version",))
    if row and row.get("value") and str(row["value"]).strip():
        return str(row["value"]).strip()

    return fallback


async def get_exact_cache(
    kv: KVStore,
    *,
    kb_version: str,
    lang: SupportLang,
    query: str,
    hot_version: str | None = None,
) -> ExactCacheHit | None:
    """Look up an exact cached answer; returns None if missing, expired, or malformed."""
    key, normalized_query, _ = build_exact_cache_key(
        kb_version, lang, query, hot_version=hot_version
    )
    if not normalized_query:
        return None

    raw = await kv.get(EXACT_CACHE_KV_NAMESPACE, key)
    if not raw:
        return None

    try:
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            return None
        answer = parsed.get("answer")
        if not isinstance(answer, str) or not answer.strip():
            return None

        expected_version = _effective_version(kb_version, hot_version)
        stored_version = parsed.get("kbVersion")
        if stored_version and stored_version != expected_version:
            return None
        stored_lang = parsed.get("lang")
        if stored_lang and stored_lang != lang:
            return None

        raw_sources = parsed.get("sources")
        sources = (
            [s for s in raw_sources if isinstance(s, str)] if isinstance(raw_sources, list) else []
        )
        created_at = (
            parsed["createdAt"]
            if isinstance(parsed.get("createdAt"), str)
            else datetime.now(UTC).isoformat().replace("+00:00", "Z")
        )
        return ExactCacheHit(
            key=key,
            entry=ExactCacheEntry(
                answer=answer,
                sources=sources,
                kb_version=str(stored_version or expected_version),
                lang=lang,
                normalized_query=str(parsed.get("normalizedQuery") or normalized_query),
                created_at=created_at,
            ),
        )
    except Exception:  # noqa: BLE001
        return None


async def put_exact_cache(
    kv: KVStore,
    *,
    kb_version: str,
    lang: SupportLang,
    query: str,
    answer: str,
    sources: list[str] | None = None,
    ttl_seconds: int | None = None,
    hot_version: str | None = None,
    now: Callable[[], datetime] | None = None,
) -> str | None:
    """Store an exact cached answer in KV with TTL (default 7 days)."""
    clean_answer = answer.strip()
    if not clean_answer:
        return None

    key, normalized_query, _ = build_exact_cache_key(
        kb_version, lang, query, hot_version=hot_version
    )
    if not normalized_query:
        return None

    effective_ttl = max(
        60,
        int(ttl_seconds if ttl_seconds is not None else DEFAULT_EXACT_CACHE_TTL_SECONDS),
    )
    now_dt = now() if now else datetime.now(UTC)
    created_at = now_dt.isoformat().replace("+00:00", "Z")
    expected_version = _effective_version(kb_version, hot_version)

    payload = {
        "answer": clean_answer,
        "sources": [s for s in (sources or []) if isinstance(s, str) and len(s) > 0],
        "kbVersion": expected_version,
        "lang": lang,
        "normalizedQuery": normalized_query,
        "createdAt": created_at,
    }
    await kv.put(
        EXACT_CACHE_KV_NAMESPACE,
        key,
        json.dumps(payload, ensure_ascii=False),
        ttl_seconds=effective_ttl,
    )
    return key


async def delete_exact_cache(
    kv: KVStore,
    *,
    kb_version: str,
    lang: SupportLang,
    query: str,
    hot_version: str | None = None,
) -> ExactCacheDeleteResult:
    """Delete an exact cached answer from KV (e.g. anti-poisoning purge on thumbs-down)."""
    key, normalized_query, _ = build_exact_cache_key(
        kb_version, lang, query, hot_version=hot_version
    )
    if not normalized_query:
        return ExactCacheDeleteResult(deleted=False, key=key)
    await kv.delete(EXACT_CACHE_KV_NAMESPACE, key)
    return ExactCacheDeleteResult(deleted=True, key=key)
