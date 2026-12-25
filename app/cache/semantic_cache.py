"""Layer 1 Semantic Cache: eligibility gate, cosine threshold, SQLite hydration & hit_count++.

Off by default (SEMANTIC_CACHE_ENABLED). Questions with different answers, such as "đổi trả 7 ngày"
and "bảo hành 7 ngày", score above 0.93 with multilingual-e5-small, so a hit can be wrong.
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from app.config import DEFAULT_EXACT_CACHE_TTL_SECONDS, DEFAULT_SEMANTIC_CACHE_THRESHOLD
from app.llm.types import EmbeddingAdapter, LLMFinishReason, SupportLang
from app.rag.chunker import sha256_hex
from app.storage.db import Database
from app.storage.vector_store import VectorRecord, VectorStore

logger = logging.getLogger(__name__)

SEMANTIC_CACHE_NAMESPACE = "semcache"
SEMANTIC_CACHE_MIN_LENGTH = 8
SEMANTIC_CACHE_MAX_LENGTH = 300

NON_CACHEABLE_TOOLS: frozenset[str] = frozenset(
    {"get_latest_release", "build_handoff_card", "get_hot_data", "web_search"}
)

_LIVE_INTENT_RE = re.compile(
    "|".join(
        [
            r"latest\s+version",
            r"new\s+version",
            r"newest\s+version",
            r"release\s+notes?",
            r"\bchangelog\b",
            r"\bupdate(?:s|d)?\b",
            r"phiên\s*bản\s*mới(?:\s*nhất)?",
            r"bản\s*mới\s*nhất",
            r"version\s*mới(?:\s*nhất)?",
            r"cập\s*nhật\s*mới(?:\s*nhất)?",
            r"có\s*gì\s*mới",
            r"what'?s\s+new",
        ]
    ),
    re.IGNORECASE | re.UNICODE,
)

SemanticCacheSkipReason = Literal[
    "disabled",
    "multi_turn",
    "too_short",
    "too_long",
    "live_intent",
    "non_cacheable_tool",
    "error_response",
    "empty_answer",
]


@dataclass(slots=True)
class SemanticEligibilityResult:
    eligible: bool
    reason: SemanticCacheSkipReason | None = None


@dataclass(slots=True)
class SemanticCacheEntry:
    id: str
    kb_version: str
    lang: SupportLang
    query_text: str
    answer_text: str
    sources: list[str]
    hit_count: int
    created_at: str
    last_hit_at: str | None
    expires_at: str


@dataclass(slots=True)
class SemanticCacheLookupResult:
    hit: bool
    score: float | None = None
    entry: SemanticCacheEntry | None = None
    query_vector: list[float] | None = None
    bypass_reason: SemanticCacheSkipReason | None = None


@dataclass(slots=True)
class SemanticCacheWriteResult:
    written: bool
    id: str | None = None
    reason: SemanticCacheSkipReason | Literal["missing_vector"] | None = None


def is_live_data_intent(
    query: str,
    extra_bypass_keywords: Sequence[str] | None = None,
) -> bool:
    """Detect queries asking for live release/changelog/update data or bypass hot-data keywords."""
    normalized = unicodedata.normalize("NFC", query).strip()
    if not normalized:
        return False
    if _LIVE_INTENT_RE.search(normalized):
        return True
    if extra_bypass_keywords:
        lower = normalized.lower()
        for kw in extra_bypass_keywords:
            clean = unicodedata.normalize("NFC", kw).lower().strip()
            if clean and clean in lower:
                return True
    return False


def check_semantic_cache_eligibility(
    query: str,
    history: Sequence[Any] = (),
    *,
    extra_bypass_keywords: Sequence[str] | None = None,
) -> SemanticEligibilityResult:
    """Shared read/write eligibility gate: single-turn, 8..300 chars, non-live intent."""
    if len(history) > 0:
        return SemanticEligibilityResult(eligible=False, reason="multi_turn")

    trimmed = unicodedata.normalize("NFC", query).strip()
    if len(trimmed) < SEMANTIC_CACHE_MIN_LENGTH:
        return SemanticEligibilityResult(eligible=False, reason="too_short")
    if len(trimmed) > SEMANTIC_CACHE_MAX_LENGTH:
        return SemanticEligibilityResult(eligible=False, reason="too_long")
    if is_live_data_intent(trimmed, extra_bypass_keywords=extra_bypass_keywords):
        return SemanticEligibilityResult(eligible=False, reason="live_intent")

    return SemanticEligibilityResult(eligible=True)


def _parse_sources_json(raw: str) -> list[str]:
    try:
        parsed = json.loads(raw)
        if not isinstance(parsed, list):
            return []
        return [item for item in parsed if isinstance(item, str)]
    except Exception:  # noqa: BLE001
        return []


def build_semantic_cache_id(kb_version: str, lang: SupportLang, query: str) -> str:
    """Deterministic ID scoped to kb_version + lang + normalized query."""
    normalized = re.sub(r"\s+", " ", unicodedata.normalize("NFC", query).lower()).strip()
    digest = sha256_hex(f"{kb_version}:{lang}:{normalized}")
    return f"sem_{kb_version}_{lang}_{digest[:24]}"


def _iso_utc(dt: datetime) -> str:
    return dt.isoformat().replace("+00:00", "Z")


async def lookup_semantic_cache(
    db: Database,
    vector_store: VectorStore,
    embeddings: EmbeddingAdapter,
    *,
    query: str,
    lang: SupportLang,
    kb_version: str,
    history: Sequence[Any] = (),
    query_vector: list[float] | None = None,
    threshold: float | None = None,
    namespace: str = SEMANTIC_CACHE_NAMESPACE,
    now: Callable[[], datetime] | None = None,
    extra_bypass_keywords: Sequence[str] | None = None,
    enabled: bool = True,
) -> SemanticCacheLookupResult:
    """Layer 1 semantic cache lookup; returns query_vector on miss for Layer 2 RAG reuse."""
    if not enabled:
        return SemanticCacheLookupResult(
            hit=False, query_vector=query_vector, bypass_reason="disabled"
        )

    eligibility = check_semantic_cache_eligibility(
        query, history, extra_bypass_keywords=extra_bypass_keywords
    )
    if not eligibility.eligible:
        return SemanticCacheLookupResult(
            hit=False,
            query_vector=query_vector,
            bypass_reason=eligibility.reason,
        )

    eff_threshold = DEFAULT_SEMANTIC_CACHE_THRESHOLD if threshold is None else threshold
    now_dt = now() if now else datetime.now(UTC)
    now_iso = _iso_utc(now_dt)

    normalized_query = unicodedata.normalize("NFC", query).strip()
    resolved_vec = query_vector if query_vector else await embeddings.embed_one(normalized_query)
    if not resolved_vec:
        return SemanticCacheLookupResult(hit=False)

    matches = await vector_store.query(
        vector=resolved_vec,
        namespace=namespace,
        top_k=1,
        filter={"lang": lang, "kb_version": kb_version},
    )
    best = matches[0] if matches else None
    if best is None or best.score < eff_threshold:
        return SemanticCacheLookupResult(
            hit=False,
            score=best.score if best else None,
            query_vector=resolved_vec,
        )

    row = await db.fetchone(
        """
        SELECT id, kb_version, lang, query_text, answer_text, sources_json,
               hit_count, created_at, last_hit_at, expires_at
        FROM semantic_cache_entries
        WHERE id = ? AND kb_version = ? AND lang = ? AND expires_at > ?
        """,
        (best.id, kb_version, lang, now_iso),
    )
    if row is None or not str(row.get("answer_text") or "").strip():
        return SemanticCacheLookupResult(
            hit=False,
            score=best.score,
            query_vector=resolved_vec,
        )

    await db.execute(
        """
        UPDATE semantic_cache_entries
        SET hit_count = hit_count + 1, last_hit_at = ?
        WHERE id = ?
        """,
        (now_iso, row["id"]),
        commit=True,
    )

    return SemanticCacheLookupResult(
        hit=True,
        score=best.score,
        query_vector=resolved_vec,
        entry=SemanticCacheEntry(
            id=str(row["id"]),
            kb_version=str(row["kb_version"]),
            lang=row["lang"],
            query_text=str(row["query_text"]),
            answer_text=str(row["answer_text"]),
            sources=_parse_sources_json(str(row["sources_json"])),
            hit_count=int(row["hit_count"]) + 1,
            created_at=str(row["created_at"]),
            last_hit_at=now_iso,
            expires_at=str(row["expires_at"]),
        ),
    )


async def write_semantic_cache(
    db: Database,
    vector_store: VectorStore,
    *,
    query: str,
    answer: str,
    lang: SupportLang,
    kb_version: str,
    embeddings: EmbeddingAdapter | None = None,
    history: Sequence[Any] = (),
    query_vector: list[float] | None = None,
    sources: Sequence[str] | None = None,
    tools_used: Sequence[str] = (),
    finish_reason: LLMFinishReason | None = None,
    has_error: bool = False,
    ttl_seconds: int | None = None,
    namespace: str = SEMANTIC_CACHE_NAMESPACE,
    now: Callable[[], datetime] | None = None,
    extra_bypass_keywords: Sequence[str] | None = None,
    enabled: bool = True,
) -> SemanticCacheWriteResult:
    """Persist eligible single-turn answer into SQLite and VectorStore `semcache`."""
    if not enabled:
        return SemanticCacheWriteResult(written=False, reason="disabled")

    eligibility = check_semantic_cache_eligibility(
        query, history, extra_bypass_keywords=extra_bypass_keywords
    )
    if not eligibility.eligible:
        return SemanticCacheWriteResult(written=False, reason=eligibility.reason)

    if has_error or finish_reason == "error":
        return SemanticCacheWriteResult(written=False, reason="error_response")

    if any(tool in NON_CACHEABLE_TOOLS for tool in tools_used):
        return SemanticCacheWriteResult(written=False, reason="non_cacheable_tool")

    answer_text = answer.strip()
    if not answer_text:
        return SemanticCacheWriteResult(written=False, reason="empty_answer")

    query_text = unicodedata.normalize("NFC", query).strip()
    vector = query_vector
    if not vector and embeddings is not None:
        vector = await embeddings.embed_one(query_text)
    if not vector:
        return SemanticCacheWriteResult(written=False, reason="missing_vector")

    now_dt = now() if now else datetime.now(UTC)
    created_at = _iso_utc(now_dt)
    eff_ttl = max(
        60,
        int(ttl_seconds if ttl_seconds is not None else DEFAULT_EXACT_CACHE_TTL_SECONDS),
    )
    expires_at = _iso_utc(now_dt + timedelta(seconds=eff_ttl))
    entry_id = build_semantic_cache_id(kb_version, lang, query_text)
    sources_json = json.dumps(
        [s for s in (sources or []) if isinstance(s, str) and len(s) > 0],
        ensure_ascii=False,
    )

    await db.execute(
        """
        INSERT INTO semantic_cache_entries (
          id, kb_version, lang, query_text, answer_text, sources_json,
          hit_count, created_at, last_hit_at, expires_at
        ) VALUES (?, ?, ?, ?, ?, ?, 0, ?, NULL, ?)
        ON CONFLICT(id) DO UPDATE SET
          query_text = excluded.query_text,
          answer_text = excluded.answer_text,
          sources_json = excluded.sources_json,
          expires_at = excluded.expires_at
        """,
        (entry_id, kb_version, lang, query_text, answer_text, sources_json, created_at, expires_at),
        commit=True,
    )

    await vector_store.upsert(
        namespace,
        [
            VectorRecord(
                id=entry_id,
                values=vector,
                metadata={"lang": lang, "kb_version": kb_version},
            )
        ],
    )
    return SemanticCacheWriteResult(written=True, id=entry_id)


async def purge_semantic_cache_by_query(
    db: Database,
    vector_store: VectorStore,
    *,
    kb_version: str,
    lang: SupportLang,
    query: str,
    namespace: str = SEMANTIC_CACHE_NAMESPACE,
) -> list[str]:
    """Purge semantic cache entries matching a negatively-rated query from SQLite and VectorStore."""
    query_text = unicodedata.normalize("NFC", query).strip()
    if not query_text:
        return []

    primary_id = build_semantic_cache_id(kb_version, lang, query_text)
    matching_ids: set[str] = {primary_id}

    try:
        rows = await db.fetchall(
            """
            SELECT id FROM semantic_cache_entries
            WHERE id = ? OR (kb_version = ? AND lang = ? AND query_text = ?)
            """,
            (primary_id, kb_version, lang, query_text),
        )
        for row in rows:
            if row.get("id"):
                matching_ids.add(str(row["id"]))

        await db.execute(
            """
            DELETE FROM semantic_cache_entries
            WHERE id = ? OR (kb_version = ? AND lang = ? AND query_text = ?)
            """,
            (primary_id, kb_version, lang, query_text),
            commit=True,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("semantic-cache: failed to purge SQLite entry: %s", exc)

    ids = list(matching_ids)
    if ids:
        try:
            await vector_store.delete_by_ids(namespace, ids)
        except Exception as exc:  # noqa: BLE001
            logger.warning("semantic-cache: failed to purge vector IDs: %s", exc)

    return ids
