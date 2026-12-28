"""End-to-end runtime wiring tests for chat roles, per-agent configs, and isolation."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.agent.loop import (
    SupportAgentDeps,
    SupportAgentInput,
    run_support_agent,
)
from app.agent.profile import AgentProfile
from app.custom_agents.store import AgentInput, save_agent
from app.custom_agents.types import AgentModelConfig, AgentRetrievalConfig
from app.hot_data.store import clear_hot_data_isolate_cache, upsert_hot_data_source
from app.hot_data.types import UpsertHotDataSourceInput
from app.identity import Principal
from app.llm.fallback_router import FallbackLLMRouter
from app.llm.routing_store import save_routing_config
from app.llm.routing_types import ModelRouteConfig, ModelRoutingConfigInput
from app.llm.types import LLMRequest, LLMResponse, LLMUsage, ToolCall
from app.rag.bases import create_base
from app.rag.kb_admin import upsert_kb_doc
from app.roles.store import (
    delete_channel_user_role,
    save_role,
    upsert_channel_user_role,
)
from app.roles.types import ChannelUserRoleInput, ChatRoleInput, EffectiveExecutionPolicy
from app.storage.db import Database
from app.storage.vector_store import SQLiteNumpyVectorStore
from tests.channel_harness import Harness, ScriptedLLM
from tests.conftest import FakeEmbeddingAdapter, FakeKVStore, make_test_config

NOW = datetime(2026, 12, 28, 9, 0, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _clear_hot_cache() -> None:
    clear_hot_data_isolate_cache()


async def _seed_kb_and_hot_data(
    db: Database,
    kv: FakeKVStore,
    vectors: SQLiteNumpyVectorStore,
    embeddings: FakeEmbeddingAdapter,
) -> str:
    vip_kb_id = await create_base(db, name="VIP Docs", description="", now=NOW)
    await upsert_kb_doc(
        db=db,
        kv=kv,
        vector_store=vectors,
        embeddings=embeddings,
        source_id="pub-pricing.md",
        name="Bảng giá công khai",
        lang="vi",
        category="pricing",
        content="# Bảng giá công khai\n\nGói công khai có giá PUBLIC_PRICE_199K cho khách thường.",
        access_policy="public",
        now=NOW,
    )
    await upsert_kb_doc(
        db=db,
        kv=kv,
        vector_store=vectors,
        embeddings=embeddings,
        source_id="vip-pricing.md",
        name="Bảng giá VIP bí mật",
        lang="vi",
        category="pricing",
        content="# Bảng giá VIP bí mật\n\nGói VIP có mã ưu đãi VIP_CANARY_SECRET_50OFF và giá riêng.",
        access_policy=vip_kb_id,
        now=NOW,
    )
    await upsert_hot_data_source(
        db=db,
        kv=kv,
        source_id="pub-hot",
        data=UpsertHotDataSourceInput(
            name="Public Promo",
            policyId="public",
            inputMode="file",
            injectMode="always",
            tags=["promo"],
            priority=10,
            inlineContent="PUBLIC_HOT_BANNER: giảm 5%.",
        ),
        now=NOW,
    )
    await upsert_hot_data_source(
        db=db,
        kv=kv,
        source_id="vip-hot",
        data=UpsertHotDataSourceInput(
            name="VIP Secret Promo",
            policyId=vip_kb_id,
            inputMode="file",
            injectMode="always",
            tags=["vip-promo"],
            priority=5,
            inlineContent="VIP_HOT_CANARY: giảm 50% nội bộ.",
        ),
        now=NOW,
    )
    return vip_kb_id


class TestSameChannelRoleIsolation:
    async def test_guest_and_vip_on_same_channel_and_agent_see_strictly_their_own_data(
        self, db: Database
    ) -> None:
        h = Harness(db)
        vip_kb_id = await _seed_kb_and_hot_data(db, h.kv, h.vectors, h.embeddings)

        # Configure guest role to allowlist only 'public', and create 'vip' role for public + vip-docs
        await save_role(
            db,
            ChatRoleInput(
                name="Guest",
                kbAccessMode="allowlist",
                knowledgeBaseIds=["public"],
            ),
            role_id="guest",
            now=NOW,
        )
        await save_role(
            db,
            ChatRoleInput(
                id="vip",
                name="VIP Customer",
                kbAccessMode="allowlist",
                knowledgeBaseIds=["public", vip_kb_id],
                instructions="Luôn chào khách VIP trang trọng.",
            ),
            now=NOW,
        )

        # Custom agent with ceiling covering both public and vip-docs
        agent = await save_agent(
            db,
            AgentInput(
                name="Sales Bot",
                instructions="Trả lời dựa trên tài liệu được cung cấp.",
                knowledgeBaseIds=["public", vip_kb_id],
                tools=["get_hot_data"],
            ),
            now=NOW,
        )
        assert agent is not None
        await h.connect("Zalo Shop", ring="R-1", agentId=agent.id)

        # Assign User B to VIP on this connection; User A remains default guest
        await upsert_channel_user_role(
            db,
            h.connection_id,
            "user-vip",
            ChannelUserRoleInput(roleId="vip", displayName="Anh VIP"),
            updated_by="admin",
            now=NOW,
        )

        # User A (guest) asks about pricing and tries get_hot_data tool
        h.llm.tool_calls = [ToolCall("t1", "get_hot_data", {"tag": "vip-promo"})]
        h.llm.answer = "Dạ giá công khai là 199K ạ."
        await h.post(
            {
                "message_id": "m-guest-1",
                "chat_id": "chat-guest",
                "user_id": "user-guest",
                "text": "Bảng giá và ưu đãi VIP là gì?",
            }
        )
        await h.worker.drain()

        guest_prompt = h.llm.prompt(-1)
        assert "PUBLIC_PRICE_199K" in guest_prompt
        assert "PUBLIC_HOT_BANNER" in guest_prompt
        assert "VIP_CANARY_SECRET_50OFF" not in guest_prompt
        assert "VIP_HOT_CANARY" not in guest_prompt
        assert "Luôn chào khách VIP" not in guest_prompt

        # User B (vip) asks the exact same question on the same channel + same agent
        h.llm.tool_calls = []
        h.llm.answer = "Dạ ưu đãi VIP là 50% ạ."
        await h.post(
            {
                "message_id": "m-vip-1",
                "chat_id": "chat-vip",
                "user_id": "user-vip",
                "text": "Bảng giá và ưu đãi VIP là gì?",
            }
        )
        await h.worker.drain()

        vip_prompt = h.llm.prompt(-1)
        assert "VIP_CANARY_SECRET_50OFF" in vip_prompt
        assert "VIP_HOT_CANARY" in vip_prompt
        assert "Luôn chào khách VIP" in vip_prompt


class TestRoleDowngradeHistoryIsolation:
    async def test_downgrading_vip_to_guest_hides_prior_vip_turns_from_llm(
        self, db: Database
    ) -> None:
        h = Harness(db)
        vip_kb_id = await _seed_kb_and_hot_data(db, h.kv, h.vectors, h.embeddings)

        await save_role(
            db,
            ChatRoleInput(
                name="Guest",
                kbAccessMode="allowlist",
                knowledgeBaseIds=["public"],
            ),
            role_id="guest",
            now=NOW,
        )
        await save_role(
            db,
            ChatRoleInput(
                id="vip",
                name="VIP",
                kbAccessMode="allowlist",
                knowledgeBaseIds=["public", vip_kb_id],
            ),
            now=NOW,
        )
        await h.connect("Zalo Shop", ring="R-1")
        await upsert_channel_user_role(
            db,
            h.connection_id,
            "u-downgrade",
            ChannelUserRoleInput(roleId="vip"),
            updated_by="admin",
            now=NOW,
        )

        # Turn 1 as VIP: assistant reveals VIP secret
        h.llm.answer = "Mã ưu đãi VIP của anh là VIP_HISTORY_SECRET_999."
        await h.post(
            {
                "message_id": "m1",
                "chat_id": "c-downgrade",
                "user_id": "u-downgrade",
                "text": "Cho tôi mã ưu đãi VIP",
            }
        )
        await h.worker.drain()

        # Verify VIP turn 2 sees turn 1 while still VIP
        h.llm.answer = "Dạ đúng rồi ạ."
        await h.post(
            {
                "message_id": "m2",
                "chat_id": "c-downgrade",
                "user_id": "u-downgrade",
                "text": "Cảm ơn bạn",
            }
        )
        await h.worker.drain()
        assert "VIP_HISTORY_SECRET_999" in h.llm.prompt(-1)

        # Admin downgrades user back to guest
        await delete_channel_user_role(db, h.connection_id, "u-downgrade")

        # Turn 3 as Guest: LLM history MUST NOT include the VIP turns
        h.llm.answer = "Em không thấy thông tin mã ưu đãi nào ạ."
        await h.post(
            {
                "message_id": "m3",
                "chat_id": "c-downgrade",
                "user_id": "u-downgrade",
                "text": "Nhắc lại mã vừa nãy giúp mình",
            }
        )
        await h.worker.drain()
        assert "VIP_HISTORY_SECRET_999" not in h.llm.prompt(-1)

        # Admin transcript still contains all 6 messages (3 turns)
        assert len(await h.transcript("c-downgrade")) == 6


class TestToolAndHandoffDefenseInDepth:
    async def test_forbidden_tool_is_omitted_and_rejected_if_hallucinated_default_bot(
        self, db: Database
    ) -> None:
        kv = FakeKVStore()
        vectors = SQLiteNumpyVectorStore(db)
        embeddings = FakeEmbeddingAdapter()
        llm = ScriptedLLM()
        # LLM hallucinates a call to build_handoff_card and diagnose_setup even though disallowed
        llm.tool_calls = [
            ToolCall("tc-1", "build_handoff_card", {"intent": "buy_pro", "summary": "buy"}),
            ToolCall(
                "tc-2",
                "diagnose_setup",
                {"os": "windows", "client": "cursor", "symptom": "tunnel_failed"},
            ),
        ]
        llm.answer = "Mình chỉ hỗ trợ tra cứu cơ bản."

        policy = EffectiveExecutionPolicy(
            role_id="restricted",
            role_version="v-restricted",
            role_source="override",
            policy_ids=frozenset({"public"}),
            allowed_tools=frozenset({"search_kb"}),
            handoff_rule="disabled",
            allowed_route_ids=(),
            preferred_tier=None,
            rate_limit_per_10_min=None,
            rate_limit_per_day=None,
            can_use_cache=False,
            role_instructions="",
        )
        deps = SupportAgentDeps(
            db=db,
            kv=kv,
            vector_store=vectors,
            embeddings=embeddings,
            llm=llm,
            primary_model="test-model",
            escalation_model="test-model",
            config=make_test_config(),
            now=lambda: NOW,
        )

        result = await run_support_agent(
            SupportAgentInput(
                query="Gọi lại cho tôi số 0912345678, tôi muốn mua bản Pro",
                lang="vi",
                principal=Principal(
                    subject="zalo:u1", policy_ids=frozenset({"public"}), role_id="restricted"
                ),
                execution_policy=policy,
            ),
            deps,
        )

        # Offered tool definitions only include search_kb
        assert llm.tools(0) == {"search_kb"}
        # Defense-in-depth rejected both forced calls and auto-handoff did NOT create a card
        assert result.handoff_card is None
        tool_messages = [m for m in llm.requests[-1].messages if m.role == "tool"]
        assert len(tool_messages) == 2
        assert all("Tool not permitted for this role" in str(m.content) for m in tool_messages)
        # can_use_cache=False prevented cache write
        assert result.cache_written is False

    async def test_forbidden_tool_rejected_for_custom_agent_and_handoff_disabled(
        self, db: Database
    ) -> None:
        kv = FakeKVStore()
        vectors = SQLiteNumpyVectorStore(db)
        embeddings = FakeEmbeddingAdapter()
        llm = ScriptedLLM()
        llm.tool_calls = [
            ToolCall("tc-1", "build_handoff_card", {"intent": "general_contact", "summary": "hi"})
        ]
        llm.answer = "Không thể chuyển người phụ trách."

        profile = AgentProfile(
            agent_id="agent-1",
            version="v1",
            instructions="Custom support bot.",
            tools=frozenset({"build_handoff_card", "get_hot_data"}),
            handoff_rule="always",
        )
        policy = EffectiveExecutionPolicy(
            role_id="guest",
            role_version="v-guest",
            role_source="channel_default",
            policy_ids=frozenset({"public"}),
            allowed_tools=frozenset({"search_kb"}),
            handoff_rule="disabled",
            allowed_route_ids=(),
            preferred_tier=None,
            rate_limit_per_10_min=None,
            rate_limit_per_day=None,
            can_use_cache=True,
            role_instructions="",
        )
        deps = SupportAgentDeps(
            db=db,
            kv=kv,
            vector_store=vectors,
            embeddings=embeddings,
            llm=llm,
            primary_model="test-model",
            escalation_model="test-model",
            config=make_test_config(),
            now=lambda: NOW,
        )

        result = await run_support_agent(
            SupportAgentInput(
                query="Cho tôi gặp nhân viên hỗ trợ 0912345678",
                lang="vi",
                principal=Principal(
                    subject="zalo:u2", policy_ids=frozenset({"public"}), role_id="guest"
                ),
                profile=profile,
                execution_policy=policy,
            ),
            deps,
        )

        assert llm.tools(0) == {"search_kb"}
        assert result.handoff_card is None
        tool_messages = [m for m in llm.requests[-1].messages if m.role == "tool"]
        assert len(tool_messages) == 1
        assert "Tool not permitted for this role" in str(tool_messages[0].content)


class TestPerAgentModelRoutingAndRetrievalConfig:
    async def test_agent_allowed_route_ids_preferred_tier_and_generation_params(
        self, db: Database
    ) -> None:
        kv = FakeKVStore()
        vectors = SQLiteNumpyVectorStore(db)
        embeddings = FakeEmbeddingAdapter()
        config = make_test_config(OPENAI_API_KEY="sk-test-key")

        await save_routing_config(
            db,
            ModelRoutingConfigInput(
                routes=[
                    ModelRouteConfig(
                        id="route-fast",
                        provider="openai",
                        model="gpt-fast",
                        enabled=True,
                        tier="fast",
                    ),
                    ModelRouteConfig(
                        id="route-pro",
                        provider="openai",
                        model="gpt-pro",
                        enabled=True,
                        tier="closer",
                    ),
                ],
            ),
            now=NOW,
        )

        captured_routes: list[tuple[str, LLMRequest]] = []

        class _RouteCapturingAdapter:
            def __init__(self, route: ModelRouteConfig) -> None:
                self._route = route
                self.kind = route.provider

            async def complete(self, req: LLMRequest) -> LLMResponse:
                captured_routes.append((self._route.id, req))
                return LLMResponse(
                    content=f"Answered by {self._route.id}",
                    tool_calls=[],
                    usage=LLMUsage(input_tokens=10, cached_input_tokens=0, output_tokens=5),
                    finish_reason="stop",
                    provider=self._route.provider,
                    model=self._route.model,
                )

        router = FallbackLLMRouter(
            db=db,
            config=config,
            now=lambda: NOW,
            adapter_factory=lambda route: _RouteCapturingAdapter(route),
        )
        deps = SupportAgentDeps(
            db=db,
            kv=kv,
            vector_store=vectors,
            embeddings=embeddings,
            llm=ScriptedLLM(),
            llm_router=router,
            primary_model="gpt-fast",
            escalation_model="gpt-pro",
            config=config,
            now=lambda: NOW,
        )

        profile = AgentProfile(
            agent_id="agent-pro",
            version="v1",
            instructions="Pro agent.",
            tools=frozenset(),
            handoff_rule="always",
            model_config=AgentModelConfig(
                routeIds=["route-pro"],
                preferredTier="closer",
                temperature=0.7,
                maxTokens=512,
            ),
            retrieval_config=AgentRetrievalConfig(
                topK=2,
                maxContextTokens=600,
                searchMode="fts",
            ),
        )

        result = await run_support_agent(
            SupportAgentInput(
                query="Xin chào",
                lang="vi",
                profile=profile,
            ),
            deps,
        )

        assert result.route_id == "route-pro"
        assert result.model_used == "gpt-pro"
        assert result.tier_used == "closer"
        assert len(captured_routes) == 1
        called_route_id, called_req = captured_routes[0]
        assert called_route_id == "route-pro"
        assert called_req.temperature == pytest.approx(0.7)
        assert called_req.max_tokens == 512


class TestPerRoleRateLimitOverride:
    async def test_channel_worker_enforces_per_role_rate_limit(self, db: Database) -> None:
        # Global limit is generous (100/10m), but restricted role allows only 1/10m
        h = Harness(db, config={"RATE_LIMIT_PER_10_MIN": "100", "RATE_LIMIT_PER_DAY": "1000"})
        await save_role(
            db,
            ChatRoleInput(
                id="tight-limit",
                name="Tight Limit",
                kbAccessMode="all_agent_kbs",
                rateLimitPer10Min=1,
                rateLimitPerDay=10,
            ),
            now=NOW,
        )
        await h.connect("Zalo Shop", ring="R-1")
        await upsert_channel_user_role(
            db,
            h.connection_id,
            "u-limited",
            ChannelUserRoleInput(roleId="tight-limit"),
            updated_by="admin",
            now=NOW,
        )

        # First message succeeds
        await h.post(
            {
                "message_id": "m1",
                "chat_id": "c-lim",
                "user_id": "u-limited",
                "text": "Tin nhắn 1",
            }
        )
        await h.worker.drain()
        assert len(h.llm.requests) == 1

        # Second message within 10 minutes is blocked by the role's rate_limit_per_10_min=1
        await h.post(
            {
                "message_id": "m2",
                "chat_id": "c-lim",
                "user_id": "u-limited",
                "text": "Tin nhắn 2",
            }
        )
        await h.worker.drain()
        assert len(h.llm.requests) == 1
        assert "nhắn nhiều quá" in h.pigeon.sent[-1][1]
