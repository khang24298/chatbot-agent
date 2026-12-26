"""Tests for Layer 0 (exact cache) and Layer 1 (semantic cache)."""

from __future__ import annotations

import unicodedata
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

from app.cache.exact_cache import (
    DEFAULT_KB_VERSION,
    EXACT_CACHE_KV_NAMESPACE,
    KV_KB_VERSION_KEY,
    build_exact_cache_key,
    get_active_kb_version,
    get_exact_cache,
    normalize_exact_query,
    put_exact_cache,
)
from app.cache.semantic_cache import (
    SEMANTIC_CACHE_MAX_LENGTH,
    SEMANTIC_CACHE_NAMESPACE,
    build_semantic_cache_id,
    check_semantic_cache_eligibility,
    is_live_data_intent,
    lookup_semantic_cache,
    write_semantic_cache,
)
from app.storage.db import Database
from app.storage.vector_store import SQLiteNumpyVectorStore
from tests.conftest import FakeKVStore


class MappedEmbeddingAdapter:
    """Deterministic controllable embedding adapter for cosine threshold tests."""

    def __init__(self, vector_map: dict[str, list[float]]) -> None:
        self.provider = "fake"
        self.model = "fake-embedding"
        self.dimensions = 3
        self._vector_map = vector_map
        self.calls: list[str] = []

    def _resolve(self, text: str) -> list[float]:
        self.calls.append(text)
        return self._vector_map.get(text, [0.1, 0.2, 0.3])

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._resolve(t) for t in texts]

    async def embed_one(self, text: str) -> list[float]:
        return self._resolve(text)


class TestLayer0ExactCache:
    def test_normalizes_vietnamese_nfc_nfd_punctuation_casing_and_whitespace(self) -> None:
        nfc = "Bản Pro giá bao nhiêu?!"
        nfd = unicodedata.normalize("NFD", nfc).upper().replace("?!", "  ...  ")
        assert normalize_exact_query(nfc) == "bản pro giá bao nhiêu"
        assert normalize_exact_query(nfd) == "bản pro giá bao nhiêu"

        k1, _, _ = build_exact_cache_key("abc123", "vi", nfc)
        k2, _, _ = build_exact_cache_key("abc123", "vi", nfd)
        assert k1 == k2
        assert k1.startswith("exact:abc123:vi:")
        assert len(k1.split(":")[-1]) == 64

    async def test_miss_put_with_ttl_hit_and_malformed_entry_safety(self) -> None:
        now_ms = int(datetime(2026, 12, 20, 10, 0, 0, tzinfo=UTC).timestamp() * 1000)
        kv = FakeKVStore(now_ms=lambda: now_ms)
        fixed_now = lambda: datetime(2026, 12, 20, 10, 0, 0, tzinfo=UTC)  # noqa: E731

        miss = await get_exact_cache(
            kv,
            kb_version="kbv1",
            lang="vi",
            query="Local MCP hỗ trợ OS nào?",
        )
        assert miss is None

        stored_key = await put_exact_cache(
            kv,
            kb_version="kbv1",
            lang="vi",
            query="Local MCP hỗ trợ OS nào?",
            answer="Windows native, macOS, Linux (glibc >= 2.38), và WSL.",
            sources=["00-product-truth.md"],
            ttl_seconds=3600,
            now=fixed_now,
        )
        assert stored_key is not None
        assert stored_key.startswith("exact:kbv1:vi:")

        # Hit with different casing, punctuation, and NFD encoding
        nfd_query = unicodedata.normalize("NFD", "  local mcp hỗ trợ os nào???  ")
        hit = await get_exact_cache(
            kv,
            kb_version="kbv1",
            lang="vi",
            query=nfd_query,
        )
        assert hit is not None
        assert hit.entry.answer == "Windows native, macOS, Linux (glibc >= 2.38), và WSL."
        assert hit.entry.sources == ["00-product-truth.md"]
        assert hit.entry.created_at == "2026-12-20T10:00:00Z"

        # Malformed JSON returns None cleanly
        await kv.put(EXACT_CACHE_KV_NAMESPACE, stored_key, "{not-json")
        bad = await get_exact_cache(
            kv,
            kb_version="kbv1",
            lang="vi",
            query="Local MCP hỗ trợ OS nào?",
        )
        assert bad is None

    async def test_auto_invalidates_when_kb_version_hot_version_or_lang_changes(
        self,
        fake_kv: FakeKVStore,
    ) -> None:
        await put_exact_cache(
            fake_kv,
            kb_version="ver_111",
            hot_version="hot_1",
            lang="en",
            query="How much is Pro?",
            answer="20,000 VND/month/device.",
        )

        same = await get_exact_cache(
            fake_kv,
            kb_version="ver_111",
            hot_version="hot_1",
            lang="en",
            query="How much is Pro?",
        )
        assert same is not None
        assert same.entry.answer == "20,000 VND/month/device."

        bumped_kb = await get_exact_cache(
            fake_kv,
            kb_version="ver_222",
            hot_version="hot_1",
            lang="en",
            query="How much is Pro?",
        )
        assert bumped_kb is None

        bumped_hot = await get_exact_cache(
            fake_kv,
            kb_version="ver_111",
            hot_version="hot_2",
            lang="en",
            query="How much is Pro?",
        )
        assert bumped_hot is None

        other_lang = await get_exact_cache(
            fake_kv,
            kb_version="ver_111",
            hot_version="hot_1",
            lang="vi",
            query="How much is Pro?",
        )
        assert other_lang is None

    async def test_resolves_active_kb_version_from_kv_then_db_then_default(
        self,
        db: Database,
        fake_kv: FakeKVStore,
    ) -> None:
        assert await get_active_kb_version(fake_kv, db) == DEFAULT_KB_VERSION

        await db.execute(
            "INSERT OR REPLACE INTO kb_meta (key, value, updated_at) VALUES (?, ?, ?)",
            ("kb_version", "db_hash_0001", "2026-12-20T00:00:00Z"),
            commit=True,
        )
        assert await get_active_kb_version(fake_kv, db) == "db_hash_0001"

        await fake_kv.put(EXACT_CACHE_KV_NAMESPACE, KV_KB_VERSION_KEY, "kv_hash_0002")
        assert await get_active_kb_version(fake_kv, db) == "kv_hash_0002"


class TestLayer1SemanticCache:
    def test_enforces_eligibility_gate_for_multi_turn_length_and_live_intents(self) -> None:
        assert check_semantic_cache_eligibility("Giá bản Pro bao nhiêu?", []).eligible is True

        # Multi-turn bypass
        multi = check_semantic_cache_eligibility(
            "Còn bản Mac thì sao?",
            [{"role": "user", "content": "hi"}],
        )
        assert multi.eligible is False
        assert multi.reason == "multi_turn"

        # Length bounds (8..300)
        too_short = check_semantic_cache_eligibility("giá?", [])
        assert too_short.eligible is False
        assert too_short.reason == "too_short"

        too_long = check_semantic_cache_eligibility("a" * (SEMANTIC_CACHE_MAX_LENGTH + 1), [])
        assert too_long.eligible is False
        assert too_long.reason == "too_long"

        # Live-data intents (VI & EN)
        live_queries = [
            "What is the latest version of Local MCP?",
            "Cho mình hỏi phiên bản mới nhất là bao nhiêu?",
            "Where can I see the changelog?",
            "How do I update Local MCP on Windows?",
            "Bản mới nhất có gì mới không?",
        ]
        for q in live_queries:
            assert is_live_data_intent(q) is True, q
            elig = check_semantic_cache_eligibility(q, [])
            assert elig.eligible is False
            assert elig.reason == "live_intent"

    async def test_hits_above_093_hydrates_db_and_increments_hit_count(
        self,
        db: Database,
        vector_store: SQLiteNumpyVectorStore,
    ) -> None:
        t0 = datetime(2026, 12, 20, 10, 0, 0, tzinfo=UTC)
        t1 = datetime(2026, 12, 20, 10, 5, 0, tzinfo=UTC)

        v_seed = [1.0, 0.0, 0.0]
        # cos([0.96, 0.28, 0], [1, 0, 0]) = 0.96 >= 0.93
        v_paraphrase = [0.96, 0.28, 0.0]

        embeddings = MappedEmbeddingAdapter(
            {
                "Local MCP Pro price per month?": v_seed,
                "How much does Local MCP Pro cost?": v_paraphrase,
            }
        )

        write_res = await write_semantic_cache(
            db,
            vector_store,
            embeddings=embeddings,
            query="Local MCP Pro price per month?",
            answer="Pro is 20,000 VND/month/device.",
            lang="en",
            kb_version="kb_v1",
            sources=["01-pricing-and-plans.md"],
            tools_used=["search_kb"],
            finish_reason="stop",
            now=lambda: t0,
        )
        assert write_res.written is True
        assert write_res.id == build_semantic_cache_id(
            "kb_v1", "en", "Local MCP Pro price per month?"
        )
        assert await vector_store.count(SEMANTIC_CACHE_NAMESPACE) == 1

        lookup = await lookup_semantic_cache(
            db,
            vector_store,
            embeddings,
            query="How much does Local MCP Pro cost?",
            lang="en",
            kb_version="kb_v1",
            now=lambda: t1,
        )

        assert lookup.hit is True
        assert lookup.score is not None and lookup.score >= 0.93
        assert lookup.query_vector == v_paraphrase
        assert lookup.entry is not None
        assert lookup.entry.answer_text == "Pro is 20,000 VND/month/device."
        assert lookup.entry.sources == ["01-pricing-and-plans.md"]
        assert lookup.entry.hit_count == 1
        assert lookup.entry.last_hit_at == "2026-12-20T10:05:00Z"

        # Confirm SQLite row was updated
        row = await db.fetchone(
            "SELECT hit_count, last_hit_at FROM semantic_cache_entries WHERE id = ?",
            (write_res.id,),
        )
        assert row is not None
        assert row["hit_count"] == 1
        assert row["last_hit_at"] == "2026-12-20T10:05:00Z"

    async def test_misses_below_093_and_returns_query_vector_for_l2_reuse(
        self,
        db: Database,
        vector_store: SQLiteNumpyVectorStore,
    ) -> None:
        # Hand-made vectors that only test the threshold logic. Real multilingual-e5-small scores
        # pairs like these above 0.93, which is why the cache is off by default.
        v_pro = [1.0, 0.0, 0.0]
        # cos([0.90, 0.4359, 0], [1, 0, 0]) = 0.90 < 0.93
        v_free = [0.9, 0.4359, 0.0]

        embeddings = MappedEmbeddingAdapter(
            {
                "Giá bản Pro bao nhiêu?": v_pro,
                "Giá bản Free bao nhiêu?": v_free,
            }
        )

        await write_semantic_cache(
            db,
            vector_store,
            embeddings=embeddings,
            query="Giá bản Pro bao nhiêu?",
            answer="Bản Pro là 20.000đ/tháng/thiết bị.",
            lang="vi",
            kb_version="kb_v1",
        )

        embeddings.calls.clear()
        miss = await lookup_semantic_cache(
            db,
            vector_store,
            embeddings,
            query="Giá bản Free bao nhiêu?",
            lang="vi",
            kb_version="kb_v1",
        )
        assert miss.hit is False
        assert miss.score is not None and miss.score < 0.93
        assert miss.query_vector == v_free
        assert embeddings.calls == ["Giá bản Free bao nhiêu?"]

        # Verify custom threshold honors lower override & reuses query_vector without second embed
        hit_lower = await lookup_semantic_cache(
            db,
            vector_store,
            embeddings,
            query="Giá bản Free bao nhiêu?",
            lang="vi",
            kb_version="kb_v1",
            query_vector=miss.query_vector,
            threshold=0.89,
        )
        assert hit_lower.hit is True
        assert embeddings.calls == ["Giá bản Free bao nhiêu?"]

    async def test_bypasses_multi_turn_and_live_intent_without_calling_embeddings(
        self,
        db: Database,
        vector_store: SQLiteNumpyVectorStore,
    ) -> None:
        mock_embeddings = AsyncMock()
        mock_embeddings.embed_one = AsyncMock(return_value=[1.0, 0.0, 0.0])

        multi = await lookup_semantic_cache(
            db,
            vector_store,
            mock_embeddings,
            query="Còn bản macOS thì sao?",
            lang="vi",
            kb_version="kb_v1",
            history=[{"role": "user", "content": "Hỗ trợ Windows không?"}],
        )
        assert multi.hit is False
        assert multi.bypass_reason == "multi_turn"

        live = await lookup_semantic_cache(
            db,
            vector_store,
            mock_embeddings,
            query="What is the latest version?",
            lang="en",
            kb_version="kb_v1",
        )
        assert live.hit is False
        assert live.bypass_reason == "live_intent"
        mock_embeddings.embed_one.assert_not_called()

    async def test_invalidates_when_kb_version_changes_or_entry_expires(
        self,
        db: Database,
        vector_store: SQLiteNumpyVectorStore,
    ) -> None:
        vec = [1.0, 0.0, 0.0]
        embeddings = MappedEmbeddingAdapter({"Does Local MCP work with Cursor?": vec})
        t0 = datetime(2026, 12, 20, 10, 0, 0, tzinfo=UTC)

        await write_semantic_cache(
            db,
            vector_store,
            embeddings=embeddings,
            query="Does Local MCP work with Cursor?",
            answer="Yes, Cursor is supported.",
            lang="en",
            kb_version="kb_old",
            ttl_seconds=60,
            now=lambda: t0,
        )

        # Different kb_version => miss (still returns query_vector for L2 reuse)
        stale_version = await lookup_semantic_cache(
            db,
            vector_store,
            embeddings,
            query="Does Local MCP work with Cursor?",
            lang="en",
            kb_version="kb_new",
            now=lambda: t0,
        )
        assert stale_version.hit is False
        assert stale_version.query_vector == vec

        # Same kb_version after TTL expiry => miss
        expired = await lookup_semantic_cache(
            db,
            vector_store,
            embeddings,
            query="Does Local MCP work with Cursor?",
            lang="en",
            kb_version="kb_old",
            now=lambda: t0 + timedelta(seconds=120),
        )
        assert expired.hit is False
        assert expired.query_vector == vec

    async def test_write_skips_non_cacheable_tools_and_error_responses(
        self,
        db: Database,
        vector_store: SQLiteNumpyVectorStore,
    ) -> None:
        embeddings = MappedEmbeddingAdapter({})

        for tool in ("get_latest_release", "build_handoff_card", "get_hot_data"):
            res = await write_semantic_cache(
                db,
                vector_store,
                embeddings=embeddings,
                query="How do I buy Local MCP Pro?",
                answer="Contact Telegram @khangnguyen81.",
                lang="en",
                kb_version="kb_v1",
                query_vector=[1.0, 0.0, 0.0],
                tools_used=[tool],
            )
            assert res.written is False
            assert res.reason == "non_cacheable_tool"

        err_finish = await write_semantic_cache(
            db,
            vector_store,
            embeddings=embeddings,
            query="How do I buy Local MCP Pro?",
            answer="Error.",
            lang="en",
            kb_version="kb_v1",
            query_vector=[1.0, 0.0, 0.0],
            finish_reason="error",
        )
        assert err_finish.written is False
        assert err_finish.reason == "error_response"

        err_flag = await write_semantic_cache(
            db,
            vector_store,
            embeddings=embeddings,
            query="How do I buy Local MCP Pro?",
            answer="Error.",
            lang="en",
            kb_version="kb_v1",
            query_vector=[1.0, 0.0, 0.0],
            has_error=True,
        )
        assert err_flag.written is False
        assert err_flag.reason == "error_response"

        assert await vector_store.count(SEMANTIC_CACHE_NAMESPACE) == 0
        row = await db.fetchone("SELECT COUNT(*) AS cnt FROM semantic_cache_entries")
        assert row is not None and row["cnt"] == 0

    async def test_disabled_cache_makes_no_embedding_db_or_vector_calls(self) -> None:
        db, store, embeddings = AsyncMock(), AsyncMock(), AsyncMock()
        vector = [1.0, 0.0, 0.0]

        lookup = await lookup_semantic_cache(
            db,
            store,
            embeddings,
            query="Chính sách bảo hành 7 ngày thế nào?",
            lang="vi",
            kb_version="kb_v1",
            query_vector=vector,
            enabled=False,
        )
        assert lookup.hit is False
        assert lookup.bypass_reason == "disabled"
        assert lookup.query_vector == vector

        written = await write_semantic_cache(
            db,
            store,
            embeddings=embeddings,
            query="Chính sách bảo hành 7 ngày thế nào?",
            answer="Dạ bảo hành 7 ngày ạ.",
            lang="vi",
            kb_version="kb_v1",
            enabled=False,
        )
        assert written.written is False
        assert written.reason == "disabled"
        for mock in (db, store, embeddings):
            assert mock.mock_calls == []
