"""Seed local `kb/*.md` files into SQLite (kb_sources, kb_documents, kb_chunks) and Vector Store.

Usage:
    uv run python scripts/ingest_kb.py [--kb-dir kb] [--skip-embed]
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import load_config  # noqa: E402
from app.llm.embeddings import create_embedding_adapter  # noqa: E402
from app.rag.chunker import (  # noqa: E402
    ChunkOptions,
    chunk_markdown_document,
    parse_document_metadata,
)
from app.rag.kb_admin import recompute_and_bump_kb_version, upsert_kb_doc  # noqa: E402
from app.rag.vietnamese import fold_vietnamese  # noqa: E402
from app.storage.db import Database  # noqa: E402
from app.storage.kv_store import KVStore, RedisKVStore, SQLiteKVStore  # noqa: E402
from app.storage.vector_store import SQLiteNumpyVectorStore  # noqa: E402


async def ingest_directory(kb_dir: Path, *, skip_embed: bool = False) -> None:
    config = load_config()
    db = Database(config.database_path)
    await db.connect()
    await db.migrate()
    kv: KVStore = (
        RedisKVStore(config.redis_url)
        if config.kv_backend == "redis" and config.redis_url
        else SQLiteKVStore(db)
    )
    vector_store = SQLiteNumpyVectorStore(db)

    try:
        md_files = sorted(
            p
            for p in kb_dir.iterdir()
            if p.is_file() and p.suffix.lower() in (".md", ".markdown", ".txt")
        )
        if not md_files:
            print(f"No Markdown files found in {kb_dir}")
            return

        if skip_embed:
            total_chunks = 0
            for path in md_files:
                content = path.read_text(encoding="utf-8")
                source_id = f"seed:{path.stem}"
                meta = parse_document_metadata(content, path.name)
                lang = meta.lang
                category = meta.category
                chunked = chunk_markdown_document(
                    content,
                    source_id=source_id,
                    name=path.name,
                    lang=lang,
                    category=category,
                    options=ChunkOptions(kb_version="seed"),
                )
                async with db.transaction():
                    await db.execute(
                        """
                        INSERT INTO kb_sources
                          (source_id, provider, name, mime_type, lang, category, modified_time, content_hash, chunk_count, synced_at)
                        VALUES (?, 'seed', ?, 'text/markdown', ?, ?, datetime('now'), ?, ?, datetime('now'))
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
                            lang,
                            category,
                            chunked.doc_hash,
                            len(chunked.chunks),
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
                    # The upsert above never touches policy_id, so this is what an admin chose.
                    source_row = await db.fetchone(
                        "SELECT policy_id FROM kb_sources WHERE source_id = ?", (source_id,)
                    )
                    assert source_row is not None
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
                                    source_row["policy_id"],
                                )
                                for ch in chunked.chunks
                            ],
                        )
                total_chunks += len(chunked.chunks)
                print(f"[FTS-only] {path.name} -> {len(chunked.chunks)} chunks")
            kb_version = await recompute_and_bump_kb_version(db, kv)
            print(
                f"Done (skip-embed). {len(md_files)} files, {total_chunks} chunks, kbVersion={kb_version}"
            )
            return

        embeddings = create_embedding_adapter(config)
        total_chunks = 0
        kb_version = "v0"
        for path in md_files:
            content = path.read_text(encoding="utf-8")
            source_id = f"seed:{path.stem}"
            meta = parse_document_metadata(content, path.name)
            lang = meta.lang
            category = meta.category
            res = await upsert_kb_doc(
                db,
                kv,
                vector_store,
                embeddings,
                source_id=source_id,
                name=path.name,
                lang=lang,
                category=category,
                content=content,
            )
            total_chunks += res.chunk_count
            kb_version = res.kb_version
            print(f"[Indexed] {path.name} -> {res.chunk_count} chunks (kbVersion={kb_version})")

        print(f"Done. {len(md_files)} files, {total_chunks} chunks, kbVersion={kb_version}")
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
    args = parser.parse_args()
    asyncio.run(ingest_directory(args.kb_dir, skip_embed=args.skip_embed))


if __name__ == "__main__":
    main()
