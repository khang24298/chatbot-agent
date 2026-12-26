"""Seed local `kb/*.md` files into SQLite (kb_sources, kb_documents, kb_chunks) and Vector Store.

Files directly in the folder go to the public knowledge base, which the website reads. Files in
`kb/<name>/` go to the knowledge base `<name>`, which only agents given that base can read.

Usage:
    uv run python scripts/ingest_kb.py [--kb-dir kb] [--skip-embed] [--delta] [--prune]
                                       [--file 00-product-truth.md ...] [--dry-run] [--db PATH]
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import load_config  # noqa: E402
from app.identity import PUBLIC_POLICY  # noqa: E402
from app.llm.embeddings import create_embedding_adapter  # noqa: E402
from app.rag.bases import ensure_base  # noqa: E402
from app.rag.chunker import (  # noqa: E402
    ChunkOptions,
    chunk_markdown_document,
    parse_document_metadata,
)
from app.rag.kb_admin import (  # noqa: E402
    KB_VECTOR_NAMESPACE,
    delete_kb_doc,
    get_saved_policy,
    recompute_and_bump_kb_version,
    upsert_kb_doc,
)
from app.rag.vietnamese import fold_vietnamese  # noqa: E402
from app.storage.db import Database  # noqa: E402
from app.storage.kv_store import KVStore, RedisKVStore, SQLiteKVStore  # noqa: E402
from app.storage.vector_store import SQLiteNumpyVectorStore  # noqa: E402


@dataclass(frozen=True, slots=True)
class SeedFile:
    path: Path
    base_id: str

    @property
    def source_id(self) -> str:
        prefix = "" if self.base_id == PUBLIC_POLICY else f"{self.base_id}:"
        return f"seed:{prefix}{self.path.stem}"

    @property
    def rel_label(self) -> str:
        return (
            self.path.name if self.base_id == PUBLIC_POLICY else f"{self.base_id}/{self.path.name}"
        )


@dataclass(slots=True)
class IngestSummary:
    added: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    pruned: list[str] = field(default_factory=list)
    total_chunks: int = 0
    kb_version: str = "v0"
    dry_run: bool = False


def find_seed_files(kb_dir: Path) -> list[SeedFile]:
    """Documents of every base, the public one first."""
    folders = [(kb_dir, PUBLIC_POLICY)]
    folders += [(p, p.name) for p in sorted(kb_dir.iterdir()) if p.is_dir()]
    return [
        SeedFile(path, base_id)
        for folder, base_id in folders
        for path in sorted(folder.iterdir())
        if path.is_file() and path.suffix.lower() in (".md", ".markdown", ".txt")
    ]


def parse_file_filters(raw_files: Sequence[str] | None) -> list[str]:
    if not raw_files:
        return []
    out: list[str] = []
    for item in raw_files:
        for part in item.split(","):
            cleaned = part.strip().replace("\\", "/").lstrip("./")
            if cleaned.startswith("kb/"):
                cleaned = cleaned[3:]
            if cleaned:
                out.append(cleaned)
    return out


def filter_seed_files(seeds: Sequence[SeedFile], filters: Sequence[str]) -> list[SeedFile]:
    if not filters:
        return list(seeds)
    wanted = {f.lower() for f in filters}
    matched: list[SeedFile] = []
    matched_tokens: set[str] = set()
    for seed in seeds:
        candidates = {
            seed.path.name.lower(),
            seed.path.stem.lower(),
            seed.rel_label.lower(),
            seed.source_id.lower(),
        }
        hit = wanted & candidates
        if hit:
            matched.append(seed)
            matched_tokens.update(hit)
    missing = sorted(wanted - matched_tokens)
    if missing:
        raise ValueError(f"Requested --file not found in KB directory: {', '.join(missing)}")
    return matched


async def _load_existing_hashes(db: Database) -> dict[str, str]:
    rows = await db.fetchall("SELECT source_id, content_hash FROM kb_sources")
    return {str(r["source_id"]): str(r["content_hash"] or "") for r in rows}


async def _upsert_fts_only(
    db: Database,
    vector_store: SQLiteNumpyVectorStore,
    seed: SeedFile,
    content: str,
) -> int:
    path, source_id = seed.path, seed.source_id
    meta = parse_document_metadata(content, path.name)
    chunked = chunk_markdown_document(
        content,
        source_id=source_id,
        name=path.name,
        lang=meta.lang,
        category=meta.category,
        options=ChunkOptions(kb_version="seed"),
    )
    old_rows = await db.fetchall("SELECT id FROM kb_chunks WHERE source_id = ?", (source_id,))
    old_ids = [str(r["id"]) for r in old_rows]

    async with db.transaction():
        # Never move a document out of the base an admin put it in.
        policy_id = await get_saved_policy(db, source_id) or seed.base_id
        await db.execute(
            """
            INSERT INTO kb_sources
              (source_id, provider, name, mime_type, lang, category, modified_time, content_hash, chunk_count, synced_at, policy_id)
            VALUES (?, 'seed', ?, 'text/markdown', ?, ?, datetime('now'), ?, ?, datetime('now'), ?)
            ON CONFLICT(source_id) DO UPDATE SET
              name = excluded.name,
              lang = excluded.lang,
              category = excluded.category,
              content_hash = excluded.content_hash,
              chunk_count = excluded.chunk_count,
              synced_at = excluded.synced_at
            """,
            (
                source_id,
                path.name,
                meta.lang,
                meta.category,
                chunked.doc_hash,
                len(chunked.chunks),
                policy_id,
            ),
        )
        await db.execute(
            """
            INSERT INTO kb_documents (source_id, raw_content, updated_at)
            VALUES (?, ?, datetime('now'))
            ON CONFLICT(source_id) DO UPDATE SET
              raw_content = excluded.raw_content,
              updated_at = excluded.updated_at
            """,
            (source_id, content),
        )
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
                        "seed",
                        policy_id,
                    )
                    for ch in chunked.chunks
                ],
            )

    new_ids = {ch.id for ch in chunked.chunks}
    stale_ids = [cid for cid in old_ids if cid not in new_ids]
    if stale_ids:
        await vector_store.delete_by_ids(KB_VECTOR_NAMESPACE, stale_ids)

    return len(chunked.chunks)


async def ingest_directory(
    kb_dir: Path,
    *,
    skip_embed: bool = False,
    delta: bool = False,
    prune: bool = False,
    files: Sequence[str] | None = None,
    dry_run: bool = False,
    db_path: Path | None = None,
) -> IngestSummary:
    config = load_config()
    target_db = str(db_path) if db_path is not None else config.database_path
    summary = IngestSummary(dry_run=dry_run)

    all_seeds = find_seed_files(kb_dir)
    if not all_seeds:
        print(f"No Markdown files found in {kb_dir}")
        return summary

    file_filters = parse_file_filters(files)
    selected_seeds = filter_seed_files(all_seeds, file_filters)

    db = Database(target_db)
    await db.connect()
    if not dry_run:
        await db.migrate()
    kv: KVStore = (
        RedisKVStore(config.redis_url)
        if (config.kv_backend == "redis" and config.redis_url and db_path is None)
        else SQLiteKVStore(db)
    )
    vector_store = SQLiteNumpyVectorStore(db)

    try:
        try:
            existing_hashes = await _load_existing_hashes(db)
        except Exception:  # noqa: BLE001
            # Fresh/unmigrated DB in --dry-run mode
            existing_hashes = {}

        work_items: list[tuple[SeedFile, str, str, int]] = []
        for seed in selected_seeds:
            content = seed.path.read_text(encoding="utf-8")
            meta = parse_document_metadata(content, seed.path.name)
            chunked = chunk_markdown_document(
                content,
                source_id=seed.source_id,
                name=seed.path.name,
                lang=meta.lang,
                category=meta.category,
                options=ChunkOptions(kb_version="seed"),
            )
            prev_hash = existing_hashes.get(seed.source_id)
            if delta and prev_hash == chunked.doc_hash:
                summary.skipped.append(seed.rel_label)
                continue
            action = "ADD" if prev_hash is None else "UPDATE"
            work_items.append((seed, content, action, len(chunked.chunks)))

        prune_ids: list[str] = []
        if delta and prune and not file_filters:
            active_seed_ids = {s.source_id for s in all_seeds}
            prune_ids = sorted(
                sid
                for sid in existing_hashes
                if sid.startswith("seed:") and sid not in active_seed_ids
            )

        if dry_run:
            for seed, _content, action, chunk_count in work_items:
                if action == "ADD":
                    summary.added.append(seed.rel_label)
                else:
                    summary.updated.append(seed.rel_label)
                summary.total_chunks += chunk_count
                print(f"[DRY-RUN {action}] {seed.base_id}/{seed.path.name} -> {chunk_count} chunks")
            for rel in summary.skipped:
                print(f"[DRY-RUN SKIP] {rel} (unchanged)")
            for sid in prune_ids:
                summary.pruned.append(sid)
                print(f"[DRY-RUN PRUNE] {sid}")
            print(
                f"Dry-run summary: add={len(summary.added)}, update={len(summary.updated)}, "
                f"skip={len(summary.skipped)}, prune={len(summary.pruned)}, "
                f"chunks={summary.total_chunks}"
            )
            return summary

        for base_id in sorted({seed.base_id for seed, _, _, _ in work_items}):
            await ensure_base(db, base_id, datetime.now(UTC))

        if skip_embed:
            for seed, content, action, _chunk_count in work_items:
                n_chunks = await _upsert_fts_only(db, vector_store, seed, content)
                summary.total_chunks += n_chunks
                if action == "ADD":
                    summary.added.append(seed.rel_label)
                else:
                    summary.updated.append(seed.rel_label)
                print(f"[FTS-only {action}] {seed.base_id}/{seed.path.name} -> {n_chunks} chunks")
        elif work_items:
            embeddings = create_embedding_adapter(config)
            for seed, content, action, _chunk_count in work_items:
                path, source_id = seed.path, seed.source_id
                meta = parse_document_metadata(content, path.name)
                res = await upsert_kb_doc(
                    db,
                    kv,
                    vector_store,
                    embeddings,
                    source_id=source_id,
                    name=path.name,
                    lang=meta.lang,
                    category=meta.category,
                    content=content,
                    access_policy=await get_saved_policy(db, source_id) or seed.base_id,
                )
                summary.total_chunks += res.chunk_count
                summary.kb_version = res.kb_version
                if action == "ADD":
                    summary.added.append(seed.rel_label)
                else:
                    summary.updated.append(seed.rel_label)
                print(
                    f"[Indexed {action}] {seed.base_id}/{path.name} -> "
                    f"{res.chunk_count} chunks (kbVersion={res.kb_version})"
                )

        for sid in prune_ids:
            del_res = await delete_kb_doc(db, kv, vector_store, source_id=sid)
            if del_res.deleted:
                summary.pruned.append(sid)
                summary.kb_version = del_res.kb_version
                print(f"[Pruned] {sid} ({del_res.deleted_chunks} chunks removed)")

        if work_items or prune_ids or not delta:
            summary.kb_version = await recompute_and_bump_kb_version(db, kv)
        else:
            row = await db.fetchone("SELECT value FROM kb_meta WHERE key = 'kb_version'")
            summary.kb_version = str(row["value"]) if row and row.get("value") else "v0"

        mode_label = "skip-embed" if skip_embed else "indexed"
        print(
            f"Done ({mode_label}). add={len(summary.added)}, update={len(summary.updated)}, "
            f"skip={len(summary.skipped)}, prune={len(summary.pruned)}, "
            f"chunks={summary.total_chunks}, kbVersion={summary.kb_version}"
        )
        return summary
    finally:
        await kv.close()
        await db.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Ingest local Markdown KB files into SQLite + Vector Store."
    )
    parser.add_argument(
        "--kb-dir", type=Path, default=ROOT / "kb", help="Directory containing .md KB files"
    )
    parser.add_argument(
        "--skip-embed",
        action="store_true",
        help="Populate SQLite FTS5 chunks only without running embedding model",
    )
    parser.add_argument(
        "--delta",
        action="store_true",
        help="Compare content hashes against SQLite and skip unchanged files",
    )
    parser.add_argument(
        "--prune",
        action="store_true",
        help="With --delta (and without --file), remove deleted seed:* documents from SQLite & vectors",
    )
    parser.add_argument(
        "--file",
        dest="files",
        action="append",
        help="Ingest only specific KB file(s) (repeatable or comma-separated, e.g. 00-product-truth.md)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview changes without writing to SQLite or running embeddings",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        help="Optional SQLite database path override (defaults to DATABASE_PATH from .env)",
    )
    args = parser.parse_args()
    asyncio.run(
        ingest_directory(
            args.kb_dir,
            skip_embed=args.skip_embed,
            delta=args.delta,
            prune=args.prune,
            files=args.files,
            dry_run=args.dry_run,
            db_path=args.db,
        )
    )


if __name__ == "__main__":
    main()
