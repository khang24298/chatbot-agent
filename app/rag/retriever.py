"""Hybrid RAG retriever: parallel SQLite FTS5 BM25 + VectorStore cosine -> RRF (k=60)."""

from __future__ import annotations

import asyncio
import logging
import math
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from app.llm.types import EmbeddingAdapter, RetrievedChunk
from app.rag.chunker import KbCategory, KbLang
from app.storage.db import Database
from app.storage.vector_store import VectorStore

logger = logging.getLogger(__name__)

KB_VECTOR_NAMESPACE = "kb"
DEFAULT_RRF_K = 60
DEFAULT_CANDIDATE_LIMIT = 10
DEFAULT_TOP_K = 4
DEFAULT_MAX_CONTEXT_TOKENS = 1200

_FTS_STOPWORDS: frozenset[str] = frozenset(
    {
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
        "cua",
        "cho",
        "voi",
        "nhu",
        "la",
        "va",
        "co",
        "khong",
        "duoc",
        "trong",
    }
)

_TOKEN_RE = re.compile(r"\w+", re.UNICODE)


@dataclass(slots=True)
class RankedCandidate:
    chunk: RetrievedChunk
    rank: int  # 1-indexed


@dataclass(slots=True)
class HybridSearchResult:
    chunks: list[RetrievedChunk]
    total_tokens: int
    fts_count: int
    vec_count: int
    query_vector: list[float] | None = None


def build_fts_query(raw_query: str) -> str:
    """Convert raw user query into a safe SQLite FTS5 MATCH OR-expression over quoted tokens."""
    normalized = unicodedata.normalize("NFC", raw_query).strip()
    if not normalized:
        return ""

    raw_tokens = _TOKEN_RE.findall(normalized)
    seen: set[str] = set()
    kept: list[str] = []

    for token in raw_tokens:
        lower = token.lower()
        if len(lower) < 2 and not lower.isdigit():
            continue
        if lower in seen:
            continue
        seen.add(lower)
        kept.append(token)

    filtered = [t for t in kept if t.lower() not in _FTS_STOPWORDS]
    final_tokens = (filtered if filtered else kept)[:12]
    if not final_tokens:
        return ""

    return " OR ".join(f'"{t.replace(chr(34), chr(34) * 2)}"' for t in final_tokens)


def rrf_fuse(
    fts_ranked: Sequence[RankedCandidate],
    vec_ranked: Sequence[RankedCandidate],
    k: int = DEFAULT_RRF_K,
) -> list[RetrievedChunk]:
    """Reciprocal Rank Fusion (RRF): score(d) = sum(1 / (k + rank_i))."""
    by_id: dict[str, dict[str, Any]] = {}

    for item in fts_ranked:
        contrib = 1.0 / (k + item.rank)
        existing = by_id.get(item.chunk.id)
        if existing is not None:
            existing["score"] += contrib
            existing["fts_rank"] = item.rank
        else:
            by_id[item.chunk.id] = {
                "chunk": item.chunk,
                "score": contrib,
                "fts_rank": item.rank,
                "vec_rank": None,
            }

    for item in vec_ranked:
        contrib = 1.0 / (k + item.rank)
        existing = by_id.get(item.chunk.id)
        if existing is not None:
            existing["score"] += contrib
            existing["vec_rank"] = item.rank
        else:
            by_id[item.chunk.id] = {
                "chunk": item.chunk,
                "score": contrib,
                "fts_rank": None,
                "vec_rank": item.rank,
            }

    def sort_key(entry: dict[str, Any]) -> tuple[float, float, str]:
        fts_r = entry["fts_rank"] if entry["fts_rank"] is not None else math.inf
        vec_r = entry["vec_rank"] if entry["vec_rank"] is not None else math.inf
        return (-float(entry["score"]), min(fts_r, vec_r), str(entry["chunk"].id))

    ordered = sorted(by_id.values(), key=sort_key)
    fused: list[RetrievedChunk] = []
    for entry in ordered:
        ch: RetrievedChunk = entry["chunk"]
        sources: dict[str, int] = {}
        if entry["fts_rank"] is not None:
            sources["ftsRank"] = int(entry["fts_rank"])
        if entry["vec_rank"] is not None:
            sources["vecRank"] = int(entry["vec_rank"])
        fused.append(
            RetrievedChunk(
                id=ch.id,
                source_id=ch.source_id,
                doc_id=ch.doc_id,
                lang=ch.lang,
                category=ch.category,
                title=ch.title,
                content=ch.content,
                score=round(float(entry["score"]), 6),
                token_count=ch.token_count,
                sources=sources,
            )
        )
    return fused


def _row_to_chunk(row: dict[str, Any]) -> RetrievedChunk:
    return RetrievedChunk(
        id=str(row["id"]),
        source_id=str(row["source_id"]),
        doc_id=str(row["doc_id"]),
        lang=str(row["lang"]),
        category=str(row["category"]),
        title=str(row["title"]),
        content=str(row["content"]),
        score=0.0,
        token_count=int(row["token_count"]),
    )


async def _run_fts_search(
    db: Database,
    query: str,
    limit: int,
    lang: KbLang | None = None,
    category: KbCategory | None = None,
) -> list[RankedCandidate]:
    fts_query = build_fts_query(query)
    if not fts_query:
        return []

    conditions = ["kb_chunks_fts MATCH ?"]
    params: list[Any] = [fts_query]

    if lang and lang != "bilingual":
        conditions.append("(c.lang = ? OR c.lang = 'bilingual')")
        params.append(lang)
    if category:
        conditions.append("c.category = ?")
        params.append(category)

    params.append(limit)
    sql = f"""
        SELECT
          c.id,
          c.source_id,
          c.doc_id,
          c.lang,
          c.category,
          c.title,
          c.content,
          c.token_count,
          bm25(kb_chunks_fts, 2.0, 1.0) AS rank
        FROM kb_chunks_fts
        INNER JOIN kb_chunks c ON c.rowid = kb_chunks_fts.rowid
        WHERE {" AND ".join(conditions)}
        ORDER BY rank ASC
        LIMIT ?
    """
    rows = await db.fetchall(sql, params)
    return [RankedCandidate(chunk=_row_to_chunk(row), rank=idx + 1) for idx, row in enumerate(rows)]


async def _hydrate_chunks_by_ids(db: Database, ids: Sequence[str]) -> dict[str, RetrievedChunk]:
    if not ids:
        return {}
    placeholders = ", ".join("?" for _ in ids)
    rows = await db.fetchall(
        f"""
        SELECT id, source_id, doc_id, lang, category, title, content, token_count
        FROM kb_chunks
        WHERE id IN ({placeholders})
        """,
        list(ids),
    )
    return {str(row["id"]): _row_to_chunk(row) for row in rows}


async def _run_vector_search(
    db: Database,
    vector_store: VectorStore,
    vector: list[float],
    limit: int,
    namespace: str,
    lang: KbLang | None = None,
    category: KbCategory | None = None,
) -> list[RankedCandidate]:
    flt: dict[str, Any] = {}
    if lang and lang != "bilingual":
        flt["lang"] = {"$in": [lang, "bilingual"]}
    if category:
        flt["category"] = category

    matches = await vector_store.query(
        vector=vector,
        namespace=namespace,
        top_k=limit,
        filter=flt if flt else None,
    )
    if not matches:
        return []

    hydrated = await _hydrate_chunks_by_ids(db, [m.id for m in matches])
    ranked: list[RankedCandidate] = []
    for idx, match in enumerate(matches):
        chunk = hydrated.get(match.id)
        if chunk is not None:
            ranked.append(RankedCandidate(chunk=chunk, rank=idx + 1))
    return ranked


def _apply_token_budget(
    candidates: Sequence[RetrievedChunk],
    top_k: int,
    max_tokens: int,
) -> tuple[list[RetrievedChunk], int]:
    selected: list[RetrievedChunk] = []
    total_tokens = 0
    for chunk in candidates:
        if len(selected) >= top_k:
            break
        chunk_tokens = max(1, chunk.token_count)
        if selected and total_tokens + chunk_tokens > max_tokens:
            continue
        selected.append(chunk)
        total_tokens += chunk_tokens
    return selected, total_tokens


async def hybrid_search(
    db: Database,
    vector_store: VectorStore,
    query: str,
    *,
    embeddings: EmbeddingAdapter | None = None,
    lang: KbLang | None = None,
    category: KbCategory | None = None,
    query_vector: list[float] | None = None,
    top_k: int = DEFAULT_TOP_K,
    max_tokens: int = DEFAULT_MAX_CONTEXT_TOKENS,
    candidate_limit: int = DEFAULT_CANDIDATE_LIMIT,
    rrf_k: int = DEFAULT_RRF_K,
    namespace: str = KB_VECTOR_NAMESPACE,
) -> HybridSearchResult:
    """Execute SQLite FTS5 BM25 and VectorStore cosine search in parallel and fuse with RRF."""
    resolved_vector: list[float] | None = query_vector

    async def fts_branch() -> list[RankedCandidate]:
        try:
            return await _run_fts_search(db, query, candidate_limit, lang=lang, category=category)
        except Exception as exc:  # noqa: BLE001
            logger.warning("hybrid_search: FTS5 branch failed: %s", exc)
            return []

    async def vec_branch() -> list[RankedCandidate]:
        nonlocal resolved_vector
        try:
            if not resolved_vector and embeddings is not None:
                resolved_vector = await embeddings.embed_one(query)
            if not resolved_vector:
                return []
            return await _run_vector_search(
                db,
                vector_store,
                resolved_vector,
                candidate_limit,
                namespace=namespace,
                lang=lang,
                category=category,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("hybrid_search: VectorStore branch failed: %s", exc)
            return []

    fts_ranked, vec_ranked = await asyncio.gather(fts_branch(), vec_branch())
    fused = rrf_fuse(fts_ranked, vec_ranked, k=rrf_k)
    selected, total_tokens = _apply_token_budget(fused, top_k=top_k, max_tokens=max_tokens)

    return HybridSearchResult(
        chunks=selected,
        query_vector=resolved_vector,
        total_tokens=total_tokens,
        fts_count=len(fts_ranked),
        vec_count=len(vec_ranked),
    )
