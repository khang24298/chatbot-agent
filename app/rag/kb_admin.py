"""Live Markdown KB document CRUD & vector reindexing (parity with src/rag/kb-admin.ts)."""

from __future__ import annotations

import asyncio
import contextlib
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.cache.exact_cache import EXACT_CACHE_KV_NAMESPACE, KV_KB_VERSION_KEY
from app.identity import PUBLIC_POLICY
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


INTERNAL_POLICY = "internal"
KNOWLEDGE_BASE_ID_PATTERN = r"^[a-z0-9][a-z0-9-]{0,39}$"

# The ID of the knowledge base the document is in.
AccessPolicy = Annotated[str, StringConstraints(pattern=KNOWLEDGE_BASE_ID_PATTERN)]


class UnknownKnowledgeBase(ValueError):
    """The document cannot be saved into a base that does not exist."""


async def _require_base(db: Database, base_id: str) -> None:
    """Must run inside the transaction that stores the document."""
    if not await db.fetchone("SELECT 1 FROM knowledge_bases WHERE id = ?", (base_id,)):
        raise UnknownKnowledgeBase(f'Knowledge base "{base_id}" does not exist')


async def get_kb_vector_namespace(db: Database, base_id: str) -> str:
    """Return the configured vector_namespace for a knowledge base, defaulting to 'kb'."""
    row = await db.fetchone(
        "SELECT vector_namespace FROM knowledge_bases WHERE id = ?",
        (base_id,),
    )
    if row is None or not row.get("vector_namespace"):
        return KB_VECTOR_NAMESPACE
    return str(row["vector_namespace"])


def validate_kb_source_id(raw_source_id: str) -> str:
    source_id = raw_source_id.strip()
    if not _SOURCE_ID_RE.match(source_id):
        raise ValueError("Invalid sourceId format")
    return source_id


class UpsertKbDocInput(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(..., min_length=1, max_length=160)
    lang: KbLang = "bilingual"
    category: KbCategory = "general"
    content: str = Field(..., min_length=1, max_length=MAX_KB_DOC_CONTENT_CHARS)
    # None keeps the policy an existing document already has.
    access_policy: AccessPolicy | None = Field(default=None, alias="accessPolicy")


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
    access_policy: str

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
            "accessPolicy": self.access_policy,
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
    access_policy: str

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "sourceId": self.source_id,
            "name": self.name,
            "lang": self.lang,
            "category": self.category,
            "chunkCount": self.chunk_count,
            "kbVersion": self.kb_version,
            "accessPolicy": self.access_policy,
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


def iso_utc(dt: datetime | None = None) -> str:
    return (dt or datetime.now(UTC)).isoformat().replace("+00:00", "Z")


def version_hash(source_row: dict[str, Any]) -> str:
    """Content hash as it enters kb_version. Public documents keep their bare hash."""
    policy = str(source_row["policy_id"])
    content_hash = str(source_row["content_hash"])
    return content_hash if policy == PUBLIC_POLICY else f"{content_hash}:{policy}"


async def publish_kb_version(db: Database, kv: KVStore) -> None:
    """Copy the committed kb_version to KV, repeating if another writer moved it meanwhile."""
    published: str | None = None
    for _ in range(3):
        row = await db.fetchone("SELECT value FROM kb_meta WHERE key = 'kb_version'")
        if row is None or str(row["value"]) == published:
            return
        published = str(row["value"])
        await kv.put(EXACT_CACHE_KV_NAMESPACE, KV_KB_VERSION_KEY, published)


async def retire_published_kb_version(kv: KVStore) -> None:
    """Call before a write that can revoke read access.

    Readers prefer the KV copy, so dropping it first makes them follow the database from the
    moment of commit instead of serving answers cached under the old version.
    """
    await kv.delete(EXACT_CACHE_KV_NAMESPACE, KV_KB_VERSION_KEY)


async def sync_vector_policies(
    db: Database, vector_store: VectorStore, source_id: str, namespace: str = KB_VECTOR_NAMESPACE
) -> None:
    """Align a source's vector metadata with the policy stored on its chunks."""
    rows = await db.fetchall(
        "SELECT id, policy_id FROM kb_chunks WHERE source_id = ?", (source_id,)
    )
    by_policy: dict[str, list[str]] = {}
    for row in rows:
        by_policy.setdefault(str(row["policy_id"]), []).append(str(row["id"]))
    for policy, ids in by_policy.items():
        await vector_store.set_metadata(namespace, ids, {"policy_id": policy})


async def _store_kb_version(db: Database, now: datetime | None = None) -> str:
    """Recompute kb_version into kb_meta. Must run inside the caller's transaction."""
    rows = await db.fetchall(
        "SELECT source_id, content_hash, policy_id FROM kb_sources ORDER BY source_id ASC"
    )
    # Cached answers are keyed by this version, so a policy change must alter it.
    seed = "\n".join(f"{r['source_id']}:{version_hash(r)}" for r in rows)
    kb_version = sha256_hex(seed or "empty")[:12]
    iso = iso_utc(now)

    await db.execute(
        """
        INSERT INTO kb_meta (key, value, updated_at)
        VALUES ('kb_version', ?, ?)
        ON CONFLICT(key) DO UPDATE SET
          value = excluded.value,
          updated_at = excluded.updated_at
        """,
        (kb_version, iso),
    )
    return kb_version


async def recompute_and_bump_kb_version(
    db: Database,
    kv: KVStore,
    now: datetime | None = None,
) -> str:
    """Recompute order-independent 12-char kb_version across all kb_sources and update DB + KV."""
    async with db.transaction():
        kb_version = await _store_kb_version(db, now)
    await publish_kb_version(db, kv)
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
            SELECT source_id, provider, name, lang, category, modified_time, chunk_count, synced_at,
                   policy_id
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
            access_policy=str(r["policy_id"]),
        )
        for r in source_rows
    ]


async def get_kb_doc(db: Database, source_id: str) -> KbDocDetail | None:
    source = await db.fetchone(
        """
        SELECT source_id, provider, name, lang, category, modified_time, chunk_count, synced_at,
               policy_id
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
            access_policy=str(source["policy_id"]),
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
        access_policy=str(source["policy_id"]),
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
    access_policy: AccessPolicy | None = None,
    now: datetime | None = None,
    namespace: str | None = None,
) -> UpsertKbDocResult:
    iso = iso_utc(now)

    existing_source = await db.fetchone(
        "SELECT provider, policy_id FROM kb_sources WHERE source_id = ?",
        (source_id,),
    )
    old_policy = str(existing_source["policy_id"]) if existing_source is not None else None
    old_namespace = (
        namespace or await get_kb_vector_namespace(db, old_policy)
        if old_policy is not None
        else None
    )
    if access_policy is not None and existing_source is not None:
        current = await get_kb_doc(db, source_id)
        if (
            current is not None
            and current.access_policy != access_policy
            and (current.name, current.lang, current.category, current.content)
            == (name, lang, category, content)
        ):
            new_namespace = namespace or await get_kb_vector_namespace(db, access_policy)
            if old_namespace == new_namespace:
                return await _change_policy(
                    db, kv, vector_store, source_id, access_policy, now=now, namespace=new_namespace
                )
            # Moving across vector namespaces falls through to re-upsert into new_namespace
            # and remove old vectors from old_namespace cleanly.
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
    await retire_published_kb_version(kv)
    async with db.transaction():
        # Read inside the transaction: the policy may have changed while we were embedding.
        policy = access_policy or await _current_policy(db, source_id)
        await _require_base(db, policy)
        await db.execute(
            """
            INSERT INTO kb_sources
              (source_id, provider, name, mime_type, lang, category, modified_time, content_hash, chunk_count, synced_at, policy_id)
            VALUES (?, ?, ?, 'text/markdown', ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_id) DO UPDATE SET
              policy_id = excluded.policy_id,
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
                policy,
            ),
        )
        await db.execute("DELETE FROM kb_retained_policies WHERE source_id = ?", (source_id,))

        await db.execute(
            """
            INSERT INTO kb_documents (source_id, raw_content, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(source_id) DO UPDATE SET
              raw_content = excluded.raw_content,
              updated_at = excluded.updated_at
            """,
            (source_id, content, iso),
        )

        kb_version = await _store_kb_version(db, now)

        await db.execute("DELETE FROM kb_chunks WHERE source_id = ?", (source_id,))
        if chunked.chunks:
            await db.executemany(
                """
                INSERT INTO kb_chunks
                  (id, source_id, doc_id, lang, category, title, content, title_folded, content_folded, content_hash, token_count, kb_version, policy_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                        policy,
                    )
                    for ch in chunked.chunks
                ],
            )
    await publish_kb_version(db, kv)

    target_namespace = namespace or await get_kb_vector_namespace(db, policy)
    if old_namespace is not None and old_namespace != target_namespace:
        if old_chunk_ids:
            await vector_store.delete_by_ids(old_namespace, old_chunk_ids)
    else:
        new_id_set = {ch.id for ch in chunked.chunks}
        stale_ids = [cid for cid in old_chunk_ids if cid not in new_id_set]
        if stale_ids:
            await vector_store.delete_by_ids(target_namespace, stale_ids)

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
                    "policy_id": policy,
                },
            )
            for offset, ch in enumerate(chunked.chunks[i : i + batch_size])
        ]
        await vector_store.upsert(target_namespace, batch)
    await sync_vector_policies(db, vector_store, source_id, target_namespace)

    return UpsertKbDocResult(
        source_id=source_id,
        name=name,
        lang=lang,
        category=category,
        chunk_count=len(chunked.chunks),
        kb_version=kb_version,
        access_policy=policy,
    )


async def get_saved_policy(db: Database, source_id: str) -> str | None:
    """Policy an existing or previously vanished document had."""
    row = await db.fetchone(
        """
        SELECT policy_id FROM kb_sources WHERE source_id = ?
        UNION ALL
        SELECT policy_id FROM kb_retained_policies WHERE source_id = ?
        """,
        (source_id, source_id),
    )
    return str(row["policy_id"]) if row else None


async def _current_policy(db: Database, source_id: str) -> str:
    """New documents are public."""
    return await get_saved_policy(db, source_id) or PUBLIC_POLICY


async def _change_policy(
    db: Database,
    kv: KVStore,
    vector_store: VectorStore,
    source_id: str,
    policy: AccessPolicy,
    *,
    now: datetime | None,
    namespace: str,
) -> UpsertKbDocResult:
    """Re-label a document without re-embedding. The database changes first: it is the authority."""
    iso = iso_utc(now)
    await retire_published_kb_version(kv)
    async with db.transaction():
        await _require_base(db, policy)
        await db.execute(
            "UPDATE kb_sources SET policy_id = ?, synced_at = ? WHERE source_id = ?",
            (policy, iso, source_id),
        )
        kb_version = await _store_kb_version(db, now)
        await db.execute(
            "UPDATE kb_chunks SET policy_id = ?, kb_version = ? WHERE source_id = ?",
            (policy, kb_version, source_id),
        )
    await publish_kb_version(db, kv)
    await sync_vector_policies(db, vector_store, source_id, namespace)

    source = await db.fetchone(
        "SELECT name, lang, category, chunk_count FROM kb_sources WHERE source_id = ?",
        (source_id,),
    )
    assert source is not None
    return UpsertKbDocResult(
        source_id=source_id,
        name=str(source["name"]),
        lang=source["lang"],
        category=source["category"],
        chunk_count=int(source["chunk_count"]),
        kb_version=kb_version,
        access_policy=policy,
    )


async def delete_kb_doc(
    db: Database,
    kv: KVStore,
    vector_store: VectorStore,
    *,
    source_id: str,
    now: datetime | None = None,
    namespace: str | None = None,
) -> DeleteKbDocResult:
    existing = await db.fetchone(
        "SELECT source_id, policy_id FROM kb_sources WHERE source_id = ?",
        (source_id,),
    )
    if existing is None:
        kb_version = await recompute_and_bump_kb_version(db, kv, now=now)
        return DeleteKbDocResult(deleted=False, deleted_chunks=0, kb_version=kb_version)

    target_namespace = namespace or await get_kb_vector_namespace(db, str(existing["policy_id"]))
    chunk_rows = await db.fetchall(
        "SELECT id FROM kb_chunks WHERE source_id = ?",
        (source_id,),
    )
    chunk_ids = [str(r["id"]) for r in chunk_rows]
    if chunk_ids:
        await vector_store.delete_by_ids(target_namespace, chunk_ids)

    await retire_published_kb_version(kv)
    async with db.transaction():
        await db.execute("DELETE FROM kb_retained_policies WHERE source_id = ?", (source_id,))
        await db.execute("DELETE FROM kb_chunks WHERE source_id = ?", (source_id,))
        with contextlib.suppress(Exception):
            await db.execute("DELETE FROM kb_documents WHERE source_id = ?", (source_id,))
        await db.execute("DELETE FROM kb_sources WHERE source_id = ?", (source_id,))
        kb_version = await _store_kb_version(db, now)
    await publish_kb_version(db, kv)
    return DeleteKbDocResult(deleted=True, deleted_chunks=len(chunk_ids), kb_version=kb_version)
