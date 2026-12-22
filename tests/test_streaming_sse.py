"""Phase 5: SSE Streaming UX, Backward Compatibility & Admin UI Parity tests.

Mirrors local-mcp-support-agent/test/streaming-sse.test.ts (zero Cloudflare deps).
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from app.agent.loop import SupportAgentDeps
from app.conversations.lead_memory import get_lead_state
from app.llm.fallback_router import FallbackLLMRouter
from app.llm.routing_store import clear_isolate_cooldowns, clear_isolate_routing_cache
from app.llm.types import (
    LLMMessage,
    LLMRequest,
    LLMResponse,
    LLMStreamChunk,
    LLMUsage,
    ProviderKind,
)
from app.main import create_app
from app.security.middleware import sign_session_token
from app.storage.db import Database
from app.storage.vector_store import SQLiteNumpyVectorStore
from tests.conftest import FakeEmbeddingAdapter, FakeKVStore, make_test_config


def _parse_sse_events(body_text: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    current_event = "message"
    for line in body_text.splitlines():
        if line.startswith("event:"):
            current_event = line[6:].strip()
        elif line.startswith("data:"):
            events.append((current_event, json.loads(line[5:].strip())))
    return events


class _StubCompleteOnlyLLM:
    kind: ProviderKind = "openai-compatible"

    def __init__(self, content: str, model: str = "test-stream-model") -> None:
        self._content = content
        self._model = model

    async def complete(self, req: LLMRequest) -> LLMResponse:
        return LLMResponse(
            content=self._content,
            tool_calls=[],
            usage=LLMUsage(input_tokens=100, cached_input_tokens=0, output_tokens=25),
            finish_reason="stop",
            provider="openai-compatible",
            model=self._model,
        )


class TestPhase5StreamingSseAndBackwardCompat:
    @pytest.mark.asyncio
    async def test_streams_status_delta_done_events_on_post_chat_stream_1(
        self,
        db: Database,
        fake_kv: FakeKVStore,
        fake_embeddings: FakeEmbeddingAdapter,
        vector_store: SQLiteNumpyVectorStore,
    ) -> None:
        secret = "test-hmac-secret-phase5-streaming-32chars!!"
        cfg = make_test_config(
            SESSION_HMAC_SECRET=secret,
            ALLOWED_ORIGINS="https://local-mcp.vietclans.org",
        )
        signed = sign_session_token(secret=secret, lang="vi")
        llm = _StubCompleteOnlyLLM(
            "Dạ Local MCP Pro chạy hoàn toàn trên máy của bạn và hỗ trợ đầy đủ tính năng ạ.",
            model="test-stream-model",
        )

        app = create_app(
            config=cfg,
            db=db,
            kv=fake_kv,
            vector_store=vector_store,
            embeddings=fake_embeddings,
            enable_scheduler=False,
            agent_deps_factory=lambda c, d, k, v, w: SupportAgentDeps(
                db=d,
                kv=k,
                vector_store=v,
                embeddings=fake_embeddings,
                llm=llm,
                primary_model="test-stream-model",
                escalation_model="test-stream-model",
                config=c,
                wait_until=w,
            ),
        )

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            res = await client.post(
                "/api/chat?stream=1",
                headers={
                    "Authorization": f"Bearer {signed.token}",
                    "Content-Type": "application/json",
                    "Origin": "https://local-mcp.vietclans.org",
                },
                json={
                    "message": "Mình tên Minh, team 10 người muốn tìm hiểu Local MCP Pro có gì hay?",
                    "lang": "vi",
                },
            )

        assert res.status_code == 200
        assert "text/event-stream" in res.headers.get("content-type", "")
        assert res.headers.get("cache-control") == "no-cache"
        assert res.headers.get("x-accel-buffering") == "no"
        assert res.headers.get("x-content-type-options") == "nosniff"
        assert res.headers.get("access-control-allow-origin") == "https://local-mcp.vietclans.org"

        events = _parse_sse_events(res.text)
        event_names = [name for name, _ in events]
        assert event_names[0] == "status"
        assert "delta" in event_names
        assert event_names[-1] == "done"

        concatenated = "".join(
            str(data.get("text", "")) for name, data in events if name == "delta"
        )
        done_payload = next(data for name, data in events if name == "done")
        assert concatenated == done_payload["answer"]
        assert "Local MCP Pro" in done_payload["answer"]
        assert isinstance(done_payload["messageId"], str)
        assert done_payload["sessionId"] == signed.payload.sid

        # BackgroundTasks should have persisted extracted lead state on the conversation row
        lead_state = await get_lead_state(db, signed.payload.sid)
        assert lead_state is not None
        assert lead_state.customer_name == "Minh"

    @pytest.mark.asyncio
    async def test_preserves_backward_compatible_json_response_without_stream(
        self,
        db: Database,
        fake_kv: FakeKVStore,
        fake_embeddings: FakeEmbeddingAdapter,
        vector_store: SQLiteNumpyVectorStore,
    ) -> None:
        secret = "test-hmac-secret-phase5-json-32chars!!!!"
        cfg = make_test_config(SESSION_HMAC_SECRET=secret)
        signed = sign_session_token(secret=secret, lang="vi")
        llm = _StubCompleteOnlyLLM("Trả lời JSON chuẩn.", model="test-json-model")

        app = create_app(
            config=cfg,
            db=db,
            kv=fake_kv,
            vector_store=vector_store,
            embeddings=fake_embeddings,
            enable_scheduler=False,
            agent_deps_factory=lambda c, d, k, v, w: SupportAgentDeps(
                db=d,
                kv=k,
                vector_store=v,
                embeddings=fake_embeddings,
                llm=llm,
                primary_model="test-json-model",
                escalation_model="test-json-model",
                config=c,
                wait_until=w,
            ),
        )

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            res = await client.post(
                "/api/chat",
                headers={
                    "Authorization": f"Bearer {signed.token}",
                    "Content-Type": "application/json",
                },
                json={"message": "Chào bạn", "lang": "vi"},
            )

        assert res.status_code == 200
        assert "application/json" in res.headers.get("content-type", "")
        data = res.json()
        assert data["answer"] == "Trả lời JSON chuẩn."
        assert isinstance(data["messageId"], str)
        assert data["sessionId"] == signed.payload.sid

    @pytest.mark.asyncio
    async def test_fallback_router_stream_falls_back_to_complete_when_adapter_lacks_stream(
        self,
        db: Database,
    ) -> None:
        clear_isolate_cooldowns()
        clear_isolate_routing_cache()

        cfg = make_test_config(
            LLM_API_KEY="test-key",
            LLM_MODEL="no-stream-model",
        )
        router = FallbackLLMRouter(
            db=db,
            config=cfg,
            adapter_factory=lambda _route: _StubCompleteOnlyLLM(  # type: ignore[arg-type,return-value]
                "Fallback non-streaming answer",
                model="no-stream-model",
            ),
        )

        chunks: list[LLMStreamChunk] = []
        async for chunk in router.stream(
            LLMRequest(
                model="auto",
                messages=[LLMMessage(role="user", content="Hello")],
                max_tokens=256,
                temperature=0.2,
            )
        ):
            chunks.append(chunk)

        assert any(c.type == "text" and c.delta == "Fallback non-streaming answer" for c in chunks)
        assert any(
            c.type == "done"
            and c.routing_meta is not None
            and c.routing_meta.model == "no-stream-model"
            for c in chunks
        )

    @pytest.mark.asyncio
    async def test_admin_ui_renders_all_four_tabs_without_cloudflare_clef(
        self,
        db: Database,
        fake_kv: FakeKVStore,
        fake_embeddings: FakeEmbeddingAdapter,
        vector_store: SQLiteNumpyVectorStore,
    ) -> None:
        cfg = make_test_config()
        app = create_app(
            config=cfg,
            db=db,
            kv=fake_kv,
            vector_store=vector_store,
            embeddings=fake_embeddings,
            enable_scheduler=False,
        )

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            res = await client.get("/admin")

        assert res.status_code == 200
        html = res.text
        assert 'data-tab="persona"' in html
        assert "Persona &amp; Sales" in html
        assert "Live Test Decision" in html
        assert "Dạy Bot / Lưu câu mẫu" in html
        assert "typesafe-jev" in html
        assert "workers-ai-clef" not in html
        assert "costInputPer1M" in html
        assert "cacheEligible" in html
        assert "/api/admin/golden-qa" in html
