"""Phase 3 tests: Decision Router, tiered FallbackLLMRouter, transient retry & streaming.

Mirrors local-mcp-support-agent/test/decision-router.test.ts (zero Cloudflare deps).
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from app.agent.loop import estimate_cost_usd
from app.decision import (
    DECISION_ROUTER_META_KEY,
    OPENROUTER_DECISIONS_URL,
    PINNED_JEV_MODEL,
    PINNED_OPENROUTER_JEV_MODEL,
    TYPESAFE_DECISIONS_URL,
    DecisionConfig,
    DecisionInput,
    DecisionOutcome,
    DecisionRouter,
    HeuristicDecisionAdapter,
    JevDecisionAdapter,
    clear_decision_config_cache,
    get_decision_config,
    get_stage_guidance,
    normalize_decision_config,
    resolve_dynamic_temperature,
    resolve_effective_route_tier,
    save_decision_config,
)
from app.llm.fallback_router import FallbackLLMRouter, is_transient_router_error
from app.llm.routing_store import (
    clear_isolate_cooldowns,
    clear_isolate_routing_cache,
    save_routing_config,
)
from app.llm.routing_types import (
    ALLOWED_API_KEY_ENVS,
    ModelRouteConfig,
    ModelRoutingConfigInput,
)
from app.llm.secret_vault import clear_vault_cache, upsert_vault_api_key
from app.llm.types import (
    LLMMessage,
    LLMProviderError,
    LLMRequest,
    LLMResponse,
    LLMStreamChunk,
    LLMUsage,
    ProviderKind,
)
from app.storage.db import Database
from tests.conftest import make_test_config


def _make_jev_json(
    *,
    tier_choice: str = "standard_consult",
    tier_probs: dict[str, float] | None = None,
    stage_choice: str = "objection",
    cache_safe_choice: str = "no",
    needs_human_choice: str = "no",
    needs_human_yes_prob: float = 0.2,
) -> dict[str, Any]:
    probs = tier_probs or {
        "faq_simple": 0.1,
        "standard_consult": 0.5,
        "high_stakes_closer": 0.4,
    }
    return {
        "decisions": [
            {
                "id": "tier",
                "choice": tier_choice,
                "probabilities": probs,
                "confidence": probs.get(tier_choice, 0.5),
            },
            {
                "id": "sales_stage",
                "choice": stage_choice,
                "probabilities": {
                    "browsing": 0.05,
                    "discovery": 0.15,
                    "objection": 0.7 if stage_choice == "objection" else 0.05,
                    "ready_to_buy": 0.7 if stage_choice == "ready_to_buy" else 0.05,
                    "support_escalation": 0.05,
                },
            },
            {
                "id": "cache_safe",
                "choice": cache_safe_choice,
                "probabilities": {
                    "yes": 0.9 if cache_safe_choice == "yes" else 0.1,
                    "no": 0.1 if cache_safe_choice == "yes" else 0.9,
                },
            },
            {
                "id": "needs_human",
                "choice": needs_human_choice,
                "probabilities": {
                    "yes": needs_human_yes_prob,
                    "no": round(1.0 - needs_human_yes_prob, 4),
                },
            },
        ]
    }


class TestDecisionConfigAndBypassGuards:
    def test_builtin_api_key_envs_include_typesafe_and_openrouter(self) -> None:
        assert "TYPESAFE_API_KEY" in ALLOWED_API_KEY_ENVS
        assert "OPENROUTER_API_KEY" in ALLOWED_API_KEY_ENVS
        cfg = make_test_config(
            TYPESAFE_API_KEY="ts-env-key",
            OPENROUTER_API_KEY="or-env-key",
        )
        assert cfg.fallback_api_keys["TYPESAFE_API_KEY"] == "ts-env-key"
        assert cfg.fallback_api_keys["OPENROUTER_API_KEY"] == "or-env-key"

    @pytest.mark.asyncio
    async def test_bypasses_external_adapter_for_l0_images_short_budget_and_cost_saver(
        self,
        db: Database,
    ) -> None:
        clear_decision_config_cache(db)
        called = 0

        def _handler(_request: httpx.Request) -> httpx.Response:
            nonlocal called
            called += 1
            return httpx.Response(200, json=_make_jev_json())

        cfg = make_test_config(TYPESAFE_API_KEY="ts-test-key")
        jev_cfg = normalize_decision_config(
            {"provider": "typesafe-jev", "endpoint": "typesafe", "timeoutMs": 650}
        )

        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
            router = DecisionRouter(db=db, config=cfg, http_client=client)

            # 1. L0 cache hit
            l0_res = await router.decide(
                DecisionInput(
                    query="Giá gói Pro bao nhiêu?", lang="vi", l0_hit=True, mode="sales-pro"
                ),
                config_override=jev_cfg,
            )
            assert l0_res.outcome.bypassed is True
            assert l0_res.outcome.bypass_reason == "l0_cache_hit"

            # 2. Has images
            img_res = await router.decide(
                DecisionInput(
                    query="Lỗi này sửa sao em?", lang="vi", has_images=True, mode="sales-pro"
                ),
                config_override=jev_cfg,
            )
            assert img_res.outcome.bypassed is True
            assert img_res.outcome.bypass_reason == "has_images"

            # 3. Trivial short message ("ok")
            short_res = await router.decide(
                DecisionInput(query="ok", lang="vi", mode="sales-pro"),
                config_override=jev_cfg,
            )
            assert short_res.outcome.bypassed is True
            assert short_res.outcome.bypass_reason == "trivial_short_message"

            # 4. Budget exceeded
            budget_res = await router.decide(
                DecisionInput(
                    query="Công ty anh cần xuất VAT 30 user",
                    lang="vi",
                    budget_exceeded=True,
                    mode="sales-pro",
                ),
                config_override=jev_cfg,
            )
            assert budget_res.outcome.bypassed is True
            assert budget_res.outcome.bypass_reason == "budget_exceeded"

            # 5. cost-saver mode
            cost_saver_res = await router.decide(
                DecisionInput(
                    query="Bên công ty anh 30 người muốn xuất VAT gói Pro",
                    lang="vi",
                    mode="cost-saver",
                ),
                config_override=jev_cfg,
            )
            assert cost_saver_res.outcome.bypassed is True
            assert cost_saver_res.outcome.bypass_reason == "cost_saver_mode"

        assert called == 0

    @pytest.mark.asyncio
    async def test_workers_ai_clef_config_fails_open_cleanly_to_heuristic(
        self,
        db: Database,
    ) -> None:
        clear_decision_config_cache(db)

        # Incoming workers-ai-clef normalizes cleanly to heuristic
        normalized = normalize_decision_config(
            {"provider": "workers-ai-clef", "model": "@cf/cloudflare/clef-flash"}
        )
        assert normalized.provider == "heuristic"
        assert normalized.model == "heuristic-v1"

        # Stored legacy CF config in SQLite kb_meta also fails open cleanly to heuristic
        await db.execute(
            """
            INSERT INTO kb_meta (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
            """,
            (
                DECISION_ROUTER_META_KEY,
                json.dumps(
                    {
                        "provider": "workers-ai-clef",
                        "model": "@cf/cloudflare/clef-flash",
                        "closerThreshold": 0.35,
                    }
                ),
                "2026-12-22T00:00:00Z",
            ),
            commit=True,
        )
        loaded = await get_decision_config(db, bypass_cache=True)
        assert loaded.provider == "heuristic"
        assert loaded.model == "heuristic-v1"

        router = DecisionRouter(db=db, config=make_test_config())
        res = await router.decide(
            DecisionInput(
                query="Công ty anh 25 người cần xuất VAT và hợp đồng",
                lang="vi",
                mode="sales-pro",
            )
        )
        assert res.outcome.provider == "heuristic"
        assert res.outcome.sales_stage == "ready_to_buy"
        assert resolve_effective_route_tier(res.outcome, res.config) == "closer"

    @pytest.mark.asyncio
    async def test_persists_and_reloads_decision_config_in_sqlite_kb_meta(
        self,
        db: Database,
    ) -> None:
        clear_decision_config_cache(db)
        saved = await save_decision_config(
            db,
            {
                "provider": "typesafe-jev",
                "endpoint": "openrouter",
                "timeoutMs": 550,
                "closerThreshold": 0.4,
                "needsHumanThreshold": 0.7,
            },
        )
        assert saved.provider == "typesafe-jev"
        assert saved.endpoint == "openrouter"
        assert saved.model == PINNED_OPENROUTER_JEV_MODEL
        assert saved.api_key_env == "OPENROUTER_API_KEY"

        clear_decision_config_cache(db)
        reloaded = await get_decision_config(db)
        assert reloaded == saved


class TestJevAdapterTimeoutFailoverAndParallelism:
    @pytest.mark.asyncio
    async def test_aborts_hanging_jev_and_fails_open_to_heuristic_tier_1(
        self,
        db: Database,
    ) -> None:
        clear_decision_config_cache(db)
        await save_decision_config(
            db,
            {
                "provider": "typesafe-jev",
                "endpoint": "typesafe",
                "model": PINNED_JEV_MODEL,
                "timeoutMs": 180,
            },
        )

        called = 0

        async def _hanging_handler(_request: httpx.Request) -> httpx.Response:
            nonlocal called
            called += 1
            await asyncio.sleep(2.0)
            return httpx.Response(200, json=_make_jev_json())

        cfg = make_test_config(TYPESAFE_API_KEY="ts-test-key")
        async with httpx.AsyncClient(transport=httpx.MockTransport(_hanging_handler)) as client:
            router = DecisionRouter(db=db, config=cfg, http_client=client)
            started = time.monotonic()
            res = await router.decide(
                DecisionInput(
                    query="Local MCP chạy được trên hệ điều hành Windows nào?",
                    lang="vi",
                    mode="sales-pro",
                )
            )
            elapsed_ms = (time.monotonic() - started) * 1000

        assert called == 1
        assert elapsed_ms < 1000
        assert res.outcome.fallback_to_default is True
        assert res.outcome.provider == "heuristic"
        # Heuristic would classify Windows install question as faq_simple,
        # but fail-open upgrades faq_simple -> standard_consult (Tier 1)
        assert res.outcome.tier == "standard_consult"

    @pytest.mark.asyncio
    async def test_fails_open_on_429_and_500_responses(
        self,
        db: Database,
    ) -> None:
        clear_decision_config_cache(db)
        cfg = make_test_config(TYPESAFE_API_KEY="ts-test-key")
        jev_cfg = normalize_decision_config(
            {"provider": "typesafe-jev", "endpoint": "typesafe", "timeoutMs": 650}
        )

        for status_code in (429, 500):

            def _err_handler(_request: httpx.Request, code: int = status_code) -> httpx.Response:
                return httpx.Response(code, text="upstream failure")

            async with httpx.AsyncClient(transport=httpx.MockTransport(_err_handler)) as client:
                router = DecisionRouter(db=db, config=cfg, http_client=client)
                res = await router.decide(
                    DecisionInput(
                        query="Hướng dẫn cài đặt trên Linux",
                        lang="vi",
                        mode="sales-pro",
                    ),
                    config_override=jev_cfg,
                )
                assert res.outcome.fallback_to_default is True
                assert res.outcome.provider == "heuristic"
                assert res.outcome.tier == "standard_consult"

    @pytest.mark.asyncio
    async def test_parallel_execution_with_embedding_call_overlaps_latency(
        self,
        db: Database,
    ) -> None:
        clear_decision_config_cache(db)

        async def _slow_jev(_request: httpx.Request) -> httpx.Response:
            await asyncio.sleep(0.12)
            return httpx.Response(200, json=_make_jev_json())

        async def _fake_embed() -> list[float]:
            await asyncio.sleep(0.12)
            return [0.1, 0.2]

        cfg = make_test_config(TYPESAFE_API_KEY="ts-test-key")
        jev_cfg = normalize_decision_config(
            {"provider": "typesafe-jev", "endpoint": "typesafe", "timeoutMs": 650}
        )

        async with httpx.AsyncClient(transport=httpx.MockTransport(_slow_jev)) as client:
            router = DecisionRouter(db=db, config=cfg, http_client=client)
            started = time.monotonic()
            decision_res, vec = await asyncio.gather(
                router.decide(
                    DecisionInput(
                        query="So sánh bản Pro với bản Free", lang="vi", mode="sales-pro"
                    ),
                    config_override=jev_cfg,
                ),
                _fake_embed(),
            )
            elapsed = time.monotonic() - started

        # Sequential would be >= 0.24s; parallel gather should be well under 0.22s
        assert elapsed < 0.22
        assert vec == [0.1, 0.2]
        assert decision_res.outcome.provider == "typesafe-jev"

    @pytest.mark.asyncio
    async def test_pins_jev_model_supports_openrouter_and_reads_vault_key(
        self,
        db: Database,
    ) -> None:
        clear_decision_config_cache(db)
        clear_vault_cache()

        captured: list[tuple[str, str, dict[str, Any]]] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            captured.append(
                (
                    str(request.url),
                    request.headers.get("Authorization", ""),
                    json.loads(request.content.decode("utf-8")),
                )
            )
            return httpx.Response(200, json=_make_jev_json())

        cfg = make_test_config(SECRETS_ENCRYPTION_KEY="test-master-secret-key")
        await upsert_vault_api_key(db, cfg, "OPENROUTER_API_KEY", "or-vault-secret-123")

        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
            # 1. Direct JevDecisionAdapter pins jev-latest -> jev-1.16.0
            adapter = JevDecisionAdapter(
                api_key="ts-direct-key",
                endpoint="typesafe",
                model="jev-latest",
                http_client=client,
            )
            direct_outcome = await adapter.decide(
                DecisionInput(query="Giá gói Pro hơi cao so với bên khác", lang="vi")
            )
            assert direct_outcome.model == PINNED_JEV_MODEL
            assert captured[0][0] == TYPESAFE_DECISIONS_URL
            assert captured[0][2]["model"] == PINNED_JEV_MODEL

            # 2. DecisionRouter with OpenRouter endpoint reads key from Secret Vault
            or_cfg = normalize_decision_config(
                {"provider": "typesafe-jev", "endpoint": "openrouter"}
            )
            router = DecisionRouter(db=db, config=cfg, http_client=client)
            or_res = await router.decide(
                DecisionInput(
                    query="Giá gói Pro hơi cao so với bên khác", lang="vi", mode="sales-pro"
                ),
                config_override=or_cfg,
            )
            assert or_res.outcome.provider == "typesafe-jev"
            assert or_res.outcome.model == PINNED_OPENROUTER_JEV_MODEL
            assert captured[1][0] == OPENROUTER_DECISIONS_URL
            assert captured[1][1] == "Bearer or-vault-secret-123"
            assert captured[1][2]["model"] == PINNED_OPENROUTER_JEV_MODEL


class TestEscalationThresholdAndHelpers:
    def test_closer_threshold_035_and_needs_human_threshold_065(self) -> None:
        # p(high_stakes_closer) = 0.40 >= 0.35 escalates even if top choice is standard_consult
        outcome_prob_escalate = DecisionOutcome(
            provider="typesafe-jev",
            model=PINNED_JEV_MODEL,
            tier="standard_consult",
            tier_probs={"faq_simple": 0.1, "standard_consult": 0.5, "high_stakes_closer": 0.4},
            tier_confidence=0.5,
            sales_stage="objection",
            sales_stage_probs={
                "browsing": 0.05,
                "discovery": 0.15,
                "objection": 0.7,
                "ready_to_buy": 0.05,
                "support_escalation": 0.05,
            },
            cache_safe=False,
            cache_safe_prob=0.1,
            needs_human=False,
            needs_human_prob=0.2,
            latency_ms=42,
        )
        assert resolve_effective_route_tier(outcome_prob_escalate) == "closer"
        # Raising threshold to 0.45 keeps it on fast
        assert (
            resolve_effective_route_tier(
                outcome_prob_escalate, DecisionConfig(closer_threshold=0.45)
            )
            == "fast"
        )

        # needs_human_prob = 0.70 >= 0.65 also escalates to closer
        outcome_human_escalate = outcome_prob_escalate.model_copy(
            update={
                "tier_probs": {
                    "faq_simple": 0.7,
                    "standard_consult": 0.2,
                    "high_stakes_closer": 0.1,
                },
                "needs_human_prob": 0.7,
            }
        )
        assert resolve_effective_route_tier(outcome_human_escalate) == "closer"

    def test_dynamic_temperature_and_stage_guidance(self) -> None:
        assert resolve_dynamic_temperature("discovery", "sales-pro") == 0.45
        assert resolve_dynamic_temperature("objection", "sales-pro") == 0.45
        assert resolve_dynamic_temperature("ready_to_buy", "sales-pro") == 0.2
        assert (
            resolve_dynamic_temperature("discovery", "sales-pro", is_tool_or_exact_step=True) == 0.2
        )
        assert resolve_dynamic_temperature("discovery", "cost-saver") == 0.2
        assert "build_handoff_card" in get_stage_guidance("ready_to_buy", "vi")
        assert "build_handoff_card" in get_stage_guidance("ready_to_buy", "en")

    @pytest.mark.asyncio
    async def test_heuristic_classifier_stages(self) -> None:
        adapter = HeuristicDecisionAdapter()
        esc = await adapter.decide(
            DecisionInput(query="Tôi muốn khiếu nại và hoàn tiền", lang="vi")
        )
        assert esc.sales_stage == "support_escalation"
        assert esc.needs_human is True

        obj = await adapter.decide(DecisionInput(query="Gói Pro đắt quá so với đối thủ", lang="vi"))
        assert obj.sales_stage == "objection"
        assert obj.tier == "high_stakes_closer"

        faq = await adapter.decide(DecisionInput(query="Link tải cho Windows ở đâu?", lang="vi"))
        assert faq.tier == "faq_simple"
        assert faq.cache_safe is True

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("query", "stage", "tier", "needs_human", "cache_safe"),
        [
            ("giá bao nhiêu vậy shop", "discovery", "standard_consult", False, True),
            ("gia bn vay shop", "discovery", "standard_consult", False, True),
            ("shop có xuất hóa đơn không", "discovery", "standard_consult", False, False),
            ("em chưa muốn mua gói nào đâu", "browsing", "standard_consult", False, False),
            ("ok chốt luôn em", "ready_to_buy", "high_stakes_closer", True, False),
            ("lấy cho anh 1 cái", "ready_to_buy", "high_stakes_closer", True, False),
            ("cài đặt lỗi hoài, bực quá", "support_escalation", "high_stakes_closer", True, False),
            ("cho gặp nhân viên", "support_escalation", "high_stakes_closer", True, False),
            (
                "mình là nhân viên văn phòng, dùng được không",
                "browsing",
                "standard_consult",
                False,
                False,
            ),
            ("team 10 người thì giá sao", "discovery", "standard_consult", False, False),
            ("giá bao nhiêu, so với Cursor hơn gì", "discovery", "standard_consult", False, False),
            ("Cài đặt trên Linux thế nào?", "browsing", "faq_simple", False, True),
        ],
    )
    async def test_heuristic_outcome_follows_understanding(
        self, query: str, stage: str, tier: str, needs_human: bool, cache_safe: bool
    ) -> None:
        out = await HeuristicDecisionAdapter().decide(DecisionInput(query=query, lang="vi"))
        assert (out.sales_stage, out.tier) == (stage, tier)
        assert (out.needs_human, out.cache_safe) == (needs_human, cache_safe)


class TestTieredFallbackRouterRetryStreamAndCost:
    @pytest.mark.asyncio
    async def test_tier_aware_ordering_routes_closer_first_and_computes_per_route_cost(
        self,
        db: Database,
    ) -> None:
        clear_isolate_routing_cache()
        clear_isolate_cooldowns()
        cfg = make_test_config(GEMINI_API_KEY="gem-key", OPENAI_API_KEY="oai-key")

        await save_routing_config(
            db,
            ModelRoutingConfigInput(
                cooldownSeconds=60,
                maxRetriesPerRoute=0,
                routes=[
                    ModelRouteConfig(
                        id="fast-flash",
                        provider="gemini",
                        model="gemini-2.5-flash",
                        apiKeyEnv="GEMINI_API_KEY",
                        supportsVision=True,
                        supportsTools=True,
                        tier="fast",
                        cacheEligible=True,
                        costInputPer1M=0.1,
                        costOutputPer1M=0.4,
                        enabled=True,
                    ),
                    ModelRouteConfig(
                        id="closer-pro",
                        provider="openai",
                        model="gpt-4.1",
                        apiKeyEnv="OPENAI_API_KEY",
                        supportsVision=True,
                        supportsTools=True,
                        tier="closer",
                        cacheEligible=False,
                        costInputPer1M=2.0,
                        costOutputPer1M=8.0,
                        enabled=True,
                    ),
                ],
            ),
        )

        called_routes: list[str] = []

        class _MockAdapter:
            def __init__(self, route: ModelRouteConfig) -> None:
                self._route = route

            @property
            def kind(self) -> ProviderKind:
                return self._route.provider

            async def complete(self, req: LLMRequest) -> LLMResponse:
                called_routes.append(self._route.id)
                return LLMResponse(
                    content=f"Handled by {self._route.id}",
                    usage=LLMUsage(
                        input_tokens=1_000_000,
                        cached_input_tokens=0,
                        output_tokens=500_000,
                    ),
                    finish_reason="stop",
                    provider=self._route.provider,
                    model=self._route.model,
                )

            async def stream(self, req: LLMRequest) -> AsyncIterator[LLMStreamChunk]:
                yield LLMStreamChunk(type="done", finish_reason="stop")

        router = FallbackLLMRouter(
            db=db,
            config=cfg,
            adapter_factory=lambda route: _MockAdapter(route),
            transient_retry_backoff_ms=0,
        )

        # preferred_tier="closer" picks closer-pro before fast-flash
        res_closer = await router.complete(
            LLMRequest(model="auto", messages=[LLMMessage(role="user", content="Báo giá")]),
            preferred_tier="closer",
        )
        assert called_routes == ["closer-pro"]
        assert res_closer.routing_meta is not None
        assert res_closer.routing_meta.route_id == "closer-pro"
        assert res_closer.routing_meta.tier == "closer"
        assert res_closer.routing_meta.cache_eligible is False
        assert res_closer.routing_meta.fallback_used is False
        assert res_closer.routing_meta.cost_input_per_1m == 2.0
        assert res_closer.routing_meta.cost_output_per_1m == 8.0

        # Per-route cost: 1M input @ $2.0 + 0.5M output @ $8.0 = $6.0
        assert estimate_cost_usd(
            res_closer.usage,
            res_closer.routing_meta.cost_input_per_1m,
            res_closer.routing_meta.cost_output_per_1m,
        ) == pytest.approx(6.0, abs=1e-6)
        # Cached input tokens discounted to 10%
        assert estimate_cost_usd(
            LLMUsage(
                input_tokens=1_000_000,
                cached_input_tokens=500_000,
                output_tokens=1_000_000,
            ),
            0.1,
            0.4,
        ) == pytest.approx(0.05 + 0.005 + 0.4, abs=1e-6)

        # preferred_tier="fast" picks fast-flash first
        called_routes.clear()
        res_fast = await router.complete(
            LLMRequest(model="auto", messages=[LLMMessage(role="user", content="Link tải")]),
            preferred_tier="fast",
        )
        assert called_routes == ["fast-flash"]
        assert res_fast.routing_meta is not None
        assert res_fast.routing_meta.tier == "fast"
        assert res_fast.routing_meta.cache_eligible is True

    @pytest.mark.asyncio
    async def test_bounded_transient_retry_recovers_from_429_and_skips_400(
        self,
        db: Database,
    ) -> None:
        clear_isolate_routing_cache()
        clear_isolate_cooldowns()
        cfg = make_test_config(GEMINI_API_KEY="gem-key")

        await save_routing_config(
            db,
            ModelRoutingConfigInput(
                cooldownSeconds=60,
                maxRetriesPerRoute=0,
                routes=[
                    ModelRouteConfig(
                        id="only-route",
                        provider="gemini",
                        model="gemini-2.5-flash",
                        apiKeyEnv="GEMINI_API_KEY",
                        enabled=True,
                    )
                ],
            ),
        )

        assert is_transient_router_error(
            LLMProviderError("HTTP 429 rate limit", provider="gemini", model="m", status=429)
        )
        assert not is_transient_router_error(
            LLMProviderError("HTTP 400 bad request", provider="gemini", model="m", status=400)
        )

        # 1. Transient 429 on round 1 -> recovers on bounded round 2
        call_count = 0

        class _FlakyAdapter:
            kind: ProviderKind = "gemini"

            async def complete(self, req: LLMRequest) -> LLMResponse:
                nonlocal call_count
                call_count += 1
                if call_count == 1:
                    raise LLMProviderError(
                        "HTTP 429 Too Many Requests",
                        provider="gemini",
                        model=req.model,
                        status=429,
                    )
                return LLMResponse(
                    content="Recovered after transient 429",
                    provider="gemini",
                    model=req.model,
                )

            async def stream(self, req: LLMRequest) -> AsyncIterator[LLMStreamChunk]:
                yield LLMStreamChunk(type="done", finish_reason="stop")

        router = FallbackLLMRouter(
            db=db,
            config=cfg,
            adapter_factory=lambda _r: _FlakyAdapter(),
            transient_retry_backoff_ms=0,
        )
        res = await router.complete(
            LLMRequest(model="auto", messages=[LLMMessage(role="user", content="Hi")])
        )
        assert call_count == 2
        assert res.content == "Recovered after transient 429"

        # 2. Non-transient 400 -> fails immediately without round 2
        bad_calls = 0

        class _BadRequestAdapter:
            kind: ProviderKind = "gemini"

            async def complete(self, req: LLMRequest) -> LLMResponse:
                nonlocal bad_calls
                bad_calls += 1
                raise LLMProviderError(
                    "HTTP 400 Invalid argument",
                    provider="gemini",
                    model=req.model,
                    status=400,
                )

            async def stream(self, req: LLMRequest) -> AsyncIterator[LLMStreamChunk]:
                yield LLMStreamChunk(type="done", finish_reason="stop")

        router_bad = FallbackLLMRouter(
            db=db,
            config=cfg,
            adapter_factory=lambda _r: _BadRequestAdapter(),
            transient_retry_backoff_ms=0,
        )
        with pytest.raises(LLMProviderError) as exc_info:
            await router_bad.complete(
                LLMRequest(model="auto", messages=[LLMMessage(role="user", content="Hi")])
            )
        assert exc_info.value.code == "all_routes_failed"
        assert bad_calls == 1

    @pytest.mark.asyncio
    async def test_stream_falls_back_before_first_token_and_falls_back_to_complete(
        self,
        db: Database,
    ) -> None:
        clear_isolate_routing_cache()
        clear_isolate_cooldowns()
        cfg = make_test_config(GEMINI_API_KEY="gem-key", OPENAI_API_KEY="oai-key")

        await save_routing_config(
            db,
            ModelRoutingConfigInput(
                cooldownSeconds=60,
                maxRetriesPerRoute=0,
                routes=[
                    ModelRouteConfig(
                        id="stream-primary",
                        provider="gemini",
                        model="gemini-2.5-flash",
                        apiKeyEnv="GEMINI_API_KEY",
                        tier="fast",
                        enabled=True,
                    ),
                    ModelRouteConfig(
                        id="stream-backup",
                        provider="openai",
                        model="gpt-4o-mini",
                        apiKeyEnv="OPENAI_API_KEY",
                        tier="fast",
                        enabled=True,
                    ),
                ],
            ),
        )

        # Case A: Primary fails before first token -> backup streams successfully
        class _FailBeforeTokenAdapter:
            kind: ProviderKind = "gemini"

            async def complete(self, req: LLMRequest) -> LLMResponse:
                raise AssertionError("complete should not be called")

            async def stream(self, req: LLMRequest) -> AsyncIterator[LLMStreamChunk]:
                raise LLMProviderError(
                    "HTTP 503 Service Unavailable",
                    provider="gemini",
                    model=req.model,
                    status=503,
                )
                yield  # pragma: no cover

        class _WorkingStreamAdapter:
            kind: ProviderKind = "openai"

            async def complete(self, req: LLMRequest) -> LLMResponse:
                raise AssertionError("complete should not be called")

            async def stream(self, req: LLMRequest) -> AsyncIterator[LLMStreamChunk]:
                yield LLMStreamChunk(type="text", delta="Hello ")
                yield LLMStreamChunk(type="text", delta="world!")
                yield LLMStreamChunk(
                    type="usage",
                    usage=LLMUsage(input_tokens=10, cached_input_tokens=0, output_tokens=5),
                )
                yield LLMStreamChunk(type="done", finish_reason="stop")

        router = FallbackLLMRouter(
            db=db,
            config=cfg,
            adapter_factory=lambda r: (
                _FailBeforeTokenAdapter() if r.id == "stream-primary" else _WorkingStreamAdapter()
            ),
        )

        chunks: list[LLMStreamChunk] = []
        async for chunk in router.stream(
            LLMRequest(model="auto", messages=[LLMMessage(role="user", content="Say hi")])
        ):
            chunks.append(chunk)

        text = "".join(c.delta or "" for c in chunks if c.type == "text")
        done_chunks = [c for c in chunks if c.type == "done"]
        assert text == "Hello world!"
        assert len(done_chunks) == 1
        assert done_chunks[0].routing_meta is not None
        assert done_chunks[0].routing_meta.route_id == "stream-backup"
        assert done_chunks[0].routing_meta.fallback_used is True

        # Case B: Adapter without stream() method -> falls back to complete()
        clear_isolate_cooldowns()
        await db.execute("DELETE FROM llm_route_health", commit=True)

        class _CompleteOnlyAdapter:
            kind: ProviderKind = "gemini"

            async def complete(self, req: LLMRequest) -> LLMResponse:
                return LLMResponse(
                    content="Synthetic stream content",
                    usage=LLMUsage(input_tokens=15, cached_input_tokens=5, output_tokens=8),
                    finish_reason="stop",
                    provider="gemini",
                    model=req.model,
                )

        router_complete_only = FallbackLLMRouter(
            db=db,
            config=cfg,
            adapter_factory=lambda _r: _CompleteOnlyAdapter(),  # type: ignore[arg-type,return-value]
        )
        synth_chunks: list[LLMStreamChunk] = []
        async for chunk in router_complete_only.stream(
            LLMRequest(model="auto", messages=[LLMMessage(role="user", content="Hi")])
        ):
            synth_chunks.append(chunk)

        assert "".join(c.delta or "" for c in synth_chunks if c.type == "text") == (
            "Synthetic stream content"
        )
        assert any(
            c.type == "usage" and c.usage and c.usage.output_tokens == 8 for c in synth_chunks
        )
        assert synth_chunks[-1].type == "done"
        assert synth_chunks[-1].routing_meta is not None
        assert synth_chunks[-1].routing_meta.route_id == "stream-primary"


class TestAdminDecisionRouterHttpRoutes:
    @pytest.mark.asyncio
    async def test_decision_router_routes_auth_crud_and_live_test(
        self,
        db: Database,
    ) -> None:
        import httpx

        from app.main import create_app
        from app.storage.vector_store import SQLiteNumpyVectorStore
        from tests.conftest import FakeEmbeddingAdapter, FakeKVStore, make_test_config

        clear_decision_config_cache(db)
        cfg = make_test_config(ADMIN_API_KEY="phase5-admin-secret")
        app = create_app(
            config=cfg,
            db=db,
            kv=FakeKVStore(),
            vector_store=SQLiteNumpyVectorStore(db),
            embeddings=FakeEmbeddingAdapter(),
            enable_scheduler=False,
        )
        headers = {"Authorization": "Bearer phase5-admin-secret"}
        transport = httpx.ASGITransport(app=app)

        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 401 without Bearer token
            assert (await client.get("/api/admin/decision-router")).status_code == 401
            assert (await client.put("/api/admin/decision-router", json={})).status_code == 401
            assert (
                await client.post("/api/admin/decision-router/test", json={"query": "hi"})
            ).status_code == 401

            # GET default config
            get_res = await client.get("/api/admin/decision-router", headers=headers)
            assert get_res.status_code == 200
            assert get_res.json()["config"]["provider"] == "heuristic"

            # PUT updated config
            put_res = await client.put(
                "/api/admin/decision-router",
                headers=headers,
                json={
                    "provider": "heuristic",
                    "closerThreshold": 0.4,
                    "timeoutMs": 800,
                },
            )
            assert put_res.status_code == 200
            assert put_res.json()["ok"] is True
            assert put_res.json()["config"]["closerThreshold"] == 0.4
            assert put_res.json()["config"]["timeoutMs"] == 800

            # POST /test with empty query -> 400
            bad_test = await client.post(
                "/api/admin/decision-router/test",
                headers=headers,
                json={"query": "   "},
            )
            assert bad_test.status_code == 400

            # POST /test with real sales query -> 200
            test_res = await client.post(
                "/api/admin/decision-router/test",
                headers=headers,
                json={
                    "query": "Bên anh 25 người cần xuất hóa đơn VAT, giá hơi cao em ơi",
                    "lang": "vi",
                    "mode": "sales-pro",
                },
            )
            assert test_res.status_code == 200
            test_body = test_res.json()
            assert test_body["ok"] is True
            assert test_body["effectiveTier"] in ("fast", "closer", "any")
            assert "tier" in test_body["outcome"]
