"""Live Markdown KB document CRUD & vector reindexing (parity with src/rag/kb-admin.ts)."""

from __future__ import annotations

import asyncio
import contextlib
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field

from app.cache.exact_cache import EXACT_CACHE_KV_NAMESPACE, KV_KB_VERSION_KEY
from app.llm.types import EmbeddingAdapter
from app.rag.chunker import (
    ChunkOptions,
    KbCategory,
    KbLang,
    chunk_markdown_document,
    sha256_hex,
)
from app.rag.retriever import KB_VECTOR_NAMESPACE
from app.rag.vietnamese import fold_vietnamese
from app.storage.db import Database
from app.storage.kv_store import KVStore
from app.storage.vector_store import VectorRecord, VectorStore

MAX_KB_DOC_CONTENT_CHARS = 200_000
_SOURCE_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:-]{1,95}$")


def validate_kb_source_id(raw_source_id: str) -> str:
    source_id = raw_source_id.strip()
    if not _SOURCE_ID_RE.match(source_id):
        raise ValueError("Invalid sourceId format")
    return source_id


class UpsertKbDocInput(BaseModel):
    name: str = Field(..., min_length=1, max_length=160)
    lang: KbLang = "bilingual"
    category: KbCategory = "general"
    content: str = Field(..., min_length=1, max_length=MAX_KB_DOC_CONTENT_CHARS)


@dataclass(slots=True)
class KbDocSummary:
    source_id: str
    provider: str
    name: str
    lang: KbLang
    category: KbCategory
    modified_time: str | None
    chunk_count: int
    synced_at: str
    has_raw_content: bool

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "sourceId": self.source_id,
            "provider": self.provider,
            "name": self.name,
            "lang": self.lang,
            "category": self.category,
            "modifiedTime": self.modified_time,
            "chunkCount": self.chunk_count,
            "syncedAt": self.synced_at,
            "hasRawContent": self.has_raw_content,
        }


@dataclass(slots=True)
class KbDocDetail(KbDocSummary):
    content: str
    reconstructed: bool

    def to_api_dict(self) -> dict[str, Any]:
        base = KbDocSummary.to_api_dict(self)
        base["content"] = self.content
        base["reconstructed"] = self.reconstructed
        return base


@dataclass(slots=True)
class UpsertKbDocResult:
    source_id: str
    name: str
    lang: KbLang
    category: KbCategory
    chunk_count: int
    kb_version: str

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "sourceId": self.source_id,
            "name": self.name,
            "lang": self.lang,
            "category": self.category,
            "chunkCount": self.chunk_count,
            "kbVersion": self.kb_version,
        }


@dataclass(slots=True)
class DeleteKbDocResult:
    deleted: bool
    deleted_chunks: int
    kb_version: str

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "deleted": self.deleted,
            "deletedChunks": self.deleted_chunks,
            "kbVersion": self.kb_version,
        }


def _iso_utc(dt: datetime | None = None) -> str:
    return (dt or datetime.now(UTC)).isoformat().replace("+00:00", "Z")


async def recompute_and_bump_kb_version(
    db: Database,
    kv: KVStore,
    now: datetime | None = None,
) -> str:
    """Recompute order-independent 12-char kb_version across all kb_sources and update DB + KV."""
    rows = await db.fetchall(
        "SELECT source_id, content_hash FROM kb_sources ORDER BY source_id ASC"
    )
    seed = "\n".join(f"{r['source_id']}:{r['content_hash']}" for r in rows)
    kb_version = sha256_hex(seed or "empty")[:12]
    iso = _iso_utc(now)

    await db.execute(
        """
        INSERT INTO kb_meta (key, value, updated_at)
        VALUES ('kb_version', ?, ?)
        ON CONFLICT(key) DO UPDATE SET
          value = excluded.value,
          updated_at = excluded.updated_at
        """,
        (kb_version, iso),
        commit=True,
    )
    await kv.put(EXACT_CACHE_KV_NAMESPACE, KV_KB_VERSION_KEY, kb_version)
    return kb_version


async def list_kb_docs(db: Database) -> list[KbDocSummary]:
    async def fetch_raw_ids() -> set[str]:
        try:
            rows = await db.fetchall("SELECT source_id FROM kb_documents")
            return {str(r["source_id"]) for r in rows}
        except Exception:  # noqa: BLE001
            return set()

    source_rows, raw_set = await asyncio.gather(
        db.fetchall(
            """
            SELECT source_id, provider, name, lang, category, modified_time, chunk_count, synced_at
            FROM kb_sources
            ORDER BY name ASC
            """
        ),
        fetch_raw_ids(),
    )

    return [
        KbDocSummary(
            source_id=str(r["source_id"]),
            provider=str(r["provider"]),
            name=str(r["name"]),
            lang=r["lang"],
            category=r["category"],
            modified_time=r["modified_time"],
            chunk_count=int(r["chunk_count"]),
            synced_at=str(r["synced_at"]),
            has_raw_content=str(r["source_id"]) in raw_set,
        )
        for r in source_rows
    ]


async def get_kb_doc(db: Database, source_id: str) -> KbDocDetail | None:
    source = await db.fetchone(
        """
        SELECT source_id, provider, name, lang, category, modified_time, chunk_count, synced_at
        FROM kb_sources
        WHERE source_id = ?
        """,
        (source_id,),
    )
    if source is None:
        return None

    raw_row = None
    try:
        raw_row = await db.fetchone(
            "SELECT raw_content FROM kb_documents WHERE source_id = ?",
            (source_id,),
        )
    except Exception:  # noqa: BLE001
        raw_row = None

    if raw_row is not None and raw_row.get("raw_content") is not None:
        return KbDocDetail(
            source_id=str(source["source_id"]),
            provider=str(source["provider"]),
            name=str(source["name"]),
            lang=source["lang"],
            category=source["category"],
            modified_time=source["modified_time"],
            chunk_count=int(source["chunk_count"]),
            synced_at=str(source["synced_at"]),
            has_raw_content=True,
            content=str(raw_row["raw_content"]),
            reconstructed=False,
        )

    chunk_rows = await db.fetchall(
        "SELECT title, content FROM kb_chunks WHERE source_id = ? ORDER BY id ASC",
        (source_id,),
    )
    reconstructed = "\n\n".join(
        f"## {ch['title']}\n\n{ch['content']}" if ch.get("title") else str(ch["content"])
        for ch in chunk_rows
    )
    return KbDocDetail(
        source_id=str(source["source_id"]),
        provider=str(source["provider"]),
        name=str(source["name"]),
        lang=source["lang"],
        category=source["category"],
        modified_time=source["modified_time"],
        chunk_count=int(source["chunk_count"]),
        synced_at=str(source["synced_at"]),
        has_raw_content=False,
        content=reconstructed,
        reconstructed=True,
    )


async def upsert_kb_doc(
    db: Database,
    kv: KVStore,
    vector_store: VectorStore,
    embeddings: EmbeddingAdapter,
    *,
    source_id: str,
    name: str,
    lang: KbLang,
    category: KbCategory,
    content: str,
    now: datetime | None = None,
    namespace: str = KB_VECTOR_NAMESPACE,
) -> UpsertKbDocResult:
    iso = _iso_utc(now)

    existing_source = await db.fetchone(
        "SELECT provider FROM kb_sources WHERE source_id = ?",
        (source_id,),
    )
    old_chunk_rows = await db.fetchall(
        "SELECT id FROM kb_chunks WHERE source_id = ?",
        (source_id,),
    )
    old_chunk_ids = [str(r["id"]) for r in old_chunk_rows]

    chunked = chunk_markdown_document(
        content,
        source_id=source_id,
        name=name,
        lang=lang,
        category=category,
        options=ChunkOptions(kb_version="pending"),
    )

    # Embed before modifying DB so embedding failure never wipes existing chunks
    vectors: list[list[float]] = []
    if chunked.chunks:
        vectors = await embeddings.embed([f"{ch.title}\n\n{ch.content}" for ch in chunked.chunks])

    provider = str(existing_source["provider"]) if existing_source else "admin"
    await db.execute(
        """
        INSERT INTO kb_sources
          (source_id, provider, name, mime_type, lang, category, modified_time, content_hash, chunk_count, synced_at)
        VALUES (?, ?, ?, 'text/markdown', ?, ?, ?, ?, ?, ?)
        ON CONFLICT(source_id) DO UPDATE SET
          name = excluded.name,
          lang = excluded.lang,
          category = excluded.category,
          modified_time = excluded.modified_time,
          content_hash = excluded.content_hash,
          chunk_count = excluded.chunk_count,
          synced_at = excluded.synced_at
        """,
        (
            source_id,
            provider,
            name,
            lang,
            category,
            iso,
            chunked.doc_hash,
            len(chunked.chunks),
            iso,
        ),
        commit=True,
    )

    await db.execute(
        """
        INSERT INTO kb_documents (source_id, raw_content, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(source_id) DO UPDATE SET
          raw_content = excluded.raw_content,
          updated_at = excluded.updated_at
        """,
        (source_id, content, iso),
        commit=True,
    )

    kb_version = await recompute_and_bump_kb_version(db, kv, now=now)

    await db.execute("DELETE FROM kb_chunks WHERE source_id = ?", (source_id,))
    if chunked.chunks:
        await db.executemany(
            """
            INSERT INTO kb_chunks
              (id, source_id, doc_id, lang, category, title, content, title_folded, content_folded, content_hash, token_count, kb_version)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    ch.id,
                    ch.source_id,
                    ch.doc_id,
                    ch.lang,
                    ch.category,
                    ch.title,
                    ch.content,
                    fold_vietnamese(ch.title),
                    fold_vietnamese(ch.content),
                    ch.content_hash,
                    ch.token_count,
                    kb_version,
                )
                for ch in chunked.chunks
            ],
        )
    await db.commit()

    new_id_set = {ch.id for ch in chunked.chunks}
    stale_ids = [cid for cid in old_chunk_ids if cid not in new_id_set]
    if stale_ids:
        await vector_store.delete_by_ids(namespace, stale_ids)

    batch_size = 100
    for i in range(0, len(chunked.chunks), batch_size):
        batch = [
            VectorRecord(
                id=ch.id,
                values=vectors[i + offset],
                metadata={
                    "source_id": ch.source_id,
                    "doc_id": ch.doc_id,
                    "lang": ch.lang,
                    "category": ch.category,
                    "title": ch.title,
                },
            )
            for offset, ch in enumerate(chunked.chunks[i : i + batch_size])
        ]
        await vector_store.upsert(namespace, batch)

    return UpsertKbDocResult(
        source_id=source_id,
        name=name,
        lang=lang,
        category=category,
        chunk_count=len(chunked.chunks),
        kb_version=kb_version,
    )


async def delete_kb_doc(
    db: Database,
    kv: KVStore,
    vector_store: VectorStore,
    *,
    source_id: str,
    now: datetime | None = None,
    namespace: str = KB_VECTOR_NAMESPACE,
) -> DeleteKbDocResult:
    existing = await db.fetchone(
        "SELECT source_id FROM kb_sources WHERE source_id = ?",
        (source_id,),
    )
    if existing is None:
        kb_version = await recompute_and_bump_kb_version(db, kv, now=now)
        return DeleteKbDocResult(deleted=False, deleted_chunks=0, kb_version=kb_version)

    chunk_rows = await db.fetchall(
        "SELECT id FROM kb_chunks WHERE source_id = ?",
        (source_id,),
    )
    chunk_ids = [str(r["id"]) for r in chunk_rows]
    if chunk_ids:
        await vector_store.delete_by_ids(namespace, chunk_ids)

    await db.execute("DELETE FROM kb_chunks WHERE source_id = ?", (source_id,))
    with contextlib.suppress(Exception):
        await db.execute("DELETE FROM kb_documents WHERE source_id = ?", (source_id,))
    await db.execute("DELETE FROM kb_sources WHERE source_id = ?", (source_id,), commit=True)

    kb_version = await recompute_and_bump_kb_version(db, kv, now=now)
    return DeleteKbDocResult(deleted=True, deleted_chunks=len(chunk_ids), kb_version=kb_version)
