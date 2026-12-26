"""Tests for Phase 1: Vietnamese FTS5 RAG normalization, anti-poisoning cache guards,
and auto-purge on negative feedback (1-to-1 parity with test/vietnamese-rag.test.ts).
"""

from __future__ import annotations

from unittest.mock import AsyncMock

from app.agent.loop import SupportAgentDeps, SupportAgentInput, run_support_agent
from app.cache.answer_version import resolve_answer_cache_version
from app.cache.exact_cache import (
    EXACT_CACHE_KV_NAMESPACE,
    KV_KB_VERSION_KEY,
    build_exact_cache_key,
    put_exact_cache,
)
from app.cache.semantic_cache import (
    SEMANTIC_CACHE_NAMESPACE,
    build_semantic_cache_id,
    write_semantic_cache,
)
from app.conversations.store import purge_caches_on_negative_feedback
from app.identity import public_visitor
from app.llm.routing_types import RouteAttempt, RoutingMeta
from app.llm.types import LLMRequest, LLMResponse, LLMUsage, ProviderKind, ToolCall
from app.rag.kb_admin import upsert_kb_doc
from app.rag.retriever import build_fts_query, hybrid_search
from app.rag.vietnamese import (
    build_vietnamese_fts_query,
    expand_contextual_query,
    expand_vietnamese_slang,
    fold_vietnamese,
)
from app.storage.db import Database
from app.storage.vector_store import SQLiteNumpyVectorStore
from tests.conftest import FakeEmbeddingAdapter, FakeKVStore, make_test_config


class _ScriptedLLMAdapter:
    """Minimal scripted LLMAdapter for unit tests."""

    def __init__(
        self,
        responses: list[LLMResponse] | None = None,
        kind: ProviderKind = "gemini",
    ) -> None:
        self.kind: ProviderKind = kind
        self._responses = list(responses or [])

    async def complete(self, req: LLMRequest) -> LLMResponse:
        if not self._responses:
            return LLMResponse(
                content="ok",
                tool_calls=[],
                usage=LLMUsage(input_tokens=10, cached_input_tokens=0, output_tokens=5),
                finish_reason="stop",
                provider=self.kind,
                model=req.model,
            )
        return self._responses.pop(0)


class TestVietnameseFts5Normalization:
    def test_folds_vietnamese_diacritics_and_maps_d_stroke(self) -> None:
        assert fold_vietnamese("Đặt gói Pro được không?") == "dat goi pro duoc khong?"
        assert (
            fold_vietnamese("Hóa đơn VAT cho doanh nghiệp Đắk Lắk")
            == "hoa don vat cho doanh nghiep dak lak"
        )
        assert fold_vietnamese("  Nhiều   khoảng   trắng  ") == "nhieu khoang trang"

    def test_expands_vietnamese_chat_slang_while_preserving_technical_identifiers(self) -> None:
        expanded = expand_vietnamese_slang("gia goi pro bn ko cai dc ib bh sp cty hd ck")
        assert "bao nhiêu" in expanded
        assert "không" in expanded
        assert "được" in expanded
        assert "nhắn tin" in expanded
        assert "bảo hành" in expanded
        assert "sản phẩm" in expanded
        assert "công ty" in expanded
        assert "hóa đơn" in expanded
        assert "chuyển khoản" in expanded

        tech = expand_vietnamese_slang("MCP_LICENSE_KEY 401 ko hoạt động 30k")
        assert "MCP_LICENSE_KEY" in tech
        assert "401" in tech
        assert "30k" in tech
        assert "không" in tech

    def test_filters_accented_stopwords_and_matches_unaccented_slang_against_folded_chunks(
        self,
    ) -> None:
        q_with_accented_stops = build_vietnamese_fts_query(
            "Mình hỏi anh chị là cái gói Pro của bên em có được xuất hóa đơn không ạ?"
        )
        assert '"của"' not in q_with_accented_stops
        assert '"cua"' not in q_with_accented_stops
        assert '"không"' not in q_with_accented_stops
        assert '"khong"' not in q_with_accented_stops
        assert '"được"' not in q_with_accented_stops
        assert '"duoc"' not in q_with_accented_stops
        assert '"mình"' not in q_with_accented_stops
        assert '"Pro"' in q_with_accented_stops
        assert '"hoa"' in q_with_accented_stops
        assert '"don"' in q_with_accented_stops

        slang_fts = build_fts_query("gia goi pro bn ko cai dc")
        assert '"gia"' in slang_fts
        assert '"goi"' in slang_fts
        assert '"pro"' in slang_fts
        assert '"bao"' in slang_fts
        assert '"nhieu"' in slang_fts
        assert '"cai"' in slang_fts
        assert '"khong"' not in slang_fts
        assert '"duoc"' not in slang_fts

        chunk_folded = fold_vietnamese(
            "Bảng giá gói Pro bao nhiêu tiền? Cài đặt trên Windows được không?"
        )
        assert "gia goi pro bao nhieu" in chunk_folded
        assert "duoc khong" in chunk_folded

    def test_expands_short_multi_turn_follow_up_queries(self) -> None:
        expanded = expand_contextual_query(
            "Gói đó có xuất VAT không?",
            history=[
                {"role": "user", "content": "Cho mình hỏi bảng giá gói Pro cho team 20 người"},
                {"role": "assistant", "content": "Dạ gói Pro hiện có giá..."},
            ],
            products_discussed=["Gói Pro"],
        )
        assert "Gói đó có xuất VAT không?" in expanded
        assert "Gói Pro" in expanded
        assert "team 20 người" in expanded

        # Single-turn query stays untouched
        assert expand_contextual_query("Giá gói Pro bao nhiêu?") == "Giá gói Pro bao nhiêu?"

    def test_preserves_meaningful_accented_vietnamese_nouns_while_filtering_stopwords(
        self,
    ) -> None:
        q1 = build_vietnamese_fts_query(
            "Anh chị ơi gói Pro có đọc ảnh và dùng mã giảm giá không ạ?"
        )
        assert '"ảnh"' in q1
        assert '"mã"' in q1
        assert '"giảm"' in q1
        assert '"giá"' in q1
        assert '"chị"' not in q1
        assert '"không"' not in q1
        assert '"ơi"' not in q1

        q2 = build_vietnamese_fts_query(
            "Mình muốn tư vấn chi phí và thanh toán thẻ của gói Pro được không?"
        )
        assert '"tư"' in q2
        assert '"vấn"' in q2
        assert '"chi"' in q2
        assert '"phí"' in q2
        assert '"thẻ"' in q2
        assert '"mình"' not in q2
        assert '"của"' not in q2
        assert '"được"' not in q2
        assert '"không"' not in q2

        q3 = build_vietnamese_fts_query("Cái đó về độ ổn định và vé tham dự thế nào?")
        assert '"độ"' in q3
        assert '"vé"' in q3
        assert '"đó"' not in q3
        assert '"về"' not in q3
        assert '"thế"' not in q3

    async def test_sqlite_fts5_matches_unaccented_vietnamese_query_via_folded_columns(
        self,
        db: Database,
        fake_kv: FakeKVStore,
    ) -> None:
        vector_store = SQLiteNumpyVectorStore(db)
        embeddings = FakeEmbeddingAdapter(dimensions=4)
        await upsert_kb_doc(
            db,
            fake_kv,
            vector_store,
            embeddings,
            source_id="local:vi-pricing-test",
            name="vi-pricing-test.md",
            lang="vi",
            category="pricing",
            content="# Bảng giá gói Pro\n\nGói Pro có xuất hóa đơn VAT cho công ty Đắk Lắk.",
        )

        # Query without diacritics + chat slang ("hd", "cty") must hit FTS5 via folded columns
        res = await hybrid_search(
            db,
            vector_store,
            "bang gia goi pro xuat hd cty dak lak",
            principal=public_visitor(),
            embeddings=None,
            lang="vi",
        )
        assert res.fts_count >= 1
        assert any("Pro" in ch.title or "Đắk Lắk" in ch.content for ch in res.chunks)


class TestAntiPoisoningCacheAndFeedbackPurge:
    async def test_blocks_l0_l1_cache_writes_when_fallback_used(
        self,
        db: Database,
        fake_kv: FakeKVStore,
    ) -> None:
        vector_store = SQLiteNumpyVectorStore(db)
        vector_store.upsert = AsyncMock(wraps=vector_store.upsert)  # type: ignore[method-assign]
        embeddings = FakeEmbeddingAdapter(dimensions=2)

        llm_router = AsyncMock()
        llm_router.complete = AsyncMock(
            return_value=LLMResponse(
                content="Câu trả lời từ model fallback yếu.",
                tool_calls=[],
                usage=LLMUsage(input_tokens=100, cached_input_tokens=0, output_tokens=20),
                finish_reason="stop",
                provider="openai-compatible",
                model="fallback-small",
                routing_meta=RoutingMeta(
                    route_id="fallback-small",
                    provider="openai-compatible",
                    model="fallback-small",
                    fallback_used=True,
                    attempts=[
                        RouteAttempt(
                            route_id="primary",
                            provider="gemini",
                            model="gemini-2.5-flash",
                            ok=False,
                            latency_ms=10,
                        ),
                        RouteAttempt(
                            route_id="fallback-small",
                            provider="openai-compatible",
                            model="fallback-small",
                            ok=True,
                            latency_ms=15,
                        ),
                    ],
                ),
            )
        )

        deps = SupportAgentDeps(
            db=db,
            kv=fake_kv,
            vector_store=vector_store,
            embeddings=embeddings,
            llm=_ScriptedLLMAdapter(),
            llm_router=llm_router,
            primary_model="gemini-2.5-flash",
            escalation_model="gemini-2.5-pro",
            config=make_test_config(),
        )

        res = await run_support_agent(
            SupportAgentInput(query="Gói Pro có hỗ trợ Windows 11 không?", lang="vi"),
            deps,
        )
        if deps._background_tasks:
            for t in list(deps._background_tasks):
                await t

        assert res.fallback_used is True
        assert res.cache_written is False
        exact_keys = [
            k
            for (ns, k) in fake_kv.store
            if ns == EXACT_CACHE_KV_NAMESPACE and k.startswith("exact:")
        ]
        assert exact_keys == []
        vector_store.upsert.assert_not_called()

    async def test_blocks_l0_l1_cache_writes_when_handoff_card_present(
        self,
        db: Database,
        fake_kv: FakeKVStore,
    ) -> None:
        vector_store = SQLiteNumpyVectorStore(db)
        vector_store.upsert = AsyncMock(wraps=vector_store.upsert)  # type: ignore[method-assign]
        embeddings = FakeEmbeddingAdapter(dimensions=2)

        llm = _ScriptedLLMAdapter(
            responses=[
                LLMResponse(
                    content="",
                    tool_calls=[
                        ToolCall(
                            id="tc-1",
                            name="build_handoff_card",
                            arguments={
                                "intent": "buy_pro",
                                "summary": "Khách muốn mua gói Pro cho team 20 người",
                                "lang": "vi",
                            },
                        )
                    ],
                    usage=LLMUsage(input_tokens=100, cached_input_tokens=0, output_tokens=20),
                    finish_reason="tool_calls",
                    provider="gemini",
                    model="gemini-2.5-flash",
                ),
                LLMResponse(
                    content="Em đã chuẩn bị thông tin liên hệ Telegram @khangnguyen81 cho anh/chị ạ.",
                    tool_calls=[],
                    usage=LLMUsage(input_tokens=120, cached_input_tokens=0, output_tokens=30),
                    finish_reason="stop",
                    provider="gemini",
                    model="gemini-2.5-flash",
                ),
            ]
        )

        deps = SupportAgentDeps(
            db=db,
            kv=fake_kv,
            vector_store=vector_store,
            embeddings=embeddings,
            llm=llm,
            primary_model="gemini-2.5-flash",
            escalation_model="gemini-2.5-pro",
            config=make_test_config(),
        )

        res = await run_support_agent(
            SupportAgentInput(query="Mình muốn đăng ký gói Pro cho công ty", lang="vi"),
            deps,
        )
        if deps._background_tasks:
            for t in list(deps._background_tasks):
                await t

        assert res.handoff_card is not None
        assert res.cache_written is False
        exact_keys = [
            k
            for (ns, k) in fake_kv.store
            if ns == EXACT_CACHE_KV_NAMESPACE and k.startswith("exact:")
        ]
        assert exact_keys == []
        vector_store.upsert.assert_not_called()

    async def test_purges_l0_and_l1_caches_on_thumbs_down(
        self,
        db: Database,
        fake_kv: FakeKVStore,
    ) -> None:
        vector_store = SQLiteNumpyVectorStore(db)
        delete_spy = AsyncMock(wraps=vector_store.delete_by_ids)
        vector_store.delete_by_ids = delete_spy  # type: ignore[method-assign]

        query = "Giá gói Pro hiện tại là bao nhiêu?"
        await fake_kv.put(EXACT_CACHE_KV_NAMESPACE, KV_KB_VERSION_KEY, "v1")
        kb_version = await resolve_answer_cache_version(fake_kv, db)

        # Seed L0 & L1 caches
        await put_exact_cache(
            fake_kv,
            kb_version=kb_version,
            lang="vi",
            query=query,
            answer="Câu trả lời bị sai giá.",
            sources=["pricing"],
        )
        exact_key, _, _ = build_exact_cache_key(kb_version, "vi", query)
        assert await fake_kv.get(EXACT_CACHE_KV_NAMESPACE, exact_key) is not None

        await write_semantic_cache(
            db,
            vector_store,
            query=query,
            answer="Câu trả lời bị sai giá.",
            lang="vi",
            kb_version=kb_version,
            query_vector=[0.5, 0.5],
            sources=["pricing"],
        )
        sem_id = build_semantic_cache_id(kb_version, "vi", query)
        row_before = await db.fetchone(
            "SELECT id FROM semantic_cache_entries WHERE id = ?",
            (sem_id,),
        )
        assert row_before is not None

        # Trigger anti-poisoning purge as on rating == "down"
        purged = await purge_caches_on_negative_feedback(
            db,
            fake_kv,
            vector_store,
            lang="vi",
            user_question=query,
        )

        assert purged.exact_key == exact_key
        assert await fake_kv.get(EXACT_CACHE_KV_NAMESPACE, exact_key) is None
        row_after = await db.fetchone(
            "SELECT id FROM semantic_cache_entries WHERE id = ?",
            (sem_id,),
        )
        assert row_after is None
        assert sem_id in purged.semantic_deleted_ids
        delete_spy.assert_awaited_with(SEMANTIC_CACHE_NAMESPACE, [sem_id])

    async def test_retries_once_on_transient_llm_router_error(
        self,
        db: Database,
        fake_kv: FakeKVStore,
    ) -> None:
        vector_store = SQLiteNumpyVectorStore(db)
        embeddings = FakeEmbeddingAdapter(dimensions=2)

        complete_mock = AsyncMock(
            side_effect=[
                RuntimeError("Upstream HTTP 502 Bad Gateway"),
                LLMResponse(
                    content="Dạ gói Pro giá 20.000đ/tháng/máy ạ.",
                    tool_calls=[],
                    usage=LLMUsage(input_tokens=80, cached_input_tokens=0, output_tokens=15),
                    finish_reason="stop",
                    provider="gemini",
                    model="gemini-2.5-flash",
                    routing_meta=RoutingMeta(
                        route_id="primary",
                        provider="gemini",
                        model="gemini-2.5-flash",
                        fallback_used=False,
                        attempts=[
                            RouteAttempt(
                                route_id="primary",
                                provider="gemini",
                                model="gemini-2.5-flash",
                                ok=True,
                                latency_ms=12,
                            )
                        ],
                    ),
                ),
            ]
        )
        llm_router = AsyncMock()
        llm_router.complete = complete_mock

        deps = SupportAgentDeps(
            db=db,
            kv=fake_kv,
            vector_store=vector_store,
            embeddings=embeddings,
            llm=_ScriptedLLMAdapter(),
            llm_router=llm_router,
            primary_model="gemini-2.5-flash",
            escalation_model="gemini-2.5-pro",
            config=make_test_config(),
        )

        res = await run_support_agent(
            SupportAgentInput(query="Giá gói Pro bao nhiêu?", lang="vi"),
            deps,
        )
        if deps._background_tasks:
            for t in list(deps._background_tasks):
                await t

        assert complete_mock.await_count == 2
        assert "20.000đ" in res.answer
