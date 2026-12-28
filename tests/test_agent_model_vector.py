"""Unit tests for per-agent model/retrieval/persona persistence, router route filtering,
and per-KB vector namespace + search_mode retrieval."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import pytest

from app.custom_agents.store import (
    AgentInput,
    get_agent,
    list_agents,
    resolve_agent,
    save_agent,
)
from app.custom_agents.types import (
    AgentModelConfig,
    AgentPersonaOverride,
    AgentRetrievalConfig,
)
from app.identity import Principal, public_visitor
from app.llm.fallback_router import FallbackLLMRouter
from app.llm.routing_store import clear_isolate_routing_cache, save_routing_config
from app.llm.routing_types import ModelRouteConfig, ModelRoutingConfigInput
from app.llm.types import (
    LLMAdapter,
    LLMMessage,
    LLMProviderError,
    LLMRequest,
    LLMResponse,
    LLMStreamChunk,
    LLMUsage,
)
from app.rag.bases import create_base, get_base_namespaces, list_bases
from app.rag.kb_admin import delete_kb_doc, upsert_kb_doc
from app.rag.retriever import KB_VECTOR_NAMESPACE, hybrid_search
from app.storage.db import Database
from app.storage.vector_store import SQLiteNumpyVectorStore, VectorRecord
from tests.conftest import FakeEmbeddingAdapter, FakeKVStore, make_test_config


class _StubAdapter(LLMAdapter):
    def __init__(self, route_id: str, called: list[str]) -> None:
        self._route_id = route_id
        self._called = called

    async def complete(self, req: LLMRequest) -> LLMResponse:
        self._called.append(self._route_id)
        return LLMResponse(
            content=f"reply-from-{self._route_id}",
            model=req.model,
            finish_reason="stop",
            usage=LLMUsage(input_tokens=5, output_tokens=5),
        )

    async def stream(self, req: LLMRequest) -> AsyncIterator[LLMStreamChunk]:
        self._called.append(self._route_id)
        yield LLMStreamChunk(type="text", delta=f"reply-from-{self._route_id}")
        yield LLMStreamChunk(type="done", finish_reason="stop")


class _CountingEmbeddingAdapter(FakeEmbeddingAdapter):
    def __init__(self, dimensions: int = 8) -> None:
        super().__init__(dimensions=dimensions)
        self.embed_one_calls = 0

    async def embed_one(self, text: str) -> list[float]:
        self.embed_one_calls += 1
        return await super().embed_one(text)


class TestCustomAgentConfigPersistence:
    async def test_save_load_and_resolve_with_all_configs(self, db: Database) -> None:
        now = datetime(2026, 12, 28, 4, 0, 0, tzinfo=UTC)
        data = AgentInput.model_validate(
            {
                "name": "VIP Concierge",
                "instructions": "Support VIP customers.",
                "tools": ["build_handoff_card"],
                "handoffRule": "after_attempts",
                "knowledgeBaseIds": ["public"],
                "modelConfig": {
                    "routeIds": ["route-pro", "route-fast"],
                    "preferredTier": "closer",
                    "decisionRouterMode": "heuristic",
                    "temperature": 0.3,
                    "maxTokens": 1024,
                },
                "retrievalConfig": {
                    "topK": 6,
                    "maxContextTokens": 2400,
                    "searchMode": "vector",
                    "semanticCacheEnabled": False,
                },
                "persona": {
                    "botPronoun": "mình",
                    "userPronoun": "anh/chị",
                    "warmthLevel": 4,
                    "useEmoji": "subtle",
                    "maxParagraphLines": 4,
                    "bannedPhrases": ["không biết"],
                    "hotline": "1900-9999",
                    "strictGuardrails": ["Không bịa giá"],
                },
            }
        )

        saved = await save_agent(db, data, now=now)
        assert saved is not None

        loaded = await get_agent(db, saved.id)
        assert loaded is not None
        assert loaded.model_config == AgentModelConfig(
            route_ids=["route-pro", "route-fast"],
            preferred_tier="closer",
            decision_router_mode="heuristic",
            temperature=0.3,
            max_tokens=1024,
        )
        assert loaded.retrieval_config == AgentRetrievalConfig(
            top_k=6,
            max_context_tokens=2400,
            search_mode="vector",
            semantic_cache_enabled=False,
        )
        assert loaded.persona.bot_pronoun == "mình"
        assert loaded.persona.hotline == "1900-9999"
        assert loaded.persona.banned_phrases == ["không biết"]

        api_dict = loaded.to_api_dict()
        assert api_dict["modelConfig"]["routeIds"] == ["route-pro", "route-fast"]
        assert api_dict["modelConfig"]["preferredTier"] == "closer"
        assert api_dict["retrievalConfig"] == {
            "topK": 6,
            "maxContextTokens": 2400,
            "searchMode": "vector",
            "semanticCacheEnabled": False,
        }
        assert api_dict["persona"]["botPronoun"] == "mình"
        assert api_dict["persona"]["hotline"] == "1900-9999"

        profile, principal = await resolve_agent(db, saved.id, session_id="s-1")
        assert profile is not None
        assert profile.model_config == loaded.model_config
        assert profile.retrieval_config == loaded.retrieval_config
        assert principal.policy_ids == frozenset({"public"})

    async def test_backward_compatible_defaults_and_version_sensitivity(self, db: Database) -> None:
        now = datetime(2026, 12, 28, 4, 0, 0, tzinfo=UTC)
        minimal = AgentInput.model_validate({"name": "Basic", "instructions": "Answer questions."})
        saved = await save_agent(db, minimal, now=now)
        assert saved is not None
        assert saved.model_config == AgentModelConfig()
        assert saved.retrieval_config == AgentRetrievalConfig()
        assert saved.persona == AgentPersonaOverride()
        assert saved.to_api_dict()["persona"] == {}
        v0 = saved.version

        # Updating modelConfig changes version
        updated_model = await save_agent(
            db,
            AgentInput.model_validate(
                {
                    "name": "Basic",
                    "instructions": "Answer questions.",
                    "modelConfig": {"preferredTier": "fast"},
                }
            ),
            agent_id=saved.id,
            now=now,
        )
        assert updated_model is not None
        assert updated_model.version != v0

        # Updating retrievalConfig changes version
        updated_ret = await save_agent(
            db,
            AgentInput.model_validate(
                {
                    "name": "Basic",
                    "instructions": "Answer questions.",
                    "modelConfig": {"preferredTier": "fast"},
                    "retrievalConfig": {"topK": 8},
                }
            ),
            agent_id=saved.id,
            now=now,
        )
        assert updated_ret is not None
        assert updated_ret.version != updated_model.version

        # Updating persona changes version
        updated_persona = await save_agent(
            db,
            AgentInput.model_validate(
                {
                    "name": "Basic",
                    "instructions": "Answer questions.",
                    "modelConfig": {"preferredTier": "fast"},
                    "retrievalConfig": {"topK": 8},
                    "persona": {"botPronoun": "em"},
                }
            ),
            agent_id=saved.id,
            now=now,
        )
        assert updated_persona is not None
        assert updated_persona.version != updated_ret.version

        agents = await list_agents(db)
        assert len(agents) == 1
        assert agents[0].persona.bot_pronoun == "em"


class TestFallbackRouterAllowedRouteIds:
    async def _setup_router(self, db: Database) -> tuple[FallbackLLMRouter, list[str]]:
        clear_isolate_routing_cache()
        cfg = make_test_config(
            LLM_API_KEY="key-openai",
            GEMINI_API_KEY="key-gemini",
            OPENAI_API_KEY="key-openai2",
        )
        await save_routing_config(
            db,
            ModelRoutingConfigInput(
                routes=[
                    ModelRouteConfig(
                        id="route-a",
                        label="Route A (fast)",
                        provider="openai-compatible",
                        baseUrl="https://api.openai.com/v1",
                        model="gpt-4o-mini",
                        apiKeyEnv="LLM_API_KEY",
                        supportsVision=True,
                        supportsTools=True,
                        enabled=True,
                        priority=1,
                        tier="fast",
                    ),
                    ModelRouteConfig(
                        id="route-b",
                        label="Route B (closer)",
                        provider="gemini",
                        model="gemini-2.5-pro",
                        apiKeyEnv="GEMINI_API_KEY",
                        supportsVision=True,
                        supportsTools=True,
                        enabled=True,
                        priority=2,
                        tier="closer",
                    ),
                    ModelRouteConfig(
                        id="route-c-disabled",
                        label="Route C (disabled)",
                        provider="openai",
                        model="gpt-4.1",
                        apiKeyEnv="OPENAI_API_KEY",
                        supportsVision=True,
                        supportsTools=True,
                        enabled=False,
                        priority=3,
                        tier="closer",
                    ),
                ],
                cooldownSeconds=60,
                retryableStatusCodes=[429, 500, 502, 503, 504],
                maxRetriesPerRequest=1,
            ),
        )
        called: list[str] = []
        router = FallbackLLMRouter(
            db=db,
            config=cfg,
            adapter_factory=lambda route: _StubAdapter(route.id, called),
            max_transient_rounds=1,
            transient_retry_backoff_ms=0,
        )
        return router, called

    async def test_allowed_route_ids_filters_and_preserves_order(self, db: Database) -> None:
        router, called = await self._setup_router(db)
        req = LLMRequest(
            model="unused",
            messages=[LLMMessage(role="user", content="Hello")],
        )

        # Explicitly prefer route-b over route-a (reverse of global priority)
        res = await router.complete(req, allowed_route_ids=["route-b", "route-a"])
        assert res.content == "reply-from-route-b"
        assert res.routing_meta is not None
        assert res.routing_meta.route_id == "route-b"
        assert res.routing_meta.fallback_used is False
        assert called == ["route-b"]

        # With preferred_tier="fast", route-a moves ahead of route-b while still scoped
        called.clear()
        res_fast = await router.complete(
            req, preferred_tier="fast", allowed_route_ids=["route-b", "route-a"]
        )
        assert res_fast.routing_meta is not None
        assert res_fast.routing_meta.route_id == "route-a"
        assert called == ["route-a"]

    async def test_allowed_route_ids_stream_respects_filter(self, db: Database) -> None:
        router, called = await self._setup_router(db)
        req = LLMRequest(
            model="unused",
            messages=[LLMMessage(role="user", content="Stream hi")],
        )
        chunks = [ch async for ch in router.stream(req, allowed_route_ids=["route-b"])]
        text = "".join(ch.delta for ch in chunks if ch.type == "text" and ch.delta)
        assert text == "reply-from-route-b"
        assert called == ["route-b"]

    async def test_allowed_route_ids_fails_closed_when_all_disabled_or_unknown(
        self, db: Database
    ) -> None:
        router, called = await self._setup_router(db)
        req = LLMRequest(
            model="unused",
            messages=[LLMMessage(role="user", content="Hello")],
        )

        # Only disabled / unknown routes allowed -> MUST fail closed, never touch route-a/route-b
        with pytest.raises(LLMProviderError) as exc_info:
            await router.complete(req, allowed_route_ids=["route-c-disabled", "nonexistent"])
        assert exc_info.value.code == "no_eligible_route"
        assert called == []

        # Stream also fails closed
        with pytest.raises(LLMProviderError) as stream_exc:
            async for _ in router.stream(req, allowed_route_ids=["route-c-disabled"]):
                pass
        assert stream_exc.value.code == "no_eligible_route"
        assert called == []


class TestVectorNamespaceAndSearchMode:
    async def test_isolated_base_namespace_and_move_across_namespaces(self, db: Database) -> None:
        now = datetime(2026, 12, 28, 4, 0, 0, tzinfo=UTC)
        kv = FakeKVStore()
        vectors = SQLiteNumpyVectorStore(db)
        embeddings = _CountingEmbeddingAdapter(dimensions=8)

        vip_id = await create_base(
            db,
            name="VIP Docs",
            description="Isolated VIP knowledge base",
            now=now,
            isolated_vector=True,
            embedding_model="text-embedding-3-large",
        )
        shared_id = await create_base(
            db,
            name="Shared FAQ",
            description="Default namespace base",
            now=now,
        )

        bases_by_id = {b["id"]: b for b in await list_bases(db)}
        assert bases_by_id[vip_id]["vectorNamespace"] == f"kb:{vip_id}"
        assert bases_by_id[vip_id]["embeddingModel"] == "text-embedding-3-large"
        assert bases_by_id[shared_id]["vectorNamespace"] == KB_VECTOR_NAMESPACE
        assert bases_by_id[shared_id]["embeddingModel"] is None

        ns_map = await get_base_namespaces(db, ["public", shared_id, vip_id])
        assert ns_map == {
            KB_VECTOR_NAMESPACE: sorted(["public", shared_id]),
            f"kb:{vip_id}": [vip_id],
        }

        # Upsert doc into isolated KB -> vectors stored in kb:<vip_id>, not kb
        await upsert_kb_doc(
            db,
            kv,
            vectors,
            embeddings,
            source_id="vip-guide",
            name="VIP Guide",
            lang="vi",
            category="general",
            content="# VIP\n\nƯu đãi VIP độc quyền VIPCANARY-99.",
            access_policy=vip_id,
            now=now,
        )
        assert await vectors.count(f"kb:{vip_id}") > 0
        assert await vectors.count(KB_VECTOR_NAMESPACE) == 0

        # Move doc from isolated KB to public (different namespace) -> old namespace cleaned
        await upsert_kb_doc(
            db,
            kv,
            vectors,
            embeddings,
            source_id="vip-guide",
            name="VIP Guide",
            lang="vi",
            category="general",
            content="# VIP\n\nƯu đãi VIP độc quyền VIPCANARY-99.",
            access_policy="public",
            now=now,
        )
        assert await vectors.count(f"kb:{vip_id}") == 0
        assert await vectors.count(KB_VECTOR_NAMESPACE) > 0

        # Move back to isolated KB and then delete -> isolated namespace cleaned
        await upsert_kb_doc(
            db,
            kv,
            vectors,
            embeddings,
            source_id="vip-guide",
            name="VIP Guide",
            lang="vi",
            category="general",
            content="# VIP\n\nƯu đãi VIP độc quyền VIPCANARY-99.",
            access_policy=vip_id,
            now=now,
        )
        assert await vectors.count(f"kb:{vip_id}") > 0
        assert await vectors.count(KB_VECTOR_NAMESPACE) == 0

        deleted = await delete_kb_doc(db, kv, vectors, source_id="vip-guide", now=now)
        assert deleted.deleted is True
        assert await vectors.count(f"kb:{vip_id}") == 0

    async def test_search_mode_fts_vector_hybrid(self, db: Database) -> None:
        now = datetime(2026, 12, 28, 4, 0, 0, tzinfo=UTC)
        kv = FakeKVStore()
        vectors = SQLiteNumpyVectorStore(db)
        embeddings = _CountingEmbeddingAdapter(dimensions=8)

        await upsert_kb_doc(
            db,
            kv,
            vectors,
            embeddings,
            source_id="doc-pricing",
            name="Pricing",
            lang="vi",
            category="pricing",
            content="# Bảng giá\n\nGói Pro có giá 299k mỗi tháng.",
            access_policy="public",
            now=now,
        )

        # FTS-only mode: must not invoke embeddings
        embeddings.embed_one_calls = 0
        fts_res = await hybrid_search(
            db,
            vectors,
            "giá gói Pro",
            principal=public_visitor(),
            embeddings=embeddings,
            search_mode="fts",
        )
        assert embeddings.embed_one_calls == 0
        assert fts_res.fts_count > 0
        assert fts_res.vec_count == 0
        assert any("299k" in c.content for c in fts_res.chunks)

        # Vector-only mode: skips FTS completely
        embeddings.embed_one_calls = 0
        vec_res = await hybrid_search(
            db,
            vectors,
            "giá gói Pro",
            principal=public_visitor(),
            embeddings=embeddings,
            search_mode="vector",
        )
        assert embeddings.embed_one_calls == 1
        assert vec_res.fts_count == 0
        assert vec_res.vec_count > 0
        assert any("299k" in c.content for c in vec_res.chunks)

        # Hybrid mode: both branches active
        embeddings.embed_one_calls = 0
        hyb_res = await hybrid_search(
            db,
            vectors,
            "giá gói Pro",
            principal=public_visitor(),
            embeddings=embeddings,
            search_mode="hybrid",
        )
        assert embeddings.embed_one_calls == 1
        assert hyb_res.fts_count > 0
        assert hyb_res.vec_count > 0

    async def test_cross_namespace_rrf_retrieval_without_leakage(self, db: Database) -> None:
        now = datetime(2026, 12, 28, 4, 0, 0, tzinfo=UTC)
        kv = FakeKVStore()
        vectors = SQLiteNumpyVectorStore(db)
        embeddings = _CountingEmbeddingAdapter(dimensions=8)

        vip_id = await create_base(
            db,
            name="VIP Secret",
            description="VIP isolated",
            now=now,
            isolated_vector=True,
        )

        await upsert_kb_doc(
            db,
            kv,
            vectors,
            embeddings,
            source_id="pub-policy",
            name="Public Policy",
            lang="vi",
            category="general",
            content="# Chính sách\n\nChính sách chung PUBLIC-TOKEN-11 cho mọi khách.",
            access_policy="public",
            now=now,
        )
        await upsert_kb_doc(
            db,
            kv,
            vectors,
            embeddings,
            source_id="vip-policy",
            name="VIP Policy",
            lang="vi",
            category="general",
            content="# Chính sách VIP\n\nChính sách đặc quyền VIP-TOKEN-88 cho thành viên VIP.",
            access_policy=vip_id,
            now=now,
        )

        # Public visitor sees ONLY public doc (no leakage from kb:<vip_id>)
        embeddings.embed_one_calls = 0
        guest_res = await hybrid_search(
            db,
            vectors,
            "Chính sách đặc quyền VIP",
            principal=public_visitor(),
            embeddings=embeddings,
            max_tokens=5000,
        )
        guest_text = " ".join(c.content for c in guest_res.chunks)
        assert "PUBLIC-TOKEN-11" in guest_text
        assert "VIP-TOKEN-88" not in guest_text
        assert embeddings.embed_one_calls == 1

        # VIP principal with access to both namespaces merges them with ONE embedding call
        embeddings.embed_one_calls = 0
        vip_principal = Principal(
            subject="zalo:vip-1",
            policy_ids=frozenset({"public", vip_id}),
            assurance="channel",
            role_id="vip",
        )
        vip_res = await hybrid_search(
            db,
            vectors,
            "Chính sách đặc quyền",
            principal=vip_principal,
            embeddings=embeddings,
            max_tokens=5000,
        )
        vip_text = " ".join(c.content for c in vip_res.chunks)
        assert "PUBLIC-TOKEN-11" in vip_text
        assert "VIP-TOKEN-88" in vip_text
        assert embeddings.embed_one_calls == 1

        # Isolated namespace with different vector dimension does not break public queries
        alt_id = await create_base(
            db,
            name="Alt Dim",
            description="Different dim namespace",
            now=now,
            isolated_vector=True,
        )
        await vectors.upsert(
            f"kb:{alt_id}",
            [
                VectorRecord(
                    id="alt-chunk-1",
                    values=[1.0, 0.0, 0.0, 0.0],
                    metadata={"policy_id": alt_id, "lang": "vi", "category": "general"},
                )
            ],
        )
        # Public query succeeds cleanly
        still_ok = await hybrid_search(
            db,
            vectors,
            "Chính sách chung",
            principal=public_visitor(),
            embeddings=embeddings,
        )
        assert any("PUBLIC-TOKEN-11" in c.content for c in still_ok.chunks)

        # Cross-namespace query touching mismatched dim namespace still returns valid results
        mixed: Any = await hybrid_search(
            db,
            vectors,
            "Chính sách chung",
            principal=Principal(subject="u", policy_ids=frozenset({"public", alt_id})),
            embeddings=embeddings,
        )
        assert any("PUBLIC-TOKEN-11" in c.content for c in mixed.chunks)
