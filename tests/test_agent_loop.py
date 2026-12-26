"""Agent loop & 5 agentic tools tests (1-to-1 parity with test/agent-loop.test.ts)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable

import httpx
import pytest

from app.agent.loop import (
    ChatHistoryMessage,
    SupportAgentDeps,
    SupportAgentInput,
    run_support_agent,
    run_support_agent_stream,
)
from app.agent.product_facts import LAST_KNOWN_RELEASE
from app.cache.answer_version import resolve_answer_cache_version
from app.cache.exact_cache import put_exact_cache
from app.cache.semantic_cache import write_semantic_cache
from app.decision.router import DecisionRouterResult
from app.decision.types import DecisionConfig, DecisionInput, DecisionOutcome
from app.hot_data.store import clear_hot_data_isolate_cache
from app.identity import public_visitor
from app.llm.fallback_router import FallbackLLMRouter
from app.llm.routing_types import RoutingMeta
from app.llm.types import (
    ImageAttachment,
    LLMRequest,
    LLMResponse,
    LLMStreamChunk,
    LLMUsage,
    ToolCall,
)
from app.persona.store import save_agent_persona
from app.persona.types import DEFAULT_LOCAL_MCP_PERSONA_INPUT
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
        assert vi_card.channel == "telegram"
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

        # HTTP 401, invalid JSON, and network errors all fall back to LAST_KNOWN_RELEASE
        def _http_401(request: httpx.Request) -> httpx.Response:
            return httpx.Response(401, text="unauthorized")

        def _bad_json(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text="[]")

        def _net_err(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("network down")

        for handler in (_http_401, _bad_json, _net_err):
            fresh_kv = FakeKVStore()
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as err_client:
                r_err = await execute_get_latest_release(
                    GetLatestReleaseArgs(platform="all"),
                    kv=fresh_kv,
                    manifest_url="https://dl.example.com/manifest.json",
                    http_client=err_client,
                )
                assert r_err["ok"] is True
                assert r_err["stale"] is True
                assert r_err["version"] == LAST_KNOWN_RELEASE.version
                assert r_err["publishedAt"] == LAST_KNOWN_RELEASE.published_at
                serialized = json.dumps(r_err)
                assert "401" not in serialized
                assert "network down" not in serialized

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
            principal=public_visitor(),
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
        cache_ver = await resolve_answer_cache_version(fake_kv, db)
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
        cfg = make_test_config(SEMANTIC_CACHE_ENABLED="true")
        cache_ver = await resolve_answer_cache_version(fake_kv, db)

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
        assert res.handoff_card.channel == "telegram"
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
        cache_ver = await resolve_answer_cache_version(fake_kv, db)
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


class _FixedDecisionRouter:
    def __init__(self, outcome: DecisionOutcome) -> None:
        self._outcome = outcome
        self.calls: list[DecisionInput] = []

    async def decide(self, inp: DecisionInput) -> DecisionRouterResult:
        self.calls.append(inp)
        return DecisionRouterResult(outcome=self._outcome, config=DecisionConfig())


class _StreamingFakeLLM(FakeLLMAdapter):
    def __init__(
        self,
        chunks: list[str],
        *,
        routing_meta: RoutingMeta | None = None,
    ) -> None:
        super().__init__(
            lambda _req, _idx: LLMResponse(
                content="".join(chunks),
                usage=LLMUsage(input_tokens=100, output_tokens=20),
                finish_reason="stop",
                routing_meta=routing_meta,
            )
        )
        self._chunks = chunks
        self._routing_meta = routing_meta

    async def stream(self, req: LLMRequest):  # type: ignore[override]
        self.calls.append(req)
        for part in self._chunks:
            yield LLMStreamChunk(type="delta", text=part)
        yield LLMStreamChunk(
            type="done",
            response=LLMResponse(
                content="".join(self._chunks),
                usage=LLMUsage(input_tokens=100, output_tokens=20),
                finish_reason="stop",
                provider="openai-compatible",
                model=req.model,
                routing_meta=self._routing_meta,
            ),
        )


class TestPhase4SalesLoopAndStreaming:
    @pytest.mark.asyncio
    async def test_decision_router_runs_injects_sales_guidance_and_anti_poisoning_guards(
        self,
        db: Database,
        fake_kv: FakeKVStore,
    ) -> None:
        clear_hot_data_isolate_cache()
        await save_agent_persona(
            db,
            DEFAULT_LOCAL_MCP_PERSONA_INPUT.model_copy(update={"mode": "sales-pro"}),
        )
        vec = SQLiteNumpyVectorStore(db)
        emb = CountingEmbeddingAdapter()

        # 1) cache_safe=False from decision router prevents caching
        router_unsafe = _FixedDecisionRouter(
            DecisionOutcome(
                provider="heuristic",
                model="heuristic-v1",
                tier="high_stakes_closer",
                tier_probs={
                    "faq_simple": 0.05,
                    "standard_consult": 0.15,
                    "high_stakes_closer": 0.80,
                },
                tier_confidence=0.80,
                sales_stage="objection",
                sales_stage_probs={
                    "browsing": 0.05,
                    "discovery": 0.10,
                    "objection": 0.75,
                    "ready_to_buy": 0.05,
                    "support_escalation": 0.05,
                },
                cache_safe=False,
                cache_safe_prob=0.10,
                needs_human=False,
                needs_human_prob=0.20,
                latency_ms=1,
            )
        )
        llm = FakeLLMAdapter(
            lambda _req, _idx: LLMResponse(
                content="Dạ em hiểu anh băn khoăn về chi phí ạ.",
                usage=LLMUsage(input_tokens=1_000_000, output_tokens=500_000),
                finish_reason="stop",
                routing_meta=RoutingMeta(
                    route_id="r-pro",
                    provider="openai-compatible",
                    model="pro-model",
                    tier="closer",
                    fallback_used=False,
                    cache_eligible=True,
                    cost_input_per_1m=2.0,
                    cost_output_per_1m=8.0,
                ),
            )
        )
        deps = SupportAgentDeps(
            db=db,
            kv=fake_kv,
            vector_store=vec,
            embeddings=emb,
            llm=llm,
            decision_router=router_unsafe,
            primary_model="test-primary",
            escalation_model="test-escalation",
            config=make_test_config(),
        )
        res = await run_support_agent(
            SupportAgentInput(query="Giá gói Pro hơi đắt nhỉ?", lang="vi"),
            deps,
        )
        assert res.decision is not None
        assert res.decision.tier == "high_stakes_closer"
        assert res.tier_used == "closer"
        assert res.cache_written is False
        # 1M * $2 + 0.5M * $8 = $6.00
        assert res.est_cost_usd == pytest.approx(6.0, rel=1e-4)
        prompt = llm.calls[-1].messages[-1].content
        assert "<turn_action>" in prompt
        assert "<sales_guidance>" not in prompt

        # 2) fallback_used=True prevents caching even when decision is cache_safe=True
        router_safe = _FixedDecisionRouter(
            DecisionOutcome(
                provider="heuristic",
                model="heuristic-v1",
                tier="faq_simple",
                tier_probs={
                    "faq_simple": 0.90,
                    "standard_consult": 0.08,
                    "high_stakes_closer": 0.02,
                },
                tier_confidence=0.90,
                sales_stage="browsing",
                sales_stage_probs={
                    "browsing": 0.85,
                    "discovery": 0.10,
                    "objection": 0.02,
                    "ready_to_buy": 0.01,
                    "support_escalation": 0.02,
                },
                cache_safe=True,
                cache_safe_prob=0.95,
                needs_human=False,
                needs_human_prob=0.05,
                latency_ms=1,
            )
        )
        llm_fallback = FakeLLMAdapter(
            lambda _req, _idx: LLMResponse(
                content="Local MCP hỗ trợ Windows, macOS và Linux.",
                usage=LLMUsage(input_tokens=100, output_tokens=20),
                finish_reason="stop",
                routing_meta=RoutingMeta(
                    route_id="r-fb",
                    provider="openai-compatible",
                    model="fallback-model",
                    tier="fast",
                    fallback_used=True,
                    cache_eligible=True,
                ),
            )
        )
        res_fb = await run_support_agent(
            SupportAgentInput(query="Local MCP hỗ trợ hệ điều hành nào?", lang="vi"),
            SupportAgentDeps(
                db=db,
                kv=fake_kv,
                vector_store=vec,
                embeddings=emb,
                llm=llm_fallback,
                decision_router=router_safe,
                primary_model="test-primary",
                escalation_model="test-escalation",
                config=make_test_config(),
            ),
        )
        assert res_fb.cache_written is False

        # 3) route.cache_eligible=False prevents caching
        llm_non_eligible = FakeLLMAdapter(
            lambda _req, _idx: LLMResponse(
                content="Local MCP chạy hoàn toàn trên máy bạn.",
                usage=LLMUsage(input_tokens=100, output_tokens=20),
                finish_reason="stop",
                routing_meta=RoutingMeta(
                    route_id="r-cheap",
                    provider="openai-compatible",
                    model="free-model",
                    tier="fast",
                    fallback_used=False,
                    cache_eligible=False,
                ),
            )
        )
        res_ne = await run_support_agent(
            SupportAgentInput(query="Local MCP chạy ở đâu?", lang="vi"),
            SupportAgentDeps(
                db=db,
                kv=fake_kv,
                vector_store=vec,
                embeddings=emb,
                llm=llm_non_eligible,
                decision_router=router_safe,
                primary_model="test-primary",
                escalation_model="test-escalation",
                config=make_test_config(),
            ),
        )
        assert res_ne.cache_written is False

    @pytest.mark.asyncio
    async def test_run_support_agent_stream_emits_status_delta_and_done_events(
        self,
        db: Database,
        fake_kv: FakeKVStore,
    ) -> None:
        clear_hot_data_isolate_cache()
        vec = SQLiteNumpyVectorStore(db)
        emb = CountingEmbeddingAdapter()
        streaming_llm = _StreamingFakeLLM(["Local MCP ", "hỗ trợ ", "Windows và macOS."])
        config = make_test_config()
        router = FallbackLLMRouter(
            db=db,
            config=config,
            adapter_factory=lambda _r: streaming_llm,
        )

        deps = SupportAgentDeps(
            db=db,
            kv=fake_kv,
            vector_store=vec,
            embeddings=emb,
            llm=streaming_llm,
            llm_router=router,
            primary_model="stream-model",
            escalation_model="stream-model",
            config=config,
        )

        events = [
            ev
            async for ev in run_support_agent_stream(
                SupportAgentInput(query="Local MCP chạy trên hệ điều hành nào?", lang="vi"),
                deps,
            )
        ]

        types = [ev.type for ev in events]
        assert "status" in types
        assert "delta" in types
        assert types[-1] == "done"

        deltas = "".join(ev.text or "" for ev in events if ev.type == "delta")
        assert deltas == "Local MCP hỗ trợ Windows và macOS."
        done_res = events[-1].result
        assert done_res is not None
        assert done_res.answer == "Local MCP hỗ trợ Windows và macOS."
        assert done_res.layer == "l3"

    def test_create_support_agent_deps_tolerates_unconfigured_default_llm(
        self,
        db: Database,
        fake_kv: FakeKVStore,
    ) -> None:
        from app.agent.loop import create_support_agent_deps

        vec = SQLiteNumpyVectorStore(db)
        emb = CountingEmbeddingAdapter()
        config = make_test_config(llm_provider="openai-compatible", llm_base_url="")
        deps = create_support_agent_deps(
            db=db,
            kv=fake_kv,
            vector_store=vec,
            config=config,
            embeddings=emb,
        )
        assert deps.llm_router is not None
