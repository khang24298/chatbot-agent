"""Hybrid RAG retriever: parallel SQLite FTS5 BM25 + VectorStore cosine -> RRF (k=60)."""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from app.identity import Principal
from app.llm.types import EmbeddingAdapter, RetrievedChunk
from app.rag.chunker import KbCategory, KbLang
from app.rag.vietnamese import build_vietnamese_fts_query
from app.storage.db import Database
from app.storage.vector_store import VectorMatch, VectorStore

logger = logging.getLogger(__name__)

KB_VECTOR_NAMESPACE = "kb"
DEFAULT_RRF_K = 60
DEFAULT_CANDIDATE_LIMIT = 10
DEFAULT_TOP_K = 4
DEFAULT_MAX_CONTEXT_TOKENS = 1200

SearchMode = Literal["hybrid", "vector", "fts"]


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
    return build_vietnamese_fts_query(raw_query)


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
    policy_ids: Sequence[str],
    lang: KbLang | None = None,
    category: KbCategory | None = None,
) -> list[RankedCandidate]:
    fts_query = build_fts_query(query)
    if not fts_query:
        return []

    conditions = ["kb_chunks_fts MATCH ?", f"c.policy_id IN ({_placeholders(policy_ids)})"]
    params: list[Any] = [fts_query, *policy_ids]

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
          bm25(kb_chunks_fts, 2.0, 1.0, 2.0, 1.0) AS rank
        FROM kb_chunks_fts
        INNER JOIN kb_chunks c ON c.rowid = kb_chunks_fts.rowid
        WHERE {" AND ".join(conditions)}
        ORDER BY rank ASC
        LIMIT ?
    """
    rows = await db.fetchall(sql, params)
    return [RankedCandidate(chunk=_row_to_chunk(row), rank=idx + 1) for idx, row in enumerate(rows)]


def _placeholders(values: Sequence[str]) -> str:
    return ", ".join("?" for _ in values)


async def _hydrate_chunks_by_ids(
    db: Database, ids: Sequence[str], policy_ids: Sequence[str]
) -> dict[str, RetrievedChunk]:
    """Load chunks from the source of truth, dropping any the caller may not read."""
    if not ids or not policy_ids:
        return {}
    rows = await db.fetchall(
        f"""
        SELECT id, source_id, doc_id, lang, category, title, content, token_count
        FROM kb_chunks
        WHERE id IN ({_placeholders(ids)}) AND policy_id IN ({_placeholders(policy_ids)})
        """,
        [*ids, *policy_ids],
    )
    return {str(row["id"]): _row_to_chunk(row) for row in rows}


async def resolve_policy_namespaces(
    db: Database, policy_ids: Sequence[str]
) -> dict[str, list[str]]:
    """Group policy IDs by their configured knowledge_bases.vector_namespace (default 'kb')."""
    unique_ids = sorted(set(policy_ids))
    if not unique_ids:
        return {}
    rows = await db.fetchall(
        f"SELECT id, vector_namespace FROM knowledge_bases WHERE id IN ({_placeholders(unique_ids)})",
        unique_ids,
    )
    ns_by_id = {str(row["id"]): str(row["vector_namespace"] or KB_VECTOR_NAMESPACE) for row in rows}
    grouped: dict[str, list[str]] = {}
    for pid in unique_ids:
        ns = ns_by_id.get(pid, KB_VECTOR_NAMESPACE)
        grouped.setdefault(ns, []).append(pid)
    return grouped


async def _query_namespace_matches(
    vector_store: VectorStore,
    vector: list[float],
    limit: int,
    namespace: str,
    policy_ids: Sequence[str],
    lang: KbLang | None = None,
    category: KbCategory | None = None,
) -> list[VectorMatch]:
    flt: dict[str, Any] = {"policy_id": {"$in": list(policy_ids)}}
    if lang and lang != "bilingual":
        flt["lang"] = {"$in": [lang, "bilingual"]}
    if category:
        flt["category"] = category

    return await vector_store.query(
        vector=vector,
        namespace=namespace,
        top_k=limit,
        filter=flt,
    )


async def _run_vector_search(
    db: Database,
    vector_store: VectorStore,
    vector: list[float],
    limit: int,
    namespace: str | None,
    policy_ids: Sequence[str],
    lang: KbLang | None = None,
    category: KbCategory | None = None,
) -> list[RankedCandidate]:
    if namespace is not None:
        ns_map: dict[str, list[str]] = {namespace: list(policy_ids)}
    else:
        ns_map = await resolve_policy_namespaces(db, policy_ids)

    if not ns_map:
        return []

    if len(ns_map) == 1:
        only_ns, only_pids = next(iter(ns_map.items()))
        matches = await _query_namespace_matches(
            vector_store,
            vector,
            limit,
            namespace=only_ns,
            policy_ids=only_pids,
            lang=lang,
            category=category,
        )
    else:

        async def _safe_query(ns: str, pids: Sequence[str]) -> list[VectorMatch]:
            try:
                return await _query_namespace_matches(
                    vector_store,
                    vector,
                    limit,
                    namespace=ns,
                    policy_ids=pids,
                    lang=lang,
                    category=category,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("hybrid_search: VectorStore namespace %r failed: %s", ns, exc)
                return []

        per_ns = await asyncio.gather(*(_safe_query(ns, pids) for ns, pids in ns_map.items()))
        merged: list[VectorMatch] = [m for batch in per_ns for m in batch]
        merged.sort(key=lambda m: (-float(m.score), m.id))
        # Deduplicate by chunk id while preserving highest-scoring match.
        seen: set[str] = set()
        matches = []
        for match in merged:
            if match.id in seen:
                continue
            seen.add(match.id)
            matches.append(match)
            if len(matches) >= limit:
                break

    if not matches:
        return []

    hydrated = await _hydrate_chunks_by_ids(db, [m.id for m in matches], policy_ids)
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
    principal: Principal,
    embeddings: EmbeddingAdapter | None = None,
    lang: KbLang | None = None,
    category: KbCategory | None = None,
    query_vector: list[float] | None = None,
    top_k: int = DEFAULT_TOP_K,
    max_tokens: int = DEFAULT_MAX_CONTEXT_TOKENS,
    candidate_limit: int = DEFAULT_CANDIDATE_LIMIT,
    rrf_k: int = DEFAULT_RRF_K,
    namespace: str | None = None,
    search_mode: SearchMode = "hybrid",
) -> HybridSearchResult:
    """Execute SQLite FTS5 BM25 and VectorStore cosine search in parallel and fuse with RRF."""
    resolved_vector: list[float] | None = query_vector
    policy_ids = sorted(principal.policy_ids)
    if not policy_ids:
        return HybridSearchResult(
            chunks=[], query_vector=resolved_vector, total_tokens=0, fts_count=0, vec_count=0
        )

    async def fts_branch() -> list[RankedCandidate]:
        if search_mode == "vector":
            return []
        try:
            return await _run_fts_search(
                db, query, candidate_limit, policy_ids, lang=lang, category=category
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("hybrid_search: FTS5 branch failed: %s", exc)
            return []

    async def vec_branch() -> list[RankedCandidate]:
        nonlocal resolved_vector
        if search_mode == "fts":
            return []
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
                policy_ids=policy_ids,
                lang=lang,
                category=category,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("hybrid_search: VectorStore branch failed: %s", exc)
            return []

    fts_ranked, vec_ranked = await asyncio.gather(fts_branch(), vec_branch())
    fused = rrf_fuse(fts_ranked, vec_ranked, k=rrf_k)
    # The FTS rows may predate a policy change made while the query was being embedded.
    readable = await _hydrate_chunks_by_ids(db, [ch.id for ch in fused], policy_ids)
    fused = [ch for ch in fused if ch.id in readable]
    selected, total_tokens = _apply_token_budget(fused, top_k=top_k, max_tokens=max_tokens)

    return HybridSearchResult(
        chunks=selected,
        query_vector=resolved_vector,
        total_tokens=total_tokens,
        fts_count=len(fts_ranked),
        vec_count=len(vec_ranked),
    )
