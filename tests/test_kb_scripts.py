"""Tests for 3-Tier Volatility KB CLI scripts (`ingest_kb.py` & `push_hot_data.py`)."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from app.hot_data.resolver import resolve_hot_data_for_turn
from app.hot_data.store import list_hot_data_sources
from app.llm.types import RetrievedChunk
from app.storage.db import Database
from scripts.ingest_kb import ingest_directory
from scripts.push_hot_data import (
    load_hot_docs,
    parse_frontmatter,
    push_hot_data_local,
    push_hot_data_remote,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_parse_frontmatter_and_repo_kb_hot_budgets() -> None:
    meta, body = parse_frontmatter(
        "---\nid: demo-hot\ntags: [changelog, release]\npriority: 15\nenabled: true\n---\n# Title\nBody"
    )
    assert meta["id"] == "demo-hot"
    assert meta["tags"] == ["changelog", "release"]
    assert meta["priority"] == 15
    assert meta["enabled"] is True
    assert body == "# Title\nBody"

    docs = load_hot_docs(REPO_ROOT / "kb-hot")
    assert {d.source_id for d in docs} == {
        "local-mcp-changelog",
        "local-mcp-features",
        "local-mcp-known-issues",
    }
    assert sum(len(d.body) for d in docs) <= 8000


def test_load_hot_docs_rejects_over_budget(tmp_path: Path) -> None:
    hot_dir = tmp_path / "kb-hot"
    hot_dir.mkdir()
    (hot_dir / "big.md").write_text(
        "---\nid: big-doc\nname: Big\nmaxChars: 300\n---\n" + ("x" * 350),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="exceeds budget"):
        load_hot_docs(hot_dir)


@pytest.mark.asyncio
async def test_ingest_kb_delta_file_filter_and_prune(tmp_path: Path) -> None:
    kb_dir = tmp_path / "kb"
    support_dir = kb_dir / "support"
    support_dir.mkdir(parents=True)
    db_path = tmp_path / "test.db"

    (kb_dir / "00-product.md").write_text("# Product\nHello {{hot:features}}\n", encoding="utf-8")
    (support_dir / "10-support.md").write_text(
        "# Support\nGuide {{hot:known-issues}}\n", encoding="utf-8"
    )

    # Dry-run should not write any rows
    dry = await ingest_directory(kb_dir, skip_embed=True, delta=True, dry_run=True, db_path=db_path)
    assert len(dry.added) == 2
    assert dry.skipped == []

    # 1st delta run adds both files
    first = await ingest_directory(kb_dir, skip_embed=True, delta=True, db_path=db_path)
    assert sorted(first.added) == ["00-product.md", "support/10-support.md"]
    assert first.skipped == []

    # 2nd delta run skips both unchanged files
    second = await ingest_directory(kb_dir, skip_embed=True, delta=True, db_path=db_path)
    assert second.added == []
    assert second.updated == []
    assert sorted(second.skipped) == ["00-product.md", "support/10-support.md"]

    # Selective --file update only touches the requested file
    (kb_dir / "00-product.md").write_text(
        "# Product\nUpdated content {{hot:changelog}}\n", encoding="utf-8"
    )
    single = await ingest_directory(
        kb_dir, skip_embed=True, delta=True, files=["00-product.md"], db_path=db_path
    )
    assert single.updated == ["00-product.md"]
    assert single.skipped == []

    # Insert an admin doc to confirm --prune never touches non-seed docs
    db = Database(str(db_path))
    await db.connect()
    try:
        async with db.transaction():
            await db.execute(
                """
                INSERT INTO kb_sources
                  (source_id, provider, name, mime_type, lang, category, modified_time, content_hash, chunk_count, synced_at, policy_id)
                VALUES ('admin:custom', 'admin', 'custom.md', 'text/markdown', 'vi', 'general', datetime('now'), 'abc', 1, datetime('now'), 'public')
                """
            )
    finally:
        await db.close()

    # Delete support doc and run --delta --prune
    (support_dir / "10-support.md").unlink()
    pruned = await ingest_directory(
        kb_dir, skip_embed=True, delta=True, prune=True, db_path=db_path
    )
    assert pruned.pruned == ["seed:support:10-support"]
    assert pruned.skipped == ["00-product.md"]

    db = Database(str(db_path))
    await db.connect()
    try:
        rows = await db.fetchall("SELECT source_id FROM kb_sources ORDER BY source_id")
        assert [r["source_id"] for r in rows] == ["admin:custom", "seed:00-product"]
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_push_hot_data_local_and_end_to_end_marker_resolution(tmp_path: Path) -> None:
    db_path = tmp_path / "hot.db"
    docs = load_hot_docs(REPO_ROOT / "kb-hot")
    count, hot_version = await push_hot_data_local(docs, db_path=db_path)
    assert count == 3
    assert hot_version.startswith("h")
    assert hot_version != "h0"

    db = Database(str(db_path))
    await db.connect()
    try:
        saved = await list_hot_data_sources(db, enabled_only=True, use_cache=False)
        assert len(saved) == 3

        # 1) Marker-triggered resolution ({{hot:changelog}}, {{hot:features}}, {{hot:known-issues}})
        chunks = [
            RetrievedChunk(
                id="c1",
                doc_id="d1",
                source_id="seed:00-product-truth",
                title="Truth",
                content="See {{hot:changelog}} and {{hot:features}} and {{hot:known-issues}}",
                lang="vi",
                category="general",
                token_count=20,
                score=0.9,
            )
        ]
        resolved = await resolve_hot_data_for_turn(
            db=db, query="hello", lang="vi", rag_chunks=chunks
        )
        assert {item.id for item in resolved.items} == {
            "local-mcp-changelog",
            "local-mcp-features",
            "local-mcp-known-issues",
        }
        assert all(item.reason == "kb_ref" for item in resolved.items)

        # 2) Keyword-triggered resolution without chunks
        kw_resolved = await resolve_hot_data_for_turn(
            db=db, query="Bản mới v1.2 có gì?", lang="vi", rag_chunks=()
        )
        assert any(
            item.id == "local-mcp-changelog" and item.reason == "keyword"
            for item in kw_resolved.items
        )
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_push_hot_data_remote_admin_api() -> None:
    docs = load_hot_docs(REPO_ROOT / "kb-hot", files=["changelog.md"])
    captured: list[tuple[str, str, dict[str, object]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(
            (
                request.method,
                str(request.url),
                json.loads(request.content.decode("utf-8")),
            )
        )
        return httpx.Response(200, json={"hotVersion": "h99999999999"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        count, hot_version = await push_hot_data_remote(
            docs,
            base_url="http://127.0.0.1:8000/",
            token="secret-token",
            http_client=client,
        )

    assert count == 1
    assert hot_version == "h99999999999"
    assert len(captured) == 1
    method, url, payload = captured[0]
    assert method == "PUT"
    assert url == "http://127.0.0.1:8000/api/admin/hot-data/local-mcp-changelog"
    assert payload["inputMode"] == "file"
    assert "v1.2.7" in str(payload["inlineContent"])
