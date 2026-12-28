"""Knowledge bases. A base is a document policy, so agents are kept to their own documents by the
same check that guards internal ones (`hybrid_search`)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.identity import PUBLIC_POLICY
from app.llm.types import EmbeddingAdapter
from app.rag.kb_admin import (
    INTERNAL_POLICY,
    KNOWLEDGE_BASE_ID_PATTERN,
    get_kb_doc,
    iso_utc,
    upsert_kb_doc,
    validate_kb_source_id,
)
from app.rag.retriever import KB_VECTOR_NAMESPACE, resolve_policy_namespaces
from app.rag.vietnamese import fold_vietnamese
from app.storage.db import Database
from app.storage.kv_store import KVStore
from app.storage.vector_store import VectorStore

BUILTIN_BASES = frozenset({PUBLIC_POLICY, INTERNAL_POLICY})
_MAX_ID_CHARS = 40


class KnowledgeBaseError(ValueError):
    """The change is not possible; the message is shown to the admin."""


async def list_bases(db: Database) -> list[dict[str, Any]]:
    rows = await db.fetchall(
        """SELECT b.id, b.name, b.description, b.vector_namespace, b.embedding_model,
                  (SELECT COUNT(*) FROM kb_sources s WHERE s.policy_id = b.id) AS docs
           FROM knowledge_bases b
           ORDER BY b.id = ? DESC, b.id = ? DESC, b.name""",
        (PUBLIC_POLICY, INTERNAL_POLICY),
    )
    return [
        {
            "id": row["id"],
            "name": row["name"],
            "description": row["description"],
            "docCount": row["docs"],
            "builtin": row["id"] in BUILTIN_BASES,
            "assignable": row["id"] != INTERNAL_POLICY,
            "vectorNamespace": row["vector_namespace"] or KB_VECTOR_NAMESPACE,
            "embeddingModel": row["embedding_model"],
        }
        for row in rows
    ]


async def get_base_namespaces(db: Database, policy_ids: Sequence[str]) -> dict[str, list[str]]:
    """Map each distinct vector_namespace to the sorted policy_ids stored in it."""
    return await resolve_policy_namespaces(db, policy_ids)


def _slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", fold_vietnamese(name)).strip("-")
    return slug[: _MAX_ID_CHARS - 4].strip("-") or "kho"


async def _insert(
    db: Database,
    base_id: str,
    name: str,
    description: str,
    iso: str,
    *,
    vector_namespace: str = KB_VECTOR_NAMESPACE,
    embedding_model: str | None = None,
) -> None:
    await db.execute(
        """INSERT INTO knowledge_bases
             (id, name, description, vector_namespace, embedding_model, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (base_id, name, description, vector_namespace, embedding_model, iso, iso),
    )


async def create_base(
    db: Database,
    *,
    name: str,
    description: str,
    now: datetime,
    isolated_vector: bool = False,
    embedding_model: str | None = None,
) -> str:
    """Returns the new ID, made from the name."""
    cleaned_embedding = (
        embedding_model.strip() if embedding_model and embedding_model.strip() else None
    )
    async with db.transaction():
        # Also skip IDs of deleted bases that a returning document may still carry.
        taken = {
            row["id"]
            for row in await db.fetchall(
                """SELECT id FROM knowledge_bases UNION SELECT policy_id FROM kb_retained_policies
                   UNION SELECT policy_id FROM kb_sources"""
            )
        }
        slug = _slug(name)
        base_id = next(
            candidate
            for candidate in (slug, *(f"{slug}-{n}" for n in range(2, len(taken) + 3)))
            if candidate not in taken
        )
        vector_namespace = f"kb:{base_id}" if isolated_vector else KB_VECTOR_NAMESPACE
        await _insert(
            db,
            base_id,
            name,
            description,
            iso_utc(now),
            vector_namespace=vector_namespace,
            embedding_model=cleaned_embedding,
        )
    return base_id


async def ensure_base(db: Database, base_id: str, now: datetime) -> None:
    """For documents loaded from a folder named after the base."""
    if not re.fullmatch(KNOWLEDGE_BASE_ID_PATTERN, base_id):
        raise KnowledgeBaseError(f'"{base_id}" is not a valid ID: use a-z, 0-9 and "-"')
    async with db.transaction():
        if not await db.fetchone("SELECT 1 FROM knowledge_bases WHERE id = ?", (base_id,)):
            await _insert(db, base_id, base_id, "", iso_utc(now))


async def update_base(
    db: Database, base_id: str, *, name: str, description: str, now: datetime
) -> bool:
    cursor = await db.execute(
        "UPDATE knowledge_bases SET name = ?, description = ?, updated_at = ? WHERE id = ?",
        (name, description, iso_utc(now), base_id),
        commit=True,
    )
    return cursor.rowcount > 0


async def delete_base(db: Database, base_id: str) -> bool:
    """Only an empty base nobody reads: its documents must not end up somewhere by surprise."""
    if base_id in BUILTIN_BASES:
        raise KnowledgeBaseError("Built-in knowledge bases cannot be deleted")
    async with db.transaction():
        docs = await db.fetchone(
            "SELECT COUNT(*) AS n FROM kb_sources WHERE policy_id = ?", (base_id,)
        )
        if docs and docs["n"]:
            raise KnowledgeBaseError(f"Delete or move its {docs['n']} document(s) first")
        agents = await db.fetchall(
            """SELECT a.name FROM agent_knowledge_bases l JOIN agents a ON a.id = l.agent_id
               WHERE l.kb_id = ? ORDER BY a.name""",
            (base_id,),
        )
        if agents:
            raise KnowledgeBaseError(f"Still used by: {', '.join(a['name'] for a in agents)}")
        cursor = await db.execute("DELETE FROM knowledge_bases WHERE id = ?", (base_id,))
        return cursor.rowcount > 0


@dataclass(slots=True)
class CopyResult:
    copied: list[str] = field(default_factory=list)
    # Copied before; left alone because the copy may have been edited since.
    skipped: list[str] = field(default_factory=list)
    not_found: list[str] = field(default_factory=list)


async def copy_docs(
    db: Database,
    kv: KVStore,
    vector_store: VectorStore,
    embeddings: EmbeddingAdapter,
    *,
    base_id: str,
    source_ids: Sequence[str],
    now: datetime,
) -> CopyResult:
    """Fill a base with independent copies of documents from other bases."""
    if not await db.fetchone("SELECT 1 FROM knowledge_bases WHERE id = ?", (base_id,)):
        raise KnowledgeBaseError("Knowledge base not found")
    result = CopyResult()
    for source_id in source_ids:
        doc = await get_kb_doc(db, source_id)
        if doc is None:
            result.not_found.append(source_id)
            continue
        copy_id = f"{base_id}:{source_id}"
        try:
            validate_kb_source_id(copy_id)
        except ValueError:
            raise KnowledgeBaseError(f'"{source_id}" has too long an ID to copy') from None
        if await db.fetchone("SELECT 1 FROM kb_sources WHERE source_id = ?", (copy_id,)):
            result.skipped.append(source_id)
            continue
        await upsert_kb_doc(
            db,
            kv,
            vector_store,
            embeddings,
            source_id=copy_id,
            name=doc.name,
            lang=doc.lang,
            category=doc.category,
            content=doc.content,
            access_policy=base_id,
            now=now,
        )
        result.copied.append(source_id)
    return result
