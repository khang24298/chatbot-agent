"""Tests for Markdown chunker, seed KB guardrails, FTS5 query builder, RRF fusion, hybrid search, and KB admin CRUD."""

from __future__ import annotations

import re
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from app.cache.exact_cache import EXACT_CACHE_KV_NAMESPACE, KV_KB_VERSION_KEY
from app.identity import public_visitor
from app.llm.types import RetrievedChunk
from app.rag.chunker import (
    chunk_markdown_document,
    estimate_tokens,
    parse_document_metadata,
    parse_metadata_from_filename,
    sha256_hex,
)
from app.rag.kb_admin import (
    delete_kb_doc,
    get_kb_doc,
    list_kb_docs,
    upsert_kb_doc,
)
from app.rag.retriever import (
    RankedCandidate,
    build_fts_query,
    hybrid_search,
    rrf_fuse,
)
from app.storage.db import Database
from app.storage.vector_store import SQLiteNumpyVectorStore, VectorMatch
from tests.conftest import FakeEmbeddingAdapter, FakeKVStore


def _make_chunk(
    chunk_id: str,
    title: str,
    content: str,
    token_count: int = 200,
) -> RetrievedChunk:
    return RetrievedChunk(
        id=chunk_id,
        source_id="src-1",
        doc_id="doc-1",
        lang="bilingual",
        category="general",
        title=title,
        content=content,
        score=0.0,
        token_count=token_count,
    )


class TestChunkerAndMetadata:
    def test_deterministic_sha256_hex(self) -> None:
        a = sha256_hex("hello local mcp")
        b = sha256_hex("hello local mcp")
        c = sha256_hex("hello local mcp!")

        assert re.match(r"^[0-9a-f]{64}$", a)
        assert a == b
        assert a != c

    def test_parses_frontmatter_google_docs_top_lines_and_filename_conventions(self) -> None:
        from_yaml = parse_document_metadata(
            "---\ntitle: Pricing Guide\nlang: vi\ncategory: pricing\n---\n\n# Ignored H1\nBody text.",
            "99-notes.md",
        )
        assert from_yaml.title == "Pricing Guide"
        assert from_yaml.lang == "vi"
        assert from_yaml.category == "pricing"
        assert "Body text." in from_yaml.body
        assert "---" not in from_yaml.body

        from_top_lines = parse_document_metadata(
            "lang: en\ncategory: troubleshooting\n\n# Linux glibc Fix\nUse Ubuntu 24.04.",
            "doc.txt",
        )
        assert from_top_lines.lang == "en"
        assert from_top_lines.category == "troubleshooting"
        assert from_top_lines.title == "Linux glibc Fix"
        assert from_top_lines.body.startswith("# Linux glibc Fix")

        from_file = parse_metadata_from_filename("04-faq-vi.md")
        assert from_file.lang == "vi"
        assert from_file.category == "faq"

        defaults = parse_document_metadata("# General Note\nJust text.", "misc.md")
        assert defaults.lang == "bilingual"
        assert defaults.category == "general"

    def test_chunks_long_markdown_with_overlap_and_heading_context(self) -> None:
        def paragraph(n: int) -> str:
            return (
                f"Section paragraph {n} explains how Local MCP connects Gemini, Claude, "
                "and ChatGPT to your local machine through an encrypted HTTPS tunnel while "
                "keeping Allowed Roots strict and token usage lean."
            )

        markdown = "\n\n".join(
            [
                "---",
                "lang: en",
                "category: install",
                "---",
                "# Setup Guide",
                "## Step 1: Download",
                "\n\n".join(paragraph(i + 1) for i in range(8)),
                "## Step 2: Connect Clients",
                "\n\n".join(paragraph(i + 9) for i in range(12)),
                "## Step 3: Verify Security",
                '```bash\ncurl -H "Authorization: Bearer YOUR_KEY" http://127.0.0.1:8123/health\n```',
                "\n\n".join(paragraph(i + 21) for i in range(8)),
            ]
        )

        result = chunk_markdown_document(
            markdown,
            source_id="drive-file-id-with-long-name-1234567890",
            name="03-setup-en.md",
        )

        assert len(result.chunks) >= 2
        for chunk in result.chunks:
            assert len(chunk.id) <= 64
            assert re.match(r"^kb_[0-9a-f]{12}_\d{4}$", chunk.id)
            assert chunk.lang == "en"
            assert chunk.category == "install"
            assert chunk.token_count <= 520
            assert re.match(r"^[0-9a-f]{64}$", chunk.content_hash)

        # Verify overlap exists between consecutive chunks
        prev_words = result.chunks[0].content.split()
        tail_snippet = " ".join(prev_words[-8:])
        assert tail_snippet in result.chunks[1].content

        # Ensure fenced code block stayed intact inside one chunk
        code_chunk = next((c for c in result.chunks if "curl -H" in c.content), None)
        assert code_chunk is not None
        assert "```bash" in code_chunk.content
        assert "127.0.0.1:8123/health\n```" in code_chunk.content
        assert estimate_tokens(code_chunk.content) == code_chunk.token_count

    def test_validates_all_seed_kb_files_and_guardrails(self) -> None:
        kb_dir = Path("kb")
        files = sorted(p.name for p in kb_dir.glob("*.md"))

        assert files == [
            "00-product-truth.md",
            "01-pricing-and-plans.md",
            "02-benchmarks.md",
            "03-install-and-troubleshooting.md",
            "04-faq-vi.md",
            "05-faq-en.md",
        ]

        prohibited = [
            re.compile(r"yên tâm 100%,?\s*không bao giờ bay acc", re.IGNORECASE),
            re.compile(r"zero risk of account bans", re.IGNORECASE),
            re.compile(r"https://github\.com/khang24298/local-mcp", re.IGNORECASE),
        ]

        for filename in files:
            content = (kb_dir / filename).read_text(encoding="utf-8")
            result = chunk_markdown_document(
                content,
                source_id=f"local:{filename}",
                name=filename,
            )
            assert len(result.chunks) >= 1
            for pattern in prohibited:
                assert not pattern.search(content), (
                    f"{filename} matched prohibited pattern {pattern}"
                )

        pricing_text = (kb_dir / "01-pricing-and-plans.md").read_text(encoding="utf-8")
        assert (
            "https://drive.google.com/drive/folders/1fnvcxOPQbVxmCTtjX50r3cSphUkPdaoF?usp=sharing"
            in pricing_text
        )
        assert "@khangnguyen81" in pricing_text
        assert "@khangnguyen81" in pricing_text
        assert "contacts@vietclans.org" in pricing_text


class TestFtsRrfAndHybridSearch:
    def test_escapes_technical_tokens_and_vietnamese_unicode_for_fts5(self) -> None:
        q1 = build_fts_query("MCP_LICENSE_KEY error 401/403 ?key=abc glibc>=2.38")
        assert '"MCP_LICENSE_KEY"' in q1
        assert '"401"' in q1
        assert '"403"' in q1
        assert '"glibc"' in q1
        assert "?" not in q1
        assert "=" not in q1

        q2 = build_fts_query("Giá gói Pro bao nhiêu tiền?")
        assert '"Giá"' in q2
        assert '"Pro"' in q2
        assert build_fts_query("   !!!   ") == ""

    def test_computes_exact_rrf_k60_scores_and_prioritizes_consensus(self) -> None:
        fts = [
            RankedCandidate(chunk=_make_chunk("a", "A", "alpha"), rank=1),
            RankedCandidate(chunk=_make_chunk("b", "B", "beta"), rank=2),
            RankedCandidate(chunk=_make_chunk("c", "C", "gamma"), rank=3),
        ]
        vec = [
            RankedCandidate(chunk=_make_chunk("b", "B", "beta"), rank=1),
            RankedCandidate(chunk=_make_chunk("d", "D", "delta"), rank=2),
        ]

        fused = rrf_fuse(fts, vec, 60)
        assert [c.id for c in fused] == ["b", "a", "d", "c"]
        assert fused[0].score == pytest.approx(1 / 62 + 1 / 61, abs=1e-6)
        assert fused[0].sources == {"ftsRank": 2, "vecRank": 1}
        assert fused[1].score == pytest.approx(1 / 61, abs=1e-6)
        assert fused[1].sources == {"ftsRank": 1}

    async def test_reuses_precomputed_query_vector_and_applies_token_cap(
        self,
        db: Database,
    ) -> None:
        rows = [
            (
                "c1",
                "s1",
                "d1",
                "vi",
                "troubleshooting",
                "GLIBC",
                "Linux glibc 2.38",
                "h1",
                400,
                "v1",
            ),
            (
                "c2",
                "s2",
                "d2",
                "bilingual",
                "troubleshooting",
                "Auth",
                "HTTP 401 403 glibc",
                "h2",
                400,
                "v1",
            ),
            ("c3", "s3", "d3", "bilingual", "pricing", "Pricing", "Pro 20k", "h3", 400, "v1"),
            (
                "c4",
                "s4",
                "d4",
                "vi",
                "faq",
                "FAQ",
                "Extra chunk over budget glibc 401",
                "h4",
                400,
                "v1",
            ),
        ]
        for row in rows:
            await db.execute(
                """
                INSERT INTO kb_chunks
                  (id, source_id, doc_id, lang, category, title, content, content_hash, token_count, kb_version)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                row,
            )
        await db.commit()

        mock_vector_store = AsyncMock()
        mock_vector_store.query = AsyncMock(
            return_value=[
                VectorMatch(id="c2", score=0.91, metadata={}),
                VectorMatch(id="c3", score=0.85, metadata={}),
                VectorMatch(id="c1", score=0.80, metadata={}),
            ]
        )

        mock_embeddings = AsyncMock()
        mock_embeddings.embed_one = AsyncMock(return_value=[0.9, 0.9, 0.9])

        precomputed = [0.1, 0.2, 0.3]
        result = await hybrid_search(
            db,
            mock_vector_store,
            "glibc 401",
            principal=public_visitor(),
            embeddings=mock_embeddings,
            lang="vi",
            query_vector=precomputed,
            top_k=4,
            max_tokens=1200,
        )

        mock_embeddings.embed_one.assert_not_called()
        assert result.query_vector == precomputed
        mock_vector_store.query.assert_awaited_once_with(
            vector=precomputed,
            namespace="kb",
            top_k=10,
            filter={"policy_id": {"$in": ["public"]}, "lang": {"$in": ["vi", "bilingual"]}},
        )

        # Token cap 1200 fits exactly 3 chunks of 400 tokens each
        assert len(result.chunks) == 3
        assert result.total_tokens == 1200
        assert result.chunks[0].id == "c2"
        assert set(c.id for c in result.chunks) == {"c2", "c1", "c3"}

    async def test_degrades_gracefully_to_vector_store_when_fts_fails(
        self,
        db: Database,
    ) -> None:
        await db.execute(
            """
            INSERT INTO kb_chunks
              (id, source_id, doc_id, lang, category, title, content, content_hash, token_count, kb_version)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ("v1", "s1", "d1", "en", "faq", "Phone", "Works on mobile", "hv1", 100, "v1"),
            commit=True,
        )
        # Drop FTS virtual table to simulate FTS5 failure while kb_chunks remains intact
        await db.execute("DROP TABLE kb_chunks_fts", commit=True)

        mock_vector_store = AsyncMock()
        mock_vector_store.query = AsyncMock(
            return_value=[VectorMatch(id="v1", score=0.88, metadata={})]
        )

        mock_embeddings = AsyncMock()
        mock_embeddings.embed = AsyncMock(return_value=[[0.4, 0.5]])
        mock_embeddings.embed_one = AsyncMock(return_value=[0.4, 0.5])

        result = await hybrid_search(
            db,
            mock_vector_store,
            "mobile app",
            principal=public_visitor(),
            embeddings=mock_embeddings,
            lang="en",
        )

        assert result.fts_count == 0
        assert result.vec_count == 1
        assert [c.id for c in result.chunks] == ["v1"]


class TestKbAdminCrud:
    async def test_live_markdown_crud_recomputes_kb_version_and_cleans_vectors(
        self,
        db: Database,
        fake_kv: FakeKVStore,
        vector_store: SQLiteNumpyVectorStore,
        fake_embeddings: FakeEmbeddingAdapter,
    ) -> None:
        res1 = await upsert_kb_doc(
            db,
            fake_kv,
            vector_store,
            fake_embeddings,
            source_id="admin:pricing-v1",
            name="pricing-v1.md",
            lang="vi",
            category="pricing",
            content="---\nlang: vi\ncategory: pricing\n---\n# Bảng giá\nGói Pro 20.000đ/tháng.",
        )
        assert res1.source_id == "admin:pricing-v1"
        assert res1.chunk_count >= 1
        assert await fake_kv.get(EXACT_CACHE_KV_NAMESPACE, KV_KB_VERSION_KEY) == res1.kb_version

        docs = await list_kb_docs(db)
        assert len(docs) == 1
        assert docs[0].source_id == "admin:pricing-v1"

        detail = await get_kb_doc(db, "admin:pricing-v1")
        assert detail is not None
        assert "20.000đ" in detail.content

        # Update document -> version changes
        res2 = await upsert_kb_doc(
            db,
            fake_kv,
            vector_store,
            fake_embeddings,
            source_id="admin:pricing-v1",
            name="pricing-v1.md",
            lang="vi",
            category="pricing",
            content="---\nlang: vi\ncategory: pricing\n---\n# Bảng giá\nGói Pro 20.000đ/tháng + Setup 100.000đ.",
        )
        assert res2.source_id == "admin:pricing-v1"
        assert res2.kb_version != res1.kb_version

        # Delete document -> vectors & chunks cleaned up and kb_version updated
        del_res = await delete_kb_doc(db, fake_kv, vector_store, source_id="admin:pricing-v1")
        assert del_res.deleted is True
        assert del_res.deleted_chunks >= 1
        assert del_res.kb_version != res2.kb_version
        assert await list_kb_docs(db) == []
        assert await get_kb_doc(db, "admin:pricing-v1") is None
        vec_count = await vector_store.count("kb")
        assert vec_count == 0
