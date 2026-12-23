"""Tests for LLM adapters (OpenAI Chat & Responses, Gemini), Embeddings (Local ONNX, OpenAI, Gemini), Factory, Fallback Router, and SSRF guard."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import httpx
import numpy as np
import pytest
import respx

from app.config import DEFAULT_EMBEDDING_MODEL
from app.llm.embeddings import (
    DEFAULT_LOCAL_DIMENSIONS,
    GeminiEmbeddingAdapter,
    LocalONNXEmbeddingAdapter,
    OpenAICompatibleEmbeddingAdapter,
    create_embedding_adapter,
)
from app.llm.factory import (
    DEFAULT_GEMINI_MODEL,
    DEFAULT_OPENAI_MODEL,
    create_llm_adapter,
    create_llm_client_bundle,
    resolve_cache_key,
    resolve_models,
)
from app.llm.fallback_router import FallbackLLMRouter
from app.llm.gemini import GeminiAdapter
from app.llm.openai_compatible import OpenAICompatibleAdapter
from app.llm.routing_store import (
    clear_isolate_cooldowns,
    clear_isolate_routing_cache,
    save_routing_config,
)
from app.llm.routing_types import (
    ModelRouteConfig,
    ModelRoutingConfigInput,
    is_safe_upstream_base_url,
)
from app.llm.types import (
    ImageAttachment,
    LLMMessage,
    LLMProviderError,
    LLMRequest,
    LLMResponse,
    LLMStreamChunk,
    LLMUsage,
    ToolCall,
    ToolDefinition,
)
from app.storage.db import Database
from tests.conftest import make_test_config


def _base_request(**overrides: Any) -> LLMRequest:
    params: dict[str, Any] = {
        "model": "test-model",
        "messages": [
            LLMMessage(role="system", content="STATIC SYSTEM PREFIX"),
            LLMMessage(role="user", content="Giá bản Pro bao nhiêu?"),
        ],
        "max_tokens": 256,
        "temperature": 0.2,
        "cache_key": "local-mcp-support:abc123def456",
    }
    params.update(overrides)
    return LLMRequest(**params)


class TestOpenAICompatibleAdapter:
    @respx.mock
    async def test_omits_prompt_cache_key_by_default_and_parses_cached_tokens(self) -> None:
        route = respx.post("https://proxy.example.com/v1/chat/completions").mock(
            return_value=httpx.Response(
                200,
                json={
                    "model": "custom-fast",
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {"content": "Bản Pro có giá 20.000đ/tháng/máy."},
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 1500,
                        "completion_tokens": 42,
                        "prompt_tokens_details": {"cached_tokens": 1200},
                    },
                },
            )
        )

        async with httpx.AsyncClient() as client:
            adapter = OpenAICompatibleAdapter(
                kind="openai-compatible",
                base_url="https://proxy.example.com/v1/",
                api_key="sk-custom",
                http_client=client,
            )
            res = await adapter.complete(_base_request())

        assert res.content == "Bản Pro có giá 20.000đ/tháng/máy."
        assert res.tool_calls == []
        assert res.usage == LLMUsage(input_tokens=1500, cached_input_tokens=1200, output_tokens=42)
        assert res.finish_reason == "stop"
        assert res.provider == "openai-compatible"
        assert res.model == "custom-fast"

        req = route.calls[0].request
        sent_body = json.loads(req.content)
        assert "prompt_cache_key" not in sent_body
        assert sent_body["stream"] is False
        assert req.headers["Authorization"] == "Bearer sk-custom"

    @respx.mock
    async def test_supports_deepseek_prompt_cache_hit_tokens_and_missing_usage(self) -> None:
        respx.post("https://api.deepseek.com/v1/chat/completions").mock(
            side_effect=[
                httpx.Response(
                    200,
                    json={
                        "choices": [{"finish_reason": "stop", "message": {"content": "ok"}}],
                        "usage": {
                            "prompt_tokens": 800,
                            "completion_tokens": 20,
                            "prompt_cache_hit_tokens": 640,
                        },
                    },
                ),
                httpx.Response(
                    200,
                    json={
                        "choices": [{"finish_reason": "stop", "message": {"content": "no-usage"}}]
                    },
                ),
            ]
        )

        async with httpx.AsyncClient() as client:
            adapter = OpenAICompatibleAdapter(
                base_url="https://api.deepseek.com/v1",
                http_client=client,
            )
            first = await adapter.complete(_base_request())
            second = await adapter.complete(_base_request())

        assert first.usage == LLMUsage(input_tokens=800, cached_input_tokens=640, output_tokens=20)
        assert second.usage == LLMUsage(input_tokens=0, cached_input_tokens=0, output_tokens=0)

    @respx.mock
    async def test_sends_prompt_cache_key_in_native_openai_and_serializes_tool_calls(self) -> None:
        route = respx.post("https://api.openai.com/v1/chat/completions").mock(
            return_value=httpx.Response(
                200,
                json={
                    "model": "gpt-4o-mini",
                    "choices": [
                        {
                            "finish_reason": "tool_calls",
                            "message": {
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": "call_1",
                                        "type": "function",
                                        "function": {
                                            "name": "get_latest_release",
                                            "arguments": json.dumps({"platform": "windows"}),
                                        },
                                    }
                                ],
                            },
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 2000,
                        "completion_tokens": 18,
                        "prompt_tokens_details": {"cached_tokens": 1800},
                    },
                },
            )
        )

        async with httpx.AsyncClient() as client:
            adapter = OpenAICompatibleAdapter(
                kind="openai",
                api_key="sk-openai",
                http_client=client,
            )
            res = await adapter.complete(
                _base_request(
                    model="gpt-4o-mini",
                    tools=[
                        ToolDefinition(
                            name="get_latest_release",
                            description="Fetch release info",
                            parameters={
                                "type": "object",
                                "properties": {"platform": {"type": "string"}},
                            },
                        )
                    ],
                    messages=[
                        LLMMessage(role="system", content="SYS"),
                        LLMMessage(role="user", content="Check latest"),
                        LLMMessage(
                            role="assistant",
                            content="",
                            tool_calls=[
                                ToolCall(
                                    id="prev_1",
                                    name="search_kb",
                                    arguments={"query": "release"},
                                )
                            ],
                        ),
                        LLMMessage(role="tool", tool_call_id="prev_1", content='{"hits":[]}'),
                    ],
                )
            )

        body = json.loads(route.calls[0].request.content)
        assert body["prompt_cache_key"] == "local-mcp-support:abc123def456"
        assert body["tool_choice"] == "auto"
        assert body["messages"][2]["tool_calls"] == [
            {
                "id": "prev_1",
                "type": "function",
                "function": {"name": "search_kb", "arguments": '{"query":"release"}'},
            }
        ]
        assert body["messages"][3] == {
            "role": "tool",
            "tool_call_id": "prev_1",
            "content": '{"hits":[]}',
        }

        assert res.finish_reason == "tool_calls"
        assert len(res.tool_calls) == 1
        assert res.tool_calls[0].id == "call_1"
        assert res.tool_calls[0].name == "get_latest_release"
        assert res.tool_calls[0].arguments == {"platform": "windows"}

    @respx.mock
    async def test_streams_sse_deltas_reassembles_fragmented_tool_calls_and_usage(self) -> None:
        sse_payload = "".join(
            [
                'data: {"choices":[{"delta":{"content":"Xin "}}]}\n\n',
                'data: {"choices":[{"delta":{"content":"chào!"}}]}\r\n\r\n',
                'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"tc_9","function":{"name":"search_","arguments":"{\\"que"}}]}}]}\n\n',
                'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"name":"kb","arguments":"ry\\":\\"pro\\"}"}}]},"finish_reason":"tool_calls"}]}\n\n',
                'data: {"choices":[],"usage":{"prompt_tokens":1000,"completion_tokens":30,"prompt_tokens_details":{"cached_tokens":750}}}\n\n',
                "data: [DONE]\n\n",
            ]
        )

        respx.post("https://proxy.example.com/v1/chat/completions").mock(
            return_value=httpx.Response(
                200,
                content=sse_payload.encode("utf-8"),
                headers={"Content-Type": "text/event-stream"},
            )
        )

        async with httpx.AsyncClient() as client:
            adapter = OpenAICompatibleAdapter(
                base_url="https://proxy.example.com/v1",
                http_client=client,
            )
            events: list[LLMStreamChunk] = []
            async for chunk in adapter.stream(_base_request()):
                events.append(chunk)

        assert events == [
            LLMStreamChunk(type="text", delta="Xin "),
            LLMStreamChunk(type="text", delta="chào!"),
            LLMStreamChunk(
                type="usage",
                usage=LLMUsage(input_tokens=1000, cached_input_tokens=750, output_tokens=30),
            ),
            LLMStreamChunk(
                type="tool_call",
                tool_call=ToolCall(
                    id="tc_9",
                    name="search_kb",
                    arguments={"query": "pro"},
                    raw_arguments='{"query":"pro"}',
                ),
            ),
            LLMStreamChunk(type="done", finish_reason="tool_calls"),
        ]

    @respx.mock
    async def test_raises_descriptive_error_on_non_ok_status(self) -> None:
        respx.post("https://proxy.example.com/v1/chat/completions").mock(
            return_value=httpx.Response(401, text="Unauthorized")
        )
        async with httpx.AsyncClient() as client:
            adapter = OpenAICompatibleAdapter(
                base_url="https://proxy.example.com/v1",
                http_client=client,
            )
            with pytest.raises(LLMProviderError, match=r"HTTP 401"):
                await adapter.complete(_base_request())

    @respx.mock
    async def test_responses_wire_api_sse_tool_calls_and_cached_tokens(self) -> None:
        sse_body = "\n".join(
            [
                "event: response.created",
                'data: {"type":"response.created","response":{"id":"resp_1","model":"openai/gpt-6-luna","status":"in_progress"}}',
                "",
                "event: response.output_text.delta",
                'data: {"type":"response.output_text.delta","delta":"Xin "}',
                "",
                "event: response.output_text.delta",
                'data: {"type":"response.output_text.delta","delta":"chào!"}',
                "",
                "event: response.output_item.added",
                'data: {"type":"response.output_item.added","output_index":1,"item":{"id":"fc_1","type":"function_call","call_id":"call_42","name":"search_kb","arguments":""}}',
                "",
                "event: response.function_call_arguments.delta",
                'data: {"type":"response.function_call_arguments.delta","item_id":"fc_1","output_index":1,"delta":"{\\"query\\":\\"gia pro\\"}"}',
                "",
                "event: response.completed",
                'data: {"type":"response.completed","response":{"id":"resp_1","model":"openai/gpt-6-luna","status":"completed","usage":{"input_tokens":2800,"input_tokens_details":{"cached_tokens":2400},"output_tokens":45}}}',
                "",
            ]
        )

        route = respx.post("http://127.0.0.1:8082/v1/responses").mock(
            return_value=httpx.Response(
                200,
                content=sse_body.encode("utf-8"),
                headers={"Content-Type": "text/event-stream"},
            )
        )

        config = make_test_config(
            LLM_PROVIDER="openai-compatible",
            LLM_BASE_URL="http://127.0.0.1:8082/v1",
            LLM_API_KEY="fcc-local",
            LLM_MODEL="openai/gpt-6-luna",
            LLM_WIRE_API="responses",
            LLM_SEND_CACHE_KEY="true",
        )

        async with httpx.AsyncClient() as client:
            adapter = create_llm_adapter(config, http_client=client)
            res = await adapter.complete(
                _base_request(model="openai/gpt-6-luna", cache_key="local-mcp-support:v1")
            )

        sent_body = json.loads(route.calls[0].request.content)
        assert sent_body["instructions"]
        assert sent_body["store"] is False
        assert sent_body["stream"] is True
        assert sent_body["prompt_cache_key"] == "local-mcp-support:v1"
        assert "max_tokens" not in sent_body
        assert "max_output_tokens" not in sent_body

        assert res.content == "Xin chào!"
        assert len(res.tool_calls) == 1
        assert res.tool_calls[0].id == "call_42"
        assert res.tool_calls[0].name == "search_kb"
        assert res.tool_calls[0].arguments == {"query": "gia pro"}
        assert res.finish_reason == "tool_calls"
        assert res.usage == LLMUsage(
            input_tokens=2800,
            cached_input_tokens=2400,
            output_tokens=45,
        )


class TestGeminiAdapter:
    @respx.mock
    async def test_translates_messages_tools_skips_thought_parts_and_parses_cache(self) -> None:
        route = respx.post(
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    "modelVersion": "gemini-2.5-flash",
                    "candidates": [
                        {
                            "finishReason": "STOP",
                            "content": {
                                "parts": [
                                    {"text": "internal reasoning", "thought": True},
                                    {"text": "Đang kiểm tra phiên bản..."},
                                    {
                                        "functionCall": {
                                            "name": "get_latest_release",
                                            "args": {"platform": "macos"},
                                        }
                                    },
                                ]
                            },
                        }
                    ],
                    "usageMetadata": {
                        "promptTokenCount": 3000,
                        "cachedContentTokenCount": 2500,
                        "candidatesTokenCount": 45,
                        "thoughtsTokenCount": 15,
                    },
                },
            )
        )

        async with httpx.AsyncClient() as client:
            adapter = GeminiAdapter(api_key="gm-test-key", http_client=client)
            res = await adapter.complete(
                _base_request(
                    model="gemini-2.5-flash",
                    tools=[
                        ToolDefinition(
                            name="get_latest_release",
                            description="Get latest version",
                            parameters={
                                "$schema": "http://json-schema.org/draft-07/schema#",
                                "type": "object",
                                "properties": {"platform": {"type": "string"}},
                                "additionalProperties": False,
                            },
                        )
                    ],
                    messages=[
                        LLMMessage(role="system", content="STATIC PREFIX"),
                        LLMMessage(role="user", content="Check macOS release"),
                        LLMMessage(
                            role="assistant",
                            content="",
                            tool_calls=[
                                ToolCall(
                                    id="c1",
                                    name="search_kb",
                                    arguments={"query": "macos"},
                                )
                            ],
                        ),
                        LLMMessage(role="tool", tool_call_id="c1", content='{"ok":true}'),
                    ],
                )
            )

        assert res.content == "Đang kiểm tra phiên bản..."
        assert res.tool_calls == [
            ToolCall(
                id="gemini_call_0_get_latest_release",
                name="get_latest_release",
                arguments={"platform": "macos"},
                raw_arguments='{"platform":"macos"}',
            )
        ]
        assert res.usage == LLMUsage(input_tokens=3000, cached_input_tokens=2500, output_tokens=60)
        assert res.finish_reason == "tool_calls"
        assert res.provider == "gemini"
        assert res.model == "gemini-2.5-flash"

        req = route.calls[0].request
        assert req.headers["x-goog-api-key"] == "gm-test-key"
        payload = json.loads(req.content)
        assert payload["systemInstruction"] == {"parts": [{"text": "STATIC PREFIX"}]}
        assert "cachedContent" not in payload
        assert payload["tools"][0]["functionDeclarations"][0]["parameters"] == {
            "type": "object",
            "properties": {"platform": {"type": "string"}},
        }
        assert payload["contents"][2] == {
            "role": "user",
            "parts": [{"functionResponse": {"name": "search_kb", "response": {"ok": True}}}],
        }

    @respx.mock
    async def test_attaches_explicit_cached_content_and_omits_system_and_tools(self) -> None:
        route = respx.post(
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    "candidates": [
                        {"finishReason": "STOP", "content": {"parts": [{"text": "cached ok"}]}}
                    ],
                    "usageMetadata": {
                        "promptTokenCount": 2800,
                        "cachedContentTokenCount": 2600,
                        "candidatesTokenCount": 10,
                    },
                },
            )
        )

        async with httpx.AsyncClient() as client:
            adapter = GeminiAdapter(
                api_key="gm-test-key",
                cached_content_by_key={
                    "local-mcp-support:abc123def456": "cachedContents/kb-abc123"
                },
                http_client=client,
            )
            res = await adapter.complete(
                _base_request(
                    model="gemini-2.5-flash",
                    tools=[
                        ToolDefinition(
                            name="search_kb",
                            description="Search KB",
                            parameters={"type": "object", "properties": {}},
                        )
                    ],
                )
            )

        assert res.content == "cached ok"
        assert res.usage.cached_input_tokens == 2600
        payload = json.loads(route.calls[0].request.content)
        assert payload["cachedContent"] == "cachedContents/kb-abc123"
        assert "systemInstruction" not in payload
        assert "tools" not in payload

    @respx.mock
    async def test_streams_sse_responses_from_gemini(self) -> None:
        sse_payload = "".join(
            [
                'data: {"candidates":[{"content":{"parts":[{"text":"Hello "}]}}]}\n\n',
                'data: {"candidates":[{"content":{"parts":[{"text":"world!"}]},"finishReason":"STOP"}],"usageMetadata":{"promptTokenCount":500,"cachedContentTokenCount":400,"candidatesTokenCount":5}}\n\n',
            ]
        )
        respx.post(
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:streamGenerateContent?alt=sse"
        ).mock(
            return_value=httpx.Response(
                200,
                content=sse_payload.encode("utf-8"),
                headers={"Content-Type": "text/event-stream"},
            )
        )

        async with httpx.AsyncClient() as client:
            adapter = GeminiAdapter(api_key="gm-key", http_client=client)
            chunks = [c async for c in adapter.stream(_base_request(model="gemini-2.5-flash"))]

        assert chunks == [
            LLMStreamChunk(type="text", delta="Hello "),
            LLMStreamChunk(type="text", delta="world!"),
            LLMStreamChunk(
                type="usage",
                usage=LLMUsage(input_tokens=500, cached_input_tokens=400, output_tokens=5),
            ),
            LLMStreamChunk(type="done", finish_reason="stop"),
        ]


class TestMultimodalImageSerialization:
    @respx.mock
    async def test_serializes_images_across_responses_chat_and_gemini(self) -> None:
        sample_img = ImageAttachment(mime_type="image/png", data="iVBORw0KGgo=")
        req_with_image = _base_request(
            messages=[
                LLMMessage(role="system", content="You are a support bot."),
                LLMMessage(role="user", content="What error is this?", images=[sample_img]),
            ]
        )

        resp_route = respx.post("http://127.0.0.1:8082/v1/responses").mock(
            return_value=httpx.Response(
                200,
                json={
                    "id": "resp_img",
                    "model": "openai/gpt-6-luna",
                    "status": "completed",
                    "output_text": "Error 401",
                    "usage": {"input_tokens": 100, "output_tokens": 10},
                },
            )
        )
        chat_route = respx.post("https://api.openai.com/v1/chat/completions").mock(
            return_value=httpx.Response(
                200,
                json={
                    "model": "gpt-4o-mini",
                    "choices": [{"finish_reason": "stop", "message": {"content": "Error 401"}}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 10},
                },
            )
        )
        gemini_route = respx.post(
            "https://generativelanguage.googleapis.com/v1beta/models/test-model:generateContent"
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    "candidates": [
                        {"content": {"parts": [{"text": "Error 401"}]}, "finishReason": "STOP"}
                    ],
                    "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 10},
                },
            )
        )

        async with httpx.AsyncClient() as client:
            responses_adapter = OpenAICompatibleAdapter(
                base_url="http://127.0.0.1:8082/v1",
                wire_api="responses",
                http_client=client,
            )
            await responses_adapter.complete(req_with_image)

            chat_adapter = OpenAICompatibleAdapter(
                base_url="https://api.openai.com/v1",
                wire_api="chat",
                http_client=client,
            )
            await chat_adapter.complete(req_with_image)

            gemini_adapter = GeminiAdapter(api_key="gm-key", http_client=client)
            await gemini_adapter.complete(req_with_image)

        responses_body = json.loads(resp_route.calls[0].request.content)
        assert responses_body["input"][0]["content"] == [
            {"type": "input_text", "text": "What error is this?"},
            {
                "type": "input_image",
                "image_url": "data:image/png;base64,iVBORw0KGgo=",
                "detail": "auto",
            },
        ]

        chat_body = json.loads(chat_route.calls[0].request.content)
        assert chat_body["messages"][1]["content"] == [
            {"type": "text", "text": "What error is this?"},
            {
                "type": "image_url",
                "image_url": {"url": "data:image/png;base64,iVBORw0KGgo=", "detail": "auto"},
            },
        ]

        gemini_body = json.loads(gemini_route.calls[0].request.content)
        assert gemini_body["contents"][0]["parts"] == [
            {"text": "What error is this?"},
            {"inlineData": {"mimeType": "image/png", "data": "iVBORw0KGgo="}},
        ]


class TestEmbeddingAdapters:
    async def test_local_onnx_embedding_adapter_lazy_loads_and_offloads_to_thread(self) -> None:
        loaded_args: list[tuple[str, str]] = []

        class FakeFastEmbedModel:
            def embed(self, texts: list[str], batch_size: int = 32) -> list[np.ndarray]:
                assert batch_size > 0
                return [
                    np.full((DEFAULT_LOCAL_DIMENSIONS,), float(idx + 1) * 0.1, dtype=np.float32)
                    for idx, _ in enumerate(texts)
                ]

        def factory(model_name: str, cache_dir: str) -> FakeFastEmbedModel:
            loaded_args.append((model_name, cache_dir))
            return FakeFastEmbedModel()

        adapter = LocalONNXEmbeddingAdapter(
            model=DEFAULT_EMBEDDING_MODEL,
            cache_dir="/tmp/fastembed-test-cache",
            model_factory=factory,
        )

        # Lazy load: factory not called yet
        assert loaded_args == []
        assert adapter.provider == "local"
        assert adapter.model == DEFAULT_EMBEDDING_MODEL
        assert adapter.dimensions == DEFAULT_LOCAL_DIMENSIONS
        assert await adapter.embed([]) == []
        assert loaded_args == []

        vectors = await adapter.embed(["hello", "world"])
        assert len(loaded_args) == 1
        assert loaded_args[0] == (DEFAULT_EMBEDDING_MODEL, "/tmp/fastembed-test-cache")
        assert len(vectors) == 2
        assert len(vectors[0]) == DEFAULT_LOCAL_DIMENSIONS
        assert vectors[0][0] == pytest.approx(0.1, abs=1e-5)
        assert vectors[1][0] == pytest.approx(0.2, abs=1e-5)

        # Subsequent call reuses cached model instance
        single = await adapter.embed_one("again")
        assert len(single) == DEFAULT_LOCAL_DIMENSIONS
        assert len(loaded_args) == 1

    @respx.mock
    async def test_openai_compatible_embedding_adapter_sorts_out_of_order_indices(self) -> None:
        route = respx.post("https://emb.example.com/v1/embeddings").mock(
            side_effect=[
                httpx.Response(
                    200,
                    json={
                        "data": [
                            {"index": 1, "embedding": [0.5, 0.6]},
                            {"index": 0, "embedding": [0.1, 0.2]},
                        ]
                    },
                ),
                httpx.Response(
                    200,
                    json={"data": [{"index": 0, "embedding": [0.9, 1.0]}]},
                ),
            ]
        )

        async with httpx.AsyncClient() as client:
            adapter = OpenAICompatibleEmbeddingAdapter(
                base_url="https://emb.example.com/v1/",
                api_key="emb-key",
                model="text-embedding-3-small",
                http_client=client,
            )
            vectors = await adapter.embed(["first", "second"])
            single = await adapter.embed_one("only")

        assert vectors == [[0.1, 0.2], [0.5, 0.6]]
        assert single == [0.9, 1.0]
        assert route.call_count == 2

    @respx.mock
    async def test_gemini_embedding_adapter_batches_requests(self) -> None:
        route = respx.post(
            "https://generativelanguage.googleapis.com/v1beta/models/text-embedding-004:batchEmbedContents"
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    "embeddings": [
                        {"values": [0.1, 0.2, 0.3]},
                        {"values": [0.4, 0.5, 0.6]},
                    ]
                },
            )
        )

        async with httpx.AsyncClient() as client:
            adapter = GeminiEmbeddingAdapter(
                api_key="gm-emb-key",
                model="text-embedding-004",
                http_client=client,
            )
            vectors = await adapter.embed(["one", "two"])

        assert vectors == [[0.1, 0.2, 0.3], [0.4, 0.5, 0.6]]
        assert route.calls[0].request.headers["x-goog-api-key"] == "gm-emb-key"

    def test_create_embedding_adapter_defaults_to_local_and_validates_api_providers(self) -> None:
        default_cfg = make_test_config()
        default_adapter = create_embedding_adapter(default_cfg)
        assert default_adapter.provider == "local"
        assert default_adapter.model == DEFAULT_EMBEDDING_MODEL
        assert default_adapter.dimensions == DEFAULT_LOCAL_DIMENSIONS

        missing_base_cfg = make_test_config(EMBEDDING_PROVIDER="openai-compatible")
        with pytest.raises(ValueError, match=r"EMBEDDING_BASE_URL"):
            create_embedding_adapter(missing_base_cfg)

        missing_gem_cfg = make_test_config(
            EMBEDDING_PROVIDER="gemini",
            LLM_API_KEY=None,
            GEMINI_API_KEY=None,
            EMBEDDING_API_KEY=None,
        )
        with pytest.raises(ValueError, match=r"GEMINI_API_KEY"):
            create_embedding_adapter(missing_gem_cfg)

        custom_cfg = make_test_config(
            EMBEDDING_PROVIDER="openai-compatible",
            EMBEDDING_BASE_URL="https://emb.example.com/v1",
            EMBEDDING_API_KEY="emb-secret",
            EMBEDDING_MODEL="bge-m3",
        )
        custom_adapter = create_embedding_adapter(custom_cfg)
        assert custom_adapter.provider == "openai-compatible"
        assert custom_adapter.model == "bge-m3"


class TestLLMFactory:
    @respx.mock
    async def test_routes_openai_and_gemini_through_ai_gateway_url(self) -> None:
        oai_route = respx.post(
            "https://gateway.ai.cloudflare.com/v1/acc/gw/openai/chat/completions"
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    "choices": [{"finish_reason": "stop", "message": {"content": "oai"}}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 2},
                },
            )
        )
        gem_route = respx.post(
            "https://gateway.ai.cloudflare.com/v1/acc/gw/google-ai-studio/v1beta/models/gemini-2.5-flash:generateContent"
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    "candidates": [
                        {"finishReason": "STOP", "content": {"parts": [{"text": "gem"}]}}
                    ],
                    "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 2},
                },
            )
        )

        async with httpx.AsyncClient() as client:
            oai_cfg = make_test_config(
                LLM_PROVIDER="openai",
                LLM_BASE_URL=None,
                OPENAI_API_KEY="sk-test",
                AI_GATEWAY_URL="https://gateway.ai.cloudflare.com/v1/acc/gw/",
            )
            oai_adapter = create_llm_adapter(oai_cfg, http_client=client)
            await oai_adapter.complete(_base_request(model=DEFAULT_OPENAI_MODEL))

            gem_cfg = make_test_config(
                LLM_PROVIDER="gemini",
                LLM_BASE_URL=None,
                GEMINI_API_KEY="gm-test",
                AI_GATEWAY_URL="https://gateway.ai.cloudflare.com/v1/acc/gw",
            )
            gem_adapter = create_llm_adapter(gem_cfg, http_client=client)
            await gem_adapter.complete(_base_request(model=DEFAULT_GEMINI_MODEL))

        assert oai_route.call_count == 1
        assert gem_route.call_count == 1

    def test_resolves_models_cache_key_and_validates_missing_credentials(self) -> None:
        cfg = make_test_config(
            LLM_PROVIDER="openai",
            OPENAI_API_KEY="sk-test",
            LLM_MODEL="",
            LLM_ESCALATION_MODEL="gpt-4o",
        )
        bundle = create_llm_client_bundle(cfg)
        assert bundle.adapter.kind == "openai"
        assert bundle.primary_model == DEFAULT_OPENAI_MODEL
        assert bundle.escalation_model == "gpt-4o"
        assert resolve_cache_key("v123") == "local-mcp-support:v123"

        missing_model = make_test_config(
            LLM_PROVIDER="openai-compatible",
            LLM_BASE_URL="https://llm.example.com/v1",
            LLM_MODEL="",
        )
        with pytest.raises(ValueError, match=r"LLM_MODEL"):
            resolve_models(missing_model)

        missing_base = make_test_config(
            LLM_PROVIDER="openai-compatible",
            LLM_BASE_URL="",
        )
        with pytest.raises(ValueError, match=r"LLM_BASE_URL"):
            create_llm_adapter(missing_base)

        missing_oai = make_test_config(
            LLM_PROVIDER="openai",
            LLM_API_KEY=None,
            OPENAI_API_KEY=None,
        )
        with pytest.raises(ValueError, match=r"OPENAI_API_KEY"):
            create_llm_adapter(missing_oai)

        missing_gem = make_test_config(
            LLM_PROVIDER="gemini",
            LLM_API_KEY=None,
            GEMINI_API_KEY=None,
        )
        with pytest.raises(ValueError, match=r"GEMINI_API_KEY"):
            create_llm_adapter(missing_gem)


class TestFallbackRouterAndSSRFGuard:
    def setup_method(self) -> None:
        clear_isolate_cooldowns()
        clear_isolate_routing_cache()

    def test_ssrf_guard_blocks_http_private_loopback_link_local_and_dns_rebinding(self) -> None:
        # Allowed public HTTPS with public DNS IP
        assert is_safe_upstream_base_url(
            "https://api.openai.com/v1",
            dns_resolver=lambda _h: ["104.18.7.192"],
        )

        # Blocked: non-HTTPS, credentials, localhost, internal TLDs, IP literals
        for bad_url in [
            "http://api.openai.com/v1",
            "https://user:pass@api.openai.com/v1",
            "https://localhost:8080/v1",
            "https://service.internal/v1",
            "https://mybox.local/v1",
            "https://127.0.0.1/v1",
            "https://10.0.0.5/v1",
            "https://172.16.0.1/v1",
            "https://192.168.1.10/v1",
            "https://169.254.169.254/latest/meta-data",
            "https://100.64.0.1/v1",
            "https://[::1]/v1",
        ]:
            assert not is_safe_upstream_base_url(bad_url, resolve_dns=False), bad_url

        # Blocked: public hostname resolving to private/loopback/link-local IP via DNS
        assert not is_safe_upstream_base_url(
            "https://rebind.evil.example/v1",
            dns_resolver=lambda _h: ["127.0.0.1"],
        )
        assert not is_safe_upstream_base_url(
            "https://metadata.evil.example/v1",
            dns_resolver=lambda _h: ["169.254.169.254"],
        )
        assert not is_safe_upstream_base_url(
            "https://lan.evil.example/v1",
            dns_resolver=lambda _h: ["10.20.30.40"],
        )

    async def test_fallback_router_cross_provider_fallback_and_modality_aware_cooldown(
        self,
        db: Database,
    ) -> None:
        config = make_test_config(
            LLM_API_KEY="key-primary",
            GEMINI_API_KEY="key-gemini",
        )
        await save_routing_config(
            db,
            ModelRoutingConfigInput(
                strategy="ordered_fallback",
                cooldown_seconds=120,
                routes=[
                    ModelRouteConfig(
                        id="route-primary",
                        provider="openai-compatible",
                        base_url="https://api.openai.com/v1",
                        model="primary-model",
                        api_key_env="LLM_API_KEY",
                        supports_vision=True,
                        priority=1,
                    ),
                    ModelRouteConfig(
                        id="route-backup",
                        provider="gemini",
                        model="gemini-2.5-flash",
                        api_key_env="GEMINI_API_KEY",
                        supports_vision=True,
                        priority=2,
                    ),
                ],
            ),
        )

        calls: list[tuple[str, str]] = []
        fail_primary_text = True

        class StubAdapter:
            def __init__(self, route_id: str, provider: str) -> None:
                self.route_id = route_id
                self.kind = provider

            async def complete(self, req: LLMRequest) -> LLMResponse:
                has_img = any(bool(m.images) for m in req.messages)
                calls.append((self.route_id, "vision" if has_img else "text"))
                if self.route_id == "route-primary" and not has_img and fail_primary_text:
                    raise LLMProviderError("upstream 503", status=503, provider=self.kind)
                return LLMResponse(
                    content=f"ok-from-{self.route_id}",
                    tool_calls=[],
                    usage=LLMUsage(input_tokens=10, cached_input_tokens=0, output_tokens=5),
                    finish_reason="stop",
                    provider=self.kind,
                    model=req.model,
                )

        fixed_now = datetime(2026, 12, 20, 10, 0, 0, tzinfo=UTC)
        router = FallbackLLMRouter(
            db=db,
            config=config,
            now=lambda: fixed_now,
            adapter_factory=lambda route: StubAdapter(route.id, route.provider),
        )

        # 1) Text request: primary fails with 503 -> falls back to backup and puts primary(text) in cooldown
        res1 = await router.complete(_base_request())
        assert res1.content == "ok-from-route-backup"
        assert res1.routing_meta is not None
        assert res1.routing_meta.route_id == "route-backup"
        assert res1.routing_meta.fallback_used is True
        assert calls == [("route-primary", "text"), ("route-backup", "text")]

        # 2) Second text request while in cooldown: skips primary, hits backup directly
        calls.clear()
        res2 = await router.complete(_base_request())
        assert res2.content == "ok-from-route-backup"
        assert calls == [("route-backup", "text")]

        # 3) Vision request while primary(text) is in cooldown: primary(vision) is NOT cooled down!
        calls.clear()
        vision_req = _base_request(
            messages=[
                LLMMessage(role="system", content="SYS"),
                LLMMessage(
                    role="user",
                    content="Inspect screenshot",
                    images=[ImageAttachment(mime_type="image/png", data="iVBORw0KGgo=")],
                ),
            ]
        )
        res3 = await router.complete(vision_req)
        assert res3.content == "ok-from-route-primary"
        assert res3.routing_meta is not None
        assert res3.routing_meta.route_id == "route-primary"
        assert res3.routing_meta.fallback_used is False
        assert calls == [("route-primary", "vision")]


class TestGeminiThoughtSignature:
    @pytest.mark.asyncio
    async def test_preserves_thought_signature_on_function_calls(self) -> None:
        captured_bodies: list[dict[str, Any]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode("utf-8"))
            captured_bodies.append(body)
            if len(captured_bodies) == 1:
                return httpx.Response(
                    200,
                    json={
                        "candidates": [
                            {
                                "content": {
                                    "role": "model",
                                    "parts": [
                                        {
                                            "functionCall": {
                                                "name": "search_kb",
                                                "args": {"query": "pro pricing"},
                                            },
                                            "thoughtSignature": "sig-abc-123",
                                        }
                                    ],
                                },
                                "finishReason": "STOP",
                            }
                        ]
                    },
                )
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {
                                "role": "model",
                                "parts": [{"text": "Pro is 20,000đ/month."}],
                            },
                            "finishReason": "STOP",
                        }
                    ]
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            adapter = GeminiAdapter(api_key="test-key", http_client=client)
            r1 = await adapter.complete(
                LLMRequest(
                    model="gemini-3.5-flash-lite",
                    messages=[LLMMessage(role="user", content="How much is Pro?")],
                )
            )
            assert r1.finish_reason == "tool_calls"
            assert len(r1.tool_calls) == 1
            assert r1.tool_calls[0].thought_signature == "sig-abc-123"

            r2 = await adapter.complete(
                LLMRequest(
                    model="gemini-3.5-flash-lite",
                    messages=[
                        LLMMessage(role="user", content="How much is Pro?"),
                        LLMMessage(role="assistant", content="", tool_calls=r1.tool_calls),
                        LLMMessage(
                            role="tool",
                            tool_call_id=r1.tool_calls[0].id,
                            tool_name="search_kb",
                            content='{"ok": true}',
                        ),
                    ],
                )
            )
            assert r2.content == "Pro is 20,000đ/month."

        model_turns = [c for c in captured_bodies[1]["contents"] if c["role"] == "model"]
        assert len(model_turns) == 1
        assert model_turns[0]["parts"][0]["thoughtSignature"] == "sig-abc-123"
