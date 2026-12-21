"""Agent loop & 5 agentic tools tests (1-to-1 parity with test/agent-loop.test.ts)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

import httpx
import pytest

from app.agent.loop import (
    ChatHistoryMessage,
    SupportAgentDeps,
    SupportAgentInput,
    run_support_agent,
)
from app.cache.exact_cache import put_exact_cache
from app.cache.semantic_cache import write_semantic_cache
from app.hot_data.store import clear_hot_data_isolate_cache, compose_cache_version
from app.llm.types import (
    ImageAttachment,
    LLMRequest,
    LLMResponse,
    LLMUsage,
    ToolCall,
)
from app.rag.retriever import KB_VECTOR_NAMESPACE
from app.storage.db import Database
from app.storage.vector_store import SQLiteNumpyVectorStore, VectorRecord
from app.tools.build_handoff_card import BuildHandoffCardArgs, execute_build_handoff_card
from app.tools.diagnose_setup import DiagnoseSetupArgs, execute_diagnose_setup
from app.tools.get_latest_release import GetLatestReleaseArgs, execute_get_latest_release
from app.tools.search_kb import SearchKbArgs, execute_search_kb
from tests.conftest import FakeEmbeddingAdapter, FakeKVStore, make_test_config


class FakeLLMAdapter:
    """Scripted LLMAdapter recording all requests for deterministic agent-loop tests."""

    def __init__(
        self,
        handler: Callable[[LLMRequest, int], LLMResponse],
    ) -> None:
        self._handler = handler
        self.calls: list[LLMRequest] = []

    @property
    def provider(self) -> str:
        return "openai-compatible"

    async def complete(self, req: LLMRequest) -> LLMResponse:
        idx = len(self.calls)
        self.calls.append(req)
        return self._handler(req, idx)


class CountingEmbeddingAdapter(FakeEmbeddingAdapter):
    def __init__(self) -> None:
        super().__init__(dimensions=8)
        self.embed_one_calls = 0

    async def embed_one(self, text: str) -> list[float]:
        self.embed_one_calls += 1
        return await super().embed_one(text)


async def _seed_kb_chunk(
    db: Database,
    vector_store: SQLiteNumpyVectorStore,
    embeddings: FakeEmbeddingAdapter,
    *,
    chunk_id: str = "chunk_pricing_1",
    doc_id: str = "pricing",
    lang: str = "vi",
    category: str = "pricing",
    title: str = "Bảng giá Local MCP",
    content: str = "Local MCP có gói Free 0đ và gói Pro 199.000đ/tháng.",
) -> None:
    await db.execute(
        """INSERT INTO kb_chunks
             (id, source_id, doc_id, lang, category, title, content, token_count, content_hash, kb_version)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (chunk_id, "src_pricing", doc_id, lang, category, title, content, 24, "hash_p1", "v0"),
    )
    vec = await embeddings.embed_one(f"{title}\n\n{content}")
    await vector_store.upsert(
        KB_VECTOR_NAMESPACE,
        [
            VectorRecord(
                id=chunk_id,
                values=vec,
                metadata={
                    "source_id": "src_pricing",
                    "doc_id": doc_id,
                    "lang": lang,
                    "category": category,
                    "title": title,
                },
            )
        ],
    )


class TestAgenticTools:
    @pytest.mark.asyncio
    async def test_diagnose_setup_covers_all_6_deterministic_playbooks(self) -> None:
        symptoms = [
            "tunnel_failed",
            "auth_401_403",
            "smartscreen_gatekeeper",
            "linux_glibc",
            "path_denied",
            "mobile_sync",
        ]
        for symptom in symptoms:
            res = execute_diagnose_setup(
                DiagnoseSetupArgs(
                    os="windows",
                    client="claude",
                    symptom=symptom,  # type: ignore[arg-type]
                )
            )
            assert res["symptom"] == symptom
            assert len(res["steps"]) >= 2

    @pytest.mark.asyncio
    async def test_build_handoff_card_zalo_vi_and_telegram_en_logs_to_db(
        self,
        db: Database,
    ) -> None:
        vi_card, vi_res = await execute_build_handoff_card(
            BuildHandoffCardArgs(
                intent="buy_pro",
                os="windows",
                lang="vi",
                summary="Cần báo giá 20 seats cho công ty",
            ),
            db=db,
        )
        assert vi_card.channel == "zalo"
        assert vi_res["logged"] is True

        en_card, en_res = await execute_build_handoff_card(
            BuildHandoffCardArgs(
                intent="troubleshooting_escalation",
                os="macos",
                lang="en",
                summary="App crashes on macOS Sonoma",
            ),
            db=db,
        )
        assert en_card.channel == "telegram"
        assert en_res["logged"] is True

        row = await db.fetchone("SELECT COUNT(*) AS count FROM handoff_leads")
        assert row is not None and int(row["count"]) == 2

    @pytest.mark.asyncio
    async def test_get_latest_release_uses_5min_kv_cache_and_handles_network_error(
        self,
        fake_kv: FakeKVStore,
    ) -> None:
        call_count = 0

        def _ok_handler(request: httpx.Request) -> httpx.Response:
            nonlocal call_count
            call_count += 1
            return httpx.Response(
                200,
                json={
                    "version": "2.4.1",
                    "publishedAt": "2026-12-20T00:00:00Z",
                    "downloads": {
                        "windows": "https://dl.example.com/local-mcp-2.4.1.exe",
                        "macos": "https://dl.example.com/local-mcp-2.4.1.dmg",
                        "linux": "https://dl.example.com/local-mcp-2.4.1.AppImage",
                    },
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(_ok_handler)) as client:
            r1 = await execute_get_latest_release(
                GetLatestReleaseArgs(platform="macos"),
                kv=fake_kv,
                manifest_url="https://dl.example.com/manifest.json",
                http_client=client,
            )
            assert r1["ok"] is True
            assert r1["version"] == "2.4.1"
            assert r1["cached"] is False
            assert r1["asset"] is not None
            assert r1["asset"]["platform"] == "macos"

            # Second call hits KV cache (no extra HTTP call)
            r2 = await execute_get_latest_release(
                GetLatestReleaseArgs(platform="windows"),
                kv=fake_kv,
                manifest_url="https://dl.example.com/manifest.json",
                http_client=client,
            )
            assert r2["ok"] is True
            assert r2["cached"] is True
            assert call_count == 1

        # Network error -> graceful ok: false
        def _err_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("network down")

        fresh_kv = FakeKVStore()
        async with httpx.AsyncClient(transport=httpx.MockTransport(_err_handler)) as err_client:
            r_err = await execute_get_latest_release(
                GetLatestReleaseArgs(platform="all"),
                kv=fresh_kv,
                manifest_url="https://dl.example.com/manifest.json",
                http_client=err_client,
            )
            assert r_err["ok"] is False
            assert "error" in r_err

    @pytest.mark.asyncio
    async def test_search_kb_returns_ranked_chunks(
        self,
        db: Database,
    ) -> None:
        vec = SQLiteNumpyVectorStore(db)
        emb = FakeEmbeddingAdapter()
        await _seed_kb_chunk(db, vec, emb)

        res = await execute_search_kb(
            SearchKbArgs(query="bảng giá Local MCP", lang="vi"),
            db=db,
            vector_store=vec,
            embeddings=emb,
        )
        assert res["count"] >= 1
        assert res["results"][0]["category"] == "pricing"


class TestAgentLoopFunnel:
    @pytest.mark.asyncio
    async def test_l0_exact_cache_hit_short_circuits_without_llm(
        self,
        db: Database,
        fake_kv: FakeKVStore,
    ) -> None:
        clear_hot_data_isolate_cache()
        vec = SQLiteNumpyVectorStore(db)
        emb = CountingEmbeddingAdapter()
        llm = FakeLLMAdapter(
            lambda req, idx: LLMResponse(content="should-not-be-called", finish_reason="stop")
        )
        cfg = make_test_config()
        cache_ver = compose_cache_version("v0", "h0")
        await put_exact_cache(
            fake_kv,
            kb_version=cache_ver,
            lang="vi",
            query="giá gói pro là bao nhiêu",
            answer="Gói Pro có giá 199.000đ/tháng.",
            sources=["pricing"],
        )

        deps = SupportAgentDeps(
            db=db,
            kv=fake_kv,
            vector_store=vec,
            embeddings=emb,
            llm=llm,
            primary_model="test-primary",
            escalation_model="test-escalation",
            config=cfg,
        )
        res = await run_support_agent(
            SupportAgentInput(query="Giá gói Pro là bao nhiêu?", lang="vi"),
            deps,
        )
        assert res.layer == "l0"
        assert "199.000đ" in res.answer
        assert len(llm.calls) == 0
        assert emb.embed_one_calls == 0

    @pytest.mark.asyncio
    async def test_l1_semantic_cache_hit_skips_llm(
        self,
        db: Database,
        fake_kv: FakeKVStore,
    ) -> None:
        clear_hot_data_isolate_cache()
        vec = SQLiteNumpyVectorStore(db)
        emb = CountingEmbeddingAdapter()
        llm = FakeLLMAdapter(
            lambda req, idx: LLMResponse(content="should-not-be-called", finish_reason="stop")
        )
        cfg = make_test_config()
        cache_ver = compose_cache_version("v0", "h0")

        q_vec = await emb.embed_one("Cài đặt Local MCP trên Windows như thế nào?")
        await write_semantic_cache(
            db=db,
            vector_store=vec,
            query_vector=q_vec,
            query="Cài đặt Local MCP trên Windows như thế nào?",
            answer="Tải file .exe và chạy trình cài đặt.",
            sources=["install"],
            lang="vi",
            kb_version=cache_ver,
        )

        deps = SupportAgentDeps(
            db=db,
            kv=fake_kv,
            vector_store=vec,
            embeddings=emb,
            llm=llm,
            primary_model="test-primary",
            escalation_model="test-escalation",
            config=cfg,
        )
        res = await run_support_agent(
            SupportAgentInput(query="Cài đặt Local MCP trên Windows như thế nào?", lang="vi"),
            deps,
        )
        assert res.layer == "l1"
        assert "Tải file .exe" in res.answer
        assert len(llm.calls) == 0

    @pytest.mark.asyncio
    async def test_l1_to_l2_reuses_query_vector_and_writes_back_to_l0_l1(
        self,
        db: Database,
        fake_kv: FakeKVStore,
    ) -> None:
        clear_hot_data_isolate_cache()
        vec = SQLiteNumpyVectorStore(db)
        emb = CountingEmbeddingAdapter()
        await _seed_kb_chunk(db, vec, emb)
        emb.embed_one_calls = 0

        llm = FakeLLMAdapter(
            lambda req, idx: LLMResponse(
                content="Local MCP có gói Free 0đ và Pro 199.000đ/tháng.",
                usage=LLMUsage(input_tokens=300, cached_input_tokens=150, output_tokens=40),
                finish_reason="stop",
            )
        )
        deps = SupportAgentDeps(
            db=db,
            kv=fake_kv,
            vector_store=vec,
            embeddings=emb,
            llm=llm,
            primary_model="test-primary",
            escalation_model="test-escalation",
            config=make_test_config(),
        )
        res = await run_support_agent(
            SupportAgentInput(query="Bảng giá Local MCP mới nhất", lang="vi"),
            deps,
        )
        assert res.layer == "l3"
        assert res.cache_written is True
        # Embedding was computed ONLY ONCE and reused from L1 -> L2
        assert emb.embed_one_calls == 1

        # Wait for any background tasks
        if deps._background_tasks:
            await asyncio.gather(*deps._background_tasks, return_exceptions=True)

        # Follow-up identical query now hits L0
        res2 = await run_support_agent(
            SupportAgentInput(query="Bảng giá Local MCP mới nhất", lang="vi"),
            deps,
        )
        assert res2.layer == "l0"

    @pytest.mark.asyncio
    async def test_tool_calls_non_cacheable_tool_skips_cache_and_attaches_handoff_card(
        self,
        db: Database,
        fake_kv: FakeKVStore,
    ) -> None:
        clear_hot_data_isolate_cache()
        vec = SQLiteNumpyVectorStore(db)
        emb = CountingEmbeddingAdapter()

        def _handler(req: LLMRequest, idx: int) -> LLMResponse:
            if idx == 0:
                return LLMResponse(
                    content="",
                    tool_calls=[
                        ToolCall(
                            id="tc_1",
                            name="build_handoff_card",
                            arguments={
                                "intent": "buy_pro",
                                "lang": "vi",
                                "summary": "Khách cần báo giá doanh nghiệp",
                            },
                        )
                    ],
                    usage=LLMUsage(input_tokens=200, output_tokens=30),
                    finish_reason="tool_calls",
                )
            return LLMResponse(
                content="Mình đã tạo thẻ liên hệ Zalo để đội ngũ báo giá hỗ trợ bạn ngay.",
                usage=LLMUsage(input_tokens=250, output_tokens=35),
                finish_reason="stop",
            )

        llm = FakeLLMAdapter(_handler)
        deps = SupportAgentDeps(
            db=db,
            kv=fake_kv,
            vector_store=vec,
            embeddings=emb,
            llm=llm,
            primary_model="test-primary",
            escalation_model="test-escalation",
            config=make_test_config(),
        )
        res = await run_support_agent(
            SupportAgentInput(query="Cho mình gặp tư vấn viên báo giá doanh nghiệp", lang="vi"),
            deps,
        )
        assert res.layer == "l3"
        assert "build_handoff_card" in res.tools_used
        assert res.handoff_card is not None
        assert res.handoff_card.channel == "zalo"
        # build_handoff_card is non-cacheable
        assert res.cache_written is False

    @pytest.mark.asyncio
    async def test_primary_llm_error_escalates_to_escalation_model(
        self,
        db: Database,
        fake_kv: FakeKVStore,
    ) -> None:
        clear_hot_data_isolate_cache()
        vec = SQLiteNumpyVectorStore(db)
        emb = CountingEmbeddingAdapter()

        def _handler(req: LLMRequest, idx: int) -> LLMResponse:
            if req.model == "test-primary":
                return LLMResponse(
                    content="",
                    finish_reason="error",
                    error_message="Primary overloaded 503",
                )
            return LLMResponse(
                content="Recovered via escalation model.",
                usage=LLMUsage(input_tokens=100, output_tokens=20),
                finish_reason="stop",
            )

        llm = FakeLLMAdapter(_handler)
        deps = SupportAgentDeps(
            db=db,
            kv=fake_kv,
            vector_store=vec,
            embeddings=emb,
            llm=llm,
            primary_model="test-primary",
            escalation_model="test-escalation",
            config=make_test_config(),
        )
        res = await run_support_agent(
            SupportAgentInput(query="Xin chào, hướng dẫn cài đặt giúp mình", lang="vi"),
            deps,
        )
        assert res.escalated is True
        assert res.answer == "Recovered via escalation model."
        assert [c.model for c in llm.calls] == ["test-primary", "test-escalation"]

    @pytest.mark.asyncio
    async def test_budget_degradation_skips_llm_and_returns_handoff_card(
        self,
        db: Database,
        fake_kv: FakeKVStore,
    ) -> None:
        clear_hot_data_isolate_cache()
        vec = SQLiteNumpyVectorStore(db)
        emb = CountingEmbeddingAdapter()
        await _seed_kb_chunk(db, vec, emb)
        llm = FakeLLMAdapter(
            lambda req, idx: LLMResponse(content="must-not-run", finish_reason="stop")
        )
        deps = SupportAgentDeps(
            db=db,
            kv=fake_kv,
            vector_store=vec,
            embeddings=emb,
            llm=llm,
            primary_model="test-primary",
            escalation_model="test-escalation",
            config=make_test_config(),
        )
        res = await run_support_agent(
            SupportAgentInput(
                query="Bảng giá Local MCP",
                lang="vi",
                budget_exceeded=True,
            ),
            deps,
        )
        assert res.layer == "budget_degraded"
        assert len(llm.calls) == 0
        assert res.handoff_card is not None

    @pytest.mark.asyncio
    async def test_image_attachment_bypasses_l0_l1_and_supports_image_only_turn(
        self,
        db: Database,
        fake_kv: FakeKVStore,
    ) -> None:
        clear_hot_data_isolate_cache()
        vec = SQLiteNumpyVectorStore(db)
        emb = CountingEmbeddingAdapter()
        cache_ver = compose_cache_version("v0", "h0")
        await put_exact_cache(
            fake_kv,
            kb_version=cache_ver,
            lang="vi",
            query="lỗi này là gì",
            answer="Old text-only cached answer",
            sources=[],
        )

        llm = FakeLLMAdapter(
            lambda req, idx: LLMResponse(
                content="Ảnh chụp màn hình báo lỗi cổng 3000 đang bị chiếm.",
                usage=LLMUsage(input_tokens=400, output_tokens=30),
                finish_reason="stop",
            )
        )
        deps = SupportAgentDeps(
            db=db,
            kv=fake_kv,
            vector_store=vec,
            embeddings=emb,
            llm=llm,
            primary_model="test-primary",
            escalation_model="test-escalation",
            config=make_test_config(),
        )
        img = ImageAttachment(
            mime_type="image/png",
            data="iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==",
        )

        # With image: bypasses L0 exact cache
        res = await run_support_agent(
            SupportAgentInput(query="Lỗi này là gì?", lang="vi", images=[img]),
            deps,
        )
        assert res.layer == "l3"
        assert "cổng 3000" in res.answer
        assert res.cache_written is False

        # Image-only turn (empty query text)
        res_img_only = await run_support_agent(
            SupportAgentInput(query="", lang="en", images=[img]),
            deps,
        )
        assert res_img_only.layer == "l3"
        assert len(llm.calls) == 2
        assert llm.calls[1].messages[-1].images is not None

    @pytest.mark.asyncio
    async def test_multi_turn_history_skips_cache_write(
        self,
        db: Database,
        fake_kv: FakeKVStore,
    ) -> None:
        clear_hot_data_isolate_cache()
        vec = SQLiteNumpyVectorStore(db)
        emb = CountingEmbeddingAdapter()
        llm = FakeLLMAdapter(
            lambda req, idx: LLMResponse(
                content="Đúng rồi, gói Pro hỗ trợ nhiều máy hơn.",
                usage=LLMUsage(input_tokens=200, output_tokens=25),
                finish_reason="stop",
            )
        )
        deps = SupportAgentDeps(
            db=db,
            kv=fake_kv,
            vector_store=vec,
            embeddings=emb,
            llm=llm,
            primary_model="test-primary",
            escalation_model="test-escalation",
            config=make_test_config(),
        )
        res = await run_support_agent(
            SupportAgentInput(
                query="Vậy còn gói Pro thì sao?",
                lang="vi",
                history=[
                    ChatHistoryMessage(role="user", content="Gói Free dùng được mấy máy?"),
                    ChatHistoryMessage(role="assistant", content="Gói Free dùng trên 1 máy."),
                ],
            ),
            deps,
        )
        assert res.layer == "l3"
        assert res.cache_written is False
