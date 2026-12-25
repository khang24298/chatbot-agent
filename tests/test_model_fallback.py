"""Model fallback, Admin Console 3-tab UI, KB docs CRUD & conversations/alerts tests.

1-to-1 parity with test/model-fallback.test.ts.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from app.agent.loop import SupportAgentDeps, create_support_agent_deps
from app.llm.fallback_router import FallbackLLMRouter
from app.llm.routing_store import (
    clear_isolate_routing_cache,
    load_effective_routing_config,
    save_routing_config,
)
from app.llm.routing_types import (
    ModelRouteConfig,
    ModelRoutingConfigInput,
    is_safe_upstream_base_url,
)
from app.llm.types import ImageAttachment, LLMMessage, LLMRequest, LLMResponse, LLMUsage
from app.main import create_app
from app.storage.db import Database
from app.storage.vector_store import SQLiteNumpyVectorStore
from tests.conftest import FakeEmbeddingAdapter, FakeKVStore, make_test_config


class TestSSRFAndModalityCooldown:
    @pytest.mark.parametrize(
        "bad_url",
        [
            "http://api.openai.com/v1",
            "https://localhost:8080/v1",
            "https://127.0.0.1/v1",
            "https://169.254.169.254/latest",
            "https://10.0.0.1/v1",
            "https://192.168.0.1/v1",
        ],
    )
    def test_ssrf_guard_rejects_unsafe_provider_base_urls(self, bad_url: str) -> None:
        assert is_safe_upstream_base_url(bad_url) is False

    @pytest.mark.asyncio
    async def test_nim_vision_503_falls_back_to_gemini_while_text_stays_on_nim(
        self,
        db: Database,
    ) -> None:
        clear_isolate_routing_cache()
        cfg = make_test_config(
            LLM_API_KEY="nvapi-test-key",
            GEMINI_API_KEY="gemini-test-key",
        )
        await save_routing_config(
            db,
            ModelRoutingConfigInput(
                routes=[
                    ModelRouteConfig(
                        id="nim-primary",
                        label="NVIDIA NIM Primary",
                        provider="openai-compatible",
                        baseUrl="https://integrate.api.nvidia.com/v1",
                        model="qwen/qwen3.5-397b",
                        apiKeyEnv="LLM_API_KEY",
                        supportsVision=True,
                        supportsTools=True,
                        enabled=True,
                        priority=1,
                    ),
                    ModelRouteConfig(
                        id="gemini-backup",
                        label="Gemini Flash Backup",
                        provider="gemini",
                        model="gemini-2.5-flash",
                        apiKeyEnv="GEMINI_API_KEY",
                        supportsVision=True,
                        supportsTools=True,
                        enabled=True,
                        priority=2,
                    ),
                ],
                cooldownSeconds=180,
                retryableStatusCodes=[429, 500, 502, 503, 504],
                maxRetriesPerRequest=3,
            ),
        )

        called_hosts: list[str] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            host = request.url.host
            called_hosts.append(host)
            if "nvidia.com" in host:
                body = json.loads(request.content.decode("utf-8"))
                # Vision request has list content with image_url -> return 503
                has_img = any(isinstance(m.get("content"), list) for m in body.get("messages", []))
                if has_img:
                    return httpx.Response(503, json={"error": "Vision overloaded"})
                return httpx.Response(
                    200,
                    json={
                        "choices": [
                            {
                                "message": {"role": "assistant", "content": "NIM text OK"},
                                "finish_reason": "stop",
                            }
                        ],
                        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                    },
                )
            # Gemini backup succeeds for vision
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {"parts": [{"text": "Gemini vision OK"}]},
                            "finishReason": "STOP",
                        }
                    ],
                    "usageMetadata": {"promptTokenCount": 12, "candidatesTokenCount": 6},
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
            router = FallbackLLMRouter(db=db, config=cfg, http_client=client)

            # 1. Vision request: NIM 503 -> falls back to Gemini
            img = ImageAttachment(
                mime_type="image/png",
                data="iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==",
            )
            v_res = await router.complete(
                LLMRequest(
                    model="auto",
                    messages=[LLMMessage(role="user", content="Read this", images=[img])],
                )
            )
            assert v_res.content == "Gemini vision OK"
            assert v_res.routing_meta is not None
            assert v_res.routing_meta.route_id == "gemini-backup"
            assert v_res.routing_meta.fallback_used is True

            # 2. Text request right after: NIM text modality is NOT cooled down -> succeeds on NIM!
            t_res = await router.complete(
                LLMRequest(
                    model="auto",
                    messages=[LLMMessage(role="user", content="Hello text")],
                )
            )
            assert t_res.content == "NIM text OK"
            assert t_res.routing_meta is not None
            assert t_res.routing_meta.route_id == "nim-primary"
            assert t_res.routing_meta.fallback_used is False


class TestAdminConsoleModelsKBAndConversations:
    @pytest.mark.asyncio
    async def test_admin_ui_models_crud_probe_kb_docs_and_conversations_feedback_flow(
        self,
        db: Database,
        fake_kv: FakeKVStore,
    ) -> None:
        clear_isolate_routing_cache()
        sent_emails: list[dict[str, Any]] = []

        def _mock_http(request: httpx.Request) -> httpx.Response:
            url = str(request.url)
            if "api.resend.com/emails" in url:
                sent_emails.append(json.loads(request.content.decode("utf-8")))
                return httpx.Response(200, json={"id": "re_test_123"})
            if "generativelanguage.googleapis.com" in url:
                return httpx.Response(
                    200,
                    json={
                        "candidates": [
                            {
                                "content": {"parts": [{"text": "OK vision probe"}]},
                                "finishReason": "STOP",
                            }
                        ],
                    },
                )
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {"role": "assistant", "content": "OK"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                },
            )

        cfg = make_test_config(
            ADMIN_API_KEY="admin-key-123",
            SESSION_HMAC_SECRET="session-hmac-123",
            GEMINI_API_KEY="gemini-live-key",
            RESEND_API_KEY="re_live_key",
            ADMIN_NOTIFY_EMAIL="contacts@vietclans.org",
        )
        vec = SQLiteNumpyVectorStore(db)
        emb = FakeEmbeddingAdapter()

        class _StaticLLM:
            provider = "openai-compatible"

            async def complete(self, req: LLMRequest) -> LLMResponse:
                return LLMResponse(
                    content="Đây là câu trả lời hỗ trợ Local MCP.",
                    usage=LLMUsage(input_tokens=50, output_tokens=20),
                    finish_reason="stop",
                    provider="openai-compatible",
                    model="test-model",
                )

        def _deps_factory(c, d, k, v, wu) -> SupportAgentDeps:
            deps = create_support_agent_deps(
                db=d,
                kv=k,
                vector_store=v,
                config=c,
                embeddings=emb,
                wait_until=wu,
                http_client=http_client,
            )
            deps.llm = _StaticLLM()  # type: ignore[assignment]
            deps.llm_router = None
            return deps

        admin_hdr = {"Authorization": "Bearer admin-key-123"}

        async with httpx.AsyncClient(transport=httpx.MockTransport(_mock_http)) as http_client:
            app = create_app(
                config=cfg,
                db=db,
                kv=fake_kv,
                vector_store=vec,
                embeddings=emb,
                http_client=http_client,
                agent_deps_factory=_deps_factory,
                now=lambda: datetime(2026, 12, 21, 12, 0, 0, tzinfo=UTC),
                enable_scheduler=False,
            )
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client:
                # 1. GET /admin returns 3-tab HTML with Self-Hosted Docker/SQLite labels
                r_ui = await client.get("/admin")
                assert r_ui.status_code == 200
                assert "text/html" in r_ui.headers["content-type"]
                assert "Self-Hosted" in r_ui.text or "SQLite" in r_ui.text

                # 2. /api/admin/models CRUD + SSRF rejection + live vision probe by routeId
                r_bad_ssrf = await client.put(
                    "/api/admin/models",
                    headers=admin_hdr,
                    json={
                        "routes": [
                            {
                                "id": "bad",
                                "label": "Bad",
                                "provider": "openai-compatible",
                                "baseUrl": "http://127.0.0.1:8080/v1",
                                "model": "x",
                            }
                        ]
                    },
                )
                assert r_bad_ssrf.status_code == 400

                r_put_models = await client.put(
                    "/api/admin/models",
                    headers=admin_hdr,
                    json={
                        "routes": [
                            {
                                "id": "gemini-vision",
                                "label": "Gemini Vision",
                                "provider": "gemini",
                                "model": "gemini-2.5-flash",
                                "apiKeyEnv": "GEMINI_API_KEY",
                                "supportsVision": True,
                                "enabled": True,
                                "priority": 1,
                            }
                        ],
                        "cooldownSeconds": 120,
                    },
                )
                assert r_put_models.status_code == 200
                assert r_put_models.json()["source"] == "db"

                r_probe = await client.post(
                    "/api/admin/models/test",
                    headers=admin_hdr,
                    json={"routeId": "gemini-vision", "mode": "vision"},
                )
                assert r_probe.status_code == 200
                assert r_probe.json()["ok"] is True
                assert r_probe.json()["routeId"] == "gemini-vision"

                r_reset = await client.post(
                    "/api/admin/models/reset-cooldown",
                    headers=admin_hdr,
                    json={"routeId": "gemini-vision"},
                )
                assert r_reset.status_code == 200

                r_del_models = await client.delete("/api/admin/models", headers=admin_hdr)
                assert r_del_models.status_code == 200
                assert r_del_models.json()["source"] == "env"

                # 3. /api/admin/kb/docs CRUD + vector cleanup + kbVersion bump
                r_kb_put = await client.put(
                    "/api/admin/kb/docs/custom-guide",
                    headers=admin_hdr,
                    json={
                        "name": "Custom Guide.md",
                        "lang": "vi",
                        "category": "general",
                        "content": "# Hướng dẫn tuỳ chỉnh\n\nCài đặt nhanh trong 2 phút.",
                    },
                )
                assert r_kb_put.status_code == 200
                kb_v1 = r_kb_put.json()["kbVersion"]

                r_kb_list = await client.get("/api/admin/kb/docs", headers=admin_hdr)
                assert r_kb_list.status_code == 200
                assert any(d["sourceId"] == "custom-guide" for d in r_kb_list.json()["docs"])

                r_kb_del = await client.delete(
                    "/api/admin/kb/docs/custom-guide",
                    headers=admin_hdr,
                )
                assert r_kb_del.status_code == 200
                assert r_kb_del.json()["deleted"] is True
                assert r_kb_del.json()["kbVersion"] != kb_v1

                # 4. Conversations + feedback (cross-session 403, thumbs-up, thumbs-down + Resend alert)
                s1 = (await client.post("/api/chat/session", json={"lang": "vi"})).json()
                s2 = (await client.post("/api/chat/session", json={"lang": "vi"})).json()

                c1 = (
                    await client.post(
                        "/api/chat",
                        headers={"Authorization": f"Bearer {s1['token']}"},
                        json={"message": "Cài đặt Local MCP như thế nào?"},
                    )
                ).json()
                assert "messageId" in c1
                assert c1["sessionId"] == s1["sessionId"]

                # Cross-session rating -> 403
                r_cross = await client.post(
                    "/api/chat/feedback",
                    headers={"Authorization": f"Bearer {s2['token']}"},
                    json={"messageId": c1["messageId"], "rating": "down"},
                )
                assert r_cross.status_code == 403

                # Thumbs up -> NOT flagged, NO email
                r_up = await client.post(
                    "/api/chat/feedback",
                    headers={"Authorization": f"Bearer {s1['token']}"},
                    json={"messageId": c1["messageId"], "rating": "up"},
                )
                assert r_up.status_code == 200
                assert r_up.json()["flagged"] is False
                assert r_up.json()["notified"] is False
                assert len(sent_emails) == 0

                # Thumbs down -> flagged + Resend email to contacts@vietclans.org
                r_down = await client.post(
                    "/api/chat/feedback",
                    headers={"Authorization": f"Bearer {s1['token']}"},
                    json={
                        "messageId": c1["messageId"],
                        "rating": "down",
                        "note": "Thiếu bước cấu hình Windows",
                    },
                )
                assert r_down.status_code == 200
                assert r_down.json()["flagged"] is True
                assert r_down.json()["notified"] is True
                assert len(sent_emails) == 1
                assert sent_emails[0]["to"] == ["contacts@vietclans.org"]

                # Admin conversations list, detail & resolve
                r_convs = await client.get(
                    "/api/admin/conversations?status=flagged",
                    headers=admin_hdr,
                )
                assert r_convs.status_code == 200
                assert r_convs.json()["flaggedCount"] == 1
                assert r_convs.json()["conversations"][0]["sessionId"] == s1["sessionId"]

                r_detail = await client.get(
                    f"/api/admin/conversations/{s1['sessionId']}",
                    headers=admin_hdr,
                )
                assert r_detail.status_code == 200
                assert len(r_detail.json()["messages"]) == 2

                r_patch = await client.patch(
                    f"/api/admin/conversations/{s1['sessionId']}",
                    headers=admin_hdr,
                    json={"status": "resolved", "adminNotes": "Đã cập nhật docs Windows"},
                )
                assert r_patch.status_code == 200
                assert r_patch.json()["conversation"]["status"] == "resolved"
                assert r_patch.json()["conversation"]["flagged"] is False


async def test_slow_dns_does_not_freeze_the_chat(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    clear_isolate_routing_cache()
    cfg = make_test_config()
    route = {
        "id": "custom",
        "provider": "openai-compatible",
        "baseUrl": "https://slow.example.com/v1",
        "model": "m",
    }
    await save_routing_config(db, {"routes": [route]})
    assert (await load_effective_routing_config(db, cfg)).source == "db"

    release = threading.Event()

    def _stuck(_: str) -> list[str]:
        release.wait(5)
        return ["93.184.216.34"]

    monkeypatch.setattr("app.llm.routing_types._default_dns_resolver", _stuck)
    monkeypatch.setattr("app.llm.routing_store._VALIDATION_TIMEOUT_SECONDS", 0.1)
    try:
        load = asyncio.create_task(load_effective_routing_config(db, cfg, bypass_cache=True))
        started = time.monotonic()
        await asyncio.sleep(0.01)
        assert time.monotonic() - started < 0.09  # Other chats keep running meanwhile.
        kept = await load
        assert (kept.source, kept.config.routes[0].id) == ("db", "custom")

        # A configuration that was never checked is not used.
        await db.execute(
            "UPDATE kb_meta SET value = ? WHERE key = 'llm_routing_config'",
            (json.dumps({"routes": [{**route, "id": "unchecked"}]}),),
            commit=True,
        )
        unchecked = await load_effective_routing_config(db, cfg, bypass_cache=True)
        assert unchecked.source == "env"

        extra = json.dumps([{**route, "id": "from-env"}])
        env = make_test_config(LLM_FALLBACK_MODELS=extra)
        await db.execute("DELETE FROM kb_meta WHERE key = 'llm_routing_config'", commit=True)
        primary_only = await load_effective_routing_config(db, env, bypass_cache=True)
        assert [r.id for r in primary_only.config.routes] == ["primary"]
    finally:
        release.set()
        clear_isolate_routing_cache()
