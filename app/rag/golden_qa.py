"""1-Click 'Teach Bot' Golden Q&A flywheel with SQLite + VectorStore namespace `golden_qa`.

Parity with local-mcp-support-agent/src/rag/golden-qa.ts (zero Cloudflare deps).
"""

from __future__ import annotations

import logging
import time
import unicodedata
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal
from weakref import WeakKeyDictionary

from app.agent.prompt import GoldenExamplePromptItem
from app.config import DEFAULT_GOLDEN_QA_THRESHOLD
from app.llm.types import EmbeddingAdapter, SupportLang
from app.storage.db import Database
from app.storage.vector_store import VectorRecord, VectorStore

logger = logging.getLogger(__name__)

GOLDEN_QA_VECTOR_NAMESPACE = "golden_qa"
GOLDEN_QA_COUNT_META_KEY = "golden_qa_count"
GOLDEN_QA_TOP_K = 2
# Fetch extra candidates: stale, disabled, or wrong-language vectors are dropped afterwards.
GOLDEN_QA_MIN_CANDIDATES = 20
GOLDEN_QA_CANDIDATE_FACTOR = 5

GoldenQaTag = Literal["objection", "pricing", "greeting", "product", "general"]
_VALID_TAGS: frozenset[str] = frozenset({"objection", "pricing", "greeting", "product", "general"})

_COUNT_CACHE_TTL_MS = 30_000


@dataclass(slots=True)
class _CountCacheEntry:
    count: int
    fetched_at_ms: float


_count_cache: WeakKeyDictionary[Any, _CountCacheEntry] = WeakKeyDictionary()


def clear_golden_qa_count_cache(db: Any | None = None) -> None:
    if db is not None:
        _count_cache.pop(db, None)
    else:
        _count_cache.clear()


@dataclass(slots=True)
class GoldenQaRecord:
    id: str
    lang: SupportLang
    tag: GoldenQaTag
    question_text: str
    answer_text: str
    source_message_id: str | None
    enabled: bool
    hit_count: int
    created_at: str
    updated_at: str

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "lang": self.lang,
            "tag": self.tag,
            "questionText": self.question_text,
            "answerText": self.answer_text,
            "sourceMessageId": self.source_message_id,
            "enabled": self.enabled,
            "hitCount": self.hit_count,
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
        }


def _vector_id_for_golden(record_id: str) -> str:
    return f"golden:{record_id}"


def _normalize_tag(tag: str | None) -> GoldenQaTag:
    if tag in _VALID_TAGS:
        return tag  # type: ignore[return-value]
    return "general"


def _iso_utc(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _map_row(row: Mapping[str, Any]) -> GoldenQaRecord:
    return GoldenQaRecord(
        id=str(row["id"]),
        lang="en" if row.get("lang") == "en" else "vi",
        tag=_normalize_tag(str(row.get("tag") or "general")),
        question_text=str(row["question_text"]),
        answer_text=str(row["answer_text"]),
        source_message_id=str(row["source_message_id"])
        if row.get("source_message_id") is not None
        else None,
        enabled=int(row.get("enabled", 0)) == 1,
        hit_count=int(row.get("hit_count") or 0),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


async def _embed_single_text(
    embeddings: EmbeddingAdapter,
    text: str,
) -> list[float] | None:
    embed_one = getattr(embeddings, "embed_one", None)
    if callable(embed_one):
        vec = await embed_one(text)
        return list(vec) if vec else None
    vecs = await embeddings.embed([text])
    return list(vecs[0]) if vecs else None


async def get_golden_qa_count(db: Database) -> int:
    """Read `golden_qa_count` from `kb_meta` with a short in-process cache.

    Returns 0 when absent so `golden_qa` vector namespace incurs 0 queries until populated.
    """
    now_ms = time.monotonic() * 1000.0
    cached = _count_cache.get(db)
    if cached is not None and (now_ms - cached.fetched_at_ms) < _COUNT_CACHE_TTL_MS:
        return cached.count

    try:
        row = await db.fetchone(
            "SELECT value FROM kb_meta WHERE key = ?",
            (GOLDEN_QA_COUNT_META_KEY,),
        )
        raw_val = row.get("value") if row else None
        parsed = int(str(raw_val), 10) if raw_val is not None else 0
        count = parsed if parsed > 0 else 0
        _count_cache[db] = _CountCacheEntry(count=count, fetched_at_ms=now_ms)
        return count
    except Exception as exc:  # noqa: BLE001
        logger.warning("golden-qa: failed to read golden_qa_count: %s", exc)
        return 0


async def sync_golden_qa_count(
    db: Database,
    *,
    now: datetime | None = None,
) -> int:
    dt = now if now is not None else datetime.now(UTC)
    count = 0
    try:
        row = await db.fetchone("SELECT COUNT(*) AS cnt FROM golden_qa WHERE enabled = 1")
        count = max(0, int(row["cnt"])) if row and row.get("cnt") is not None else 0
    except Exception as exc:  # noqa: BLE001
        logger.warning("golden-qa: failed to count golden_qa rows: %s", exc)

    try:
        await db.execute(
            """
            INSERT INTO kb_meta (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
              value = excluded.value,
              updated_at = excluded.updated_at
            """,
            (GOLDEN_QA_COUNT_META_KEY, str(count), _iso_utc(dt)),
            commit=True,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("golden-qa: failed to update kb_meta golden_qa_count: %s", exc)

    _count_cache[db] = _CountCacheEntry(count=count, fetched_at_ms=time.monotonic() * 1000.0)
    return count


async def list_golden_qa(
    db: Database,
    *,
    lang: SupportLang | None = None,
    tag: str | None = None,
    include_disabled: bool = False,
) -> list[GoldenQaRecord]:
    where: list[str] = []
    params: list[Any] = []
    if lang is not None:
        where.append("lang = ?")
        params.append(lang)
    if tag is not None:
        where.append("tag = ?")
        params.append(tag)
    if not include_disabled:
        where.append("enabled = 1")

    clause = f"WHERE {' AND '.join(where)}" if where else ""
    rows = await db.fetchall(
        f"""
        SELECT id, lang, tag, question_text, answer_text, source_message_id,
               enabled, hit_count, created_at, updated_at
        FROM golden_qa {clause}
        ORDER BY updated_at DESC
        LIMIT 100
        """,
        tuple(params),
    )
    return [_map_row(row) for row in rows]


async def create_golden_qa(
    db: Database,
    vector_store: VectorStore,
    embeddings: EmbeddingAdapter,
    *,
    lang: SupportLang,
    question_text: str,
    answer_text: str,
    tag: str | None = None,
    source_message_id: str | None = None,
    enabled: bool = True,
    now: Callable[[], datetime] | None = None,
) -> tuple[GoldenQaRecord, int]:
    dt = now() if now is not None else datetime.now(UTC)
    iso = _iso_utc(dt)
    record_id = str(uuid.uuid4())
    norm_tag = _normalize_tag(tag)
    clean_q = unicodedata.normalize("NFC", question_text).strip()[:1200]
    clean_a = unicodedata.normalize("NFC", answer_text).strip()[:4000]

    await db.execute(
        """
        INSERT INTO golden_qa
          (id, lang, tag, question_text, answer_text, source_message_id,
           enabled, hit_count, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
        """,
        (
            record_id,
            lang,
            norm_tag,
            clean_q,
            clean_a,
            source_message_id,
            1 if enabled else 0,
            iso,
            iso,
        ),
        commit=True,
    )

    if enabled:
        try:
            vec = await _embed_single_text(embeddings, clean_q)
            if vec:
                await vector_store.upsert(
                    GOLDEN_QA_VECTOR_NAMESPACE,
                    [
                        VectorRecord(
                            id=_vector_id_for_golden(record_id),
                            values=vec,
                            metadata={
                                "goldenId": record_id,
                                "lang": lang,
                                "tag": norm_tag,
                            },
                        )
                    ],
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("golden-qa: failed to upsert vector embedding: %s", exc)

    count = await sync_golden_qa_count(db, now=dt)
    record = GoldenQaRecord(
        id=record_id,
        lang=lang,
        tag=norm_tag,
        question_text=clean_q,
        answer_text=clean_a,
        source_message_id=source_message_id,
        enabled=enabled,
        hit_count=0,
        created_at=iso,
        updated_at=iso,
    )
    return record, count


async def update_golden_qa(
    db: Database,
    vector_store: VectorStore,
    embeddings: EmbeddingAdapter,
    record_id: str,
    *,
    lang: SupportLang | None = None,
    tag: str | None = None,
    question_text: str | None = None,
    answer_text: str | None = None,
    enabled: bool | None = None,
    now: Callable[[], datetime] | None = None,
) -> tuple[GoldenQaRecord | None, int]:
    existing = await db.fetchone(
        """
        SELECT id, lang, tag, question_text, answer_text, source_message_id,
               enabled, hit_count, created_at, updated_at
        FROM golden_qa
        WHERE id = ?
        """,
        (record_id,),
    )
    if existing is None:
        count = await get_golden_qa_count(db)
        return None, count

    dt = now() if now is not None else datetime.now(UTC)
    iso = _iso_utc(dt)
    next_lang: SupportLang = (
        lang if lang is not None else ("en" if existing["lang"] == "en" else "vi")
    )
    next_tag = _normalize_tag(tag) if tag is not None else _normalize_tag(str(existing["tag"]))
    next_q = unicodedata.normalize(
        "NFC", question_text if question_text is not None else str(existing["question_text"])
    ).strip()[:1200]
    next_a = unicodedata.normalize(
        "NFC", answer_text if answer_text is not None else str(existing["answer_text"])
    ).strip()[:4000]
    next_enabled = enabled if enabled is not None else (int(existing["enabled"]) == 1)

    await db.execute(
        """
        UPDATE golden_qa
        SET lang = ?, tag = ?, question_text = ?, answer_text = ?, enabled = ?, updated_at = ?
        WHERE id = ?
        """,
        (next_lang, next_tag, next_q, next_a, 1 if next_enabled else 0, iso, record_id),
        commit=True,
    )

    if next_enabled:
        try:
            vec = await _embed_single_text(embeddings, next_q)
            if vec:
                await vector_store.upsert(
                    GOLDEN_QA_VECTOR_NAMESPACE,
                    [
                        VectorRecord(
                            id=_vector_id_for_golden(record_id),
                            values=vec,
                            metadata={
                                "goldenId": record_id,
                                "lang": next_lang,
                                "tag": next_tag,
                            },
                        )
                    ],
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("golden-qa: failed to re-upsert vector embedding: %s", exc)
    else:
        try:
            await vector_store.delete_by_ids(
                GOLDEN_QA_VECTOR_NAMESPACE,
                [_vector_id_for_golden(record_id)],
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("golden-qa: failed to delete disabled vector: %s", exc)

    count = await sync_golden_qa_count(db, now=dt)
    record = GoldenQaRecord(
        id=record_id,
        lang=next_lang,
        tag=next_tag,
        question_text=next_q,
        answer_text=next_a,
        source_message_id=str(existing["source_message_id"])
        if existing.get("source_message_id") is not None
        else None,
        enabled=next_enabled,
        hit_count=int(existing.get("hit_count") or 0),
        created_at=str(existing["created_at"]),
        updated_at=iso,
    )
    return record, count


async def delete_golden_qa(
    db: Database,
    vector_store: VectorStore,
    record_id: str,
    *,
    now: Callable[[], datetime] | None = None,
) -> tuple[bool, int]:
    existing = await db.fetchone("SELECT id FROM golden_qa WHERE id = ?", (record_id,))
    if existing is None:
        count = await get_golden_qa_count(db)
        return False, count

    await db.execute("DELETE FROM golden_qa WHERE id = ?", (record_id,), commit=True)
    try:
        await vector_store.delete_by_ids(
            GOLDEN_QA_VECTOR_NAMESPACE,
            [_vector_id_for_golden(record_id)],
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("golden-qa: failed to delete vector: %s", exc)

    dt = now() if now is not None else datetime.now(UTC)
    count = await sync_golden_qa_count(db, now=dt)
    return True, count


async def search_golden_qa(
    db: Database,
    vector_store: VectorStore,
    embeddings: EmbeddingAdapter,
    *,
    lang: SupportLang,
    query_vector: list[float] | None = None,
    query: str | None = None,
    top_k: int = GOLDEN_QA_TOP_K,
    threshold: float = DEFAULT_GOLDEN_QA_THRESHOLD,
    schedule_bg: Callable[[Awaitable[Any]], None] | None = None,
) -> list[GoldenExamplePromptItem]:
    """Search `golden_qa` vector namespace ONLY when `golden_qa_count > 0`.

    Short-circuits with 0 vector store calls and 0 embedding calls when count == 0.
    Reuses the precomputed `query_vector` when count > 0. The default embedding model
    (multilingual-e5-small) scores unrelated questions around 0.82-0.84, so keep the threshold
    clearly above that range.
    """
    count = await get_golden_qa_count(db)
    if count <= 0:
        return []

    vector = query_vector
    if (not vector) and query and query.strip():
        try:
            vector = await _embed_single_text(embeddings, query.strip())
        except Exception:  # noqa: BLE001
            vector = None
    if not vector:
        return []

    matches = await vector_store.query(
        vector,
        namespace=GOLDEN_QA_VECTOR_NAMESPACE,
        top_k=max(GOLDEN_QA_MIN_CANDIDATES, top_k * GOLDEN_QA_CANDIDATE_FACTOR),
        # None keeps vectors saved without a language; the SQL below checks the real one.
        filter={"lang": {"$in": [lang, None]}},
    )

    matched_ids: list[str] = []
    for match in matches:
        if match.score < threshold:
            continue
        meta = match.metadata or {}
        if meta.get("lang") and meta.get("lang") != lang:
            continue
        raw_id = (
            meta["goldenId"]
            if isinstance(meta.get("goldenId"), str)
            else (match.id[len("golden:") :] if match.id.startswith("golden:") else match.id)
        )
        if raw_id and raw_id not in matched_ids:
            matched_ids.append(raw_id)

    if not matched_ids:
        return []

    placeholders = ", ".join("?" for _ in matched_ids)
    rows = await db.fetchall(
        f"""
        SELECT id, lang, tag, question_text, answer_text
        FROM golden_qa
        WHERE enabled = 1 AND lang = ? AND id IN ({placeholders})
        """,
        (lang, *matched_ids),
    )

    by_id = {str(r["id"]): r for r in rows}
    ordered: list[GoldenExamplePromptItem] = []
    hit_ids: list[str] = []
    for rid in matched_ids:
        if len(ordered) >= top_k:
            break
        row = by_id.get(rid)
        if row is None:
            continue
        hit_ids.append(str(row["id"]))
        ordered.append(
            GoldenExamplePromptItem(
                question=str(row["question_text"]),
                answer=str(row["answer_text"]),
                tag=str(row["tag"]),
            )
        )

    if hit_ids:

        async def _bump_hits() -> None:
            try:
                for rid in hit_ids:
                    await db.execute(
                        "UPDATE golden_qa SET hit_count = hit_count + 1 WHERE id = ?",
                        (rid,),
                        commit=True,
                    )
            except Exception as exc:  # noqa: BLE001
                logger.warning("golden-qa: failed to increment hit_count: %s", exc)

        if schedule_bg is not None:
            schedule_bg(_bump_hits())
        else:
            await _bump_hits()

    return ordered
