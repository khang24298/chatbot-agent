"""Reasoning effort: what each provider is sent, and answering when it is refused."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from app.llm.gemini import GeminiAdapter
from app.llm.openai_compatible import OpenAICompatibleAdapter
from app.llm.reasoning import gemini_thinking, nemotron_reasoning, openai_effort
from app.llm.routing_types import ModelRouteConfig
from app.llm.types import LLMMessage, LLMProviderError, LLMRequest, ToolDefinition
from tests.conftest import make_test_config

TOOL = ToolDefinition(name="t", description="d", parameters={"type": "object"})
OK = {"choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}]}


async def _chat(
    model: str,
    base_url: str,
    replies: list[httpx.Response] | None = None,
    calls: int = 1,
    **request: Any,
) -> list[dict[str, Any]]:
    """Payloads sent by `calls` completions; `replies` are used up first, then success."""
    sent: list[dict[str, Any]] = []
    queue = list(replies or [])

    def handler(req: httpx.Request) -> httpx.Response:
        sent.append(json.loads(req.content))
        return queue.pop(0) if queue else httpx.Response(200, json=OK)

    adapter = OpenAICompatibleAdapter(
        kind="openai-compatible",
        base_url=base_url,
        api_key="k",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    for _ in range(calls):
        await adapter.complete(
            LLMRequest(
                model=model,
                messages=[LLMMessage(role="user", content="hi")],
                max_tokens=100,
                temperature=0.3,
                **request,
            )
        )
    return sent


@pytest.mark.parametrize(
    ("wire_api", "has_tools", "expected"),
    [("responses", True, "low"), ("chat", True, "none"), ("chat", False, "low")],
)
def test_luna_reasons_with_tools_only_on_responses(
    wire_api: Any, has_tools: bool, expected: str
) -> None:
    effort = openai_effort("openai/gpt-6-luna", "auto", wire_api=wire_api, has_tools=has_tools)
    assert effort == expected


def test_effort_stays_within_what_the_model_accepts() -> None:
    def effort(model: str, setting: Any, suggested: Any = None) -> str | None:
        return openai_effort(
            model, setting, wire_api="responses", has_tools=True, suggested=suggested
        )

    assert effort("gpt-5.1", "max") == "high"
    assert effort("gpt-6-luna", "default") is None
    assert effort("gpt-6-luna", "auto", "medium") == "medium"
    assert effort("gpt-6-luna", "auto", "none") == "low"
    assert effort("gpt-6-luna", "high", "minimal") == "high"
    assert effort("gpt-4o", "auto", "medium") is None


async def test_openai_reasoning_drops_temperature_and_leaves_room() -> None:
    [body] = await _chat("gpt-5.4-mini", "https://api.openai.com/v1")
    assert "temperature" not in body
    assert body["reasoning_effort"] == "low"
    assert body["max_completion_tokens"] == 100 + 1024


async def test_unknown_server_gets_only_what_the_operator_set() -> None:
    [auto] = await _chat("llama", "https://proxy.example.com/v1", suggested_effort="medium")
    assert "reasoning_effort" not in auto and auto["temperature"] == 0.3
    [high] = await _chat("llama", "https://proxy.example.com/v1", reasoning_effort="high")
    assert high["reasoning_effort"] == "high"


def test_nemotron_and_gemini_fields() -> None:
    nemotron = nemotron_reasoning("nvidia/nemotron-3.5-super-vl", "none")
    assert nemotron is not None
    assert nemotron.fields == {"chat_template_kwargs": {"enable_thinking": False}}
    assert nemotron_reasoning("meta/llama", "high") is None

    budget = gemini_thinking("gemini-2.5-flash", "none")
    level = gemini_thinking("models/gemini-3.5-flash", "auto")
    pro = gemini_thinking("gemini-2.5-pro", "none")
    assert budget is not None and budget.fields == {"thinkingBudget": 0}
    assert level is not None and level.fields == {"thinkingLevel": "low"}
    assert pro is not None and pro.effort == "minimal"
    assert gemini_thinking("gemini-2.0-flash", "auto") is None


async def test_gemini_sends_thinking_config() -> None:
    sent: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        sent.append(json.loads(req.content))
        content = {"role": "model", "parts": [{"text": "ok"}]}
        return httpx.Response(
            200, json={"candidates": [{"content": content, "finishReason": "STOP"}]}
        )

    adapter = GeminiAdapter(
        api_key="k", http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    await adapter.complete(
        LLMRequest(
            model="gemini-3.5-flash",
            messages=[LLMMessage(role="user", content="hi")],
            max_tokens=100,
        )
    )
    generation = sent[0]["generationConfig"]
    assert generation["thinkingConfig"] == {"thinkingLevel": "low"}
    assert generation["maxOutputTokens"] == 100 + 1024


async def test_refused_effort_is_retried_without_it_and_remembered() -> None:
    refusal = httpx.Response(400, json={"error": {"message": "Unknown field reasoning_effort"}})
    sent = await _chat(
        "llama", "https://proxy.example.com/v1", [refusal], calls=2, reasoning_effort="high"
    )
    assert ["reasoning_effort" in body for body in sent] == [True, False, False]


async def test_other_bad_requests_are_not_retried() -> None:
    refusal = httpx.Response(400, json={"error": {"message": "context too long"}})
    with pytest.raises(LLMProviderError):
        await _chat("llama", "https://proxy.example.com/v1", [refusal], reasoning_effort="high")


def test_configuration() -> None:
    assert make_test_config(LLM_REASONING_EFFORT="high").llm_reasoning_effort == "high"
    assert make_test_config(LLM_REASONING_EFFORT="hgih").llm_reasoning_effort in (None, "auto")
    route = ModelRouteConfig(
        id="luna", label="A", provider="openai", model="gpt-6-luna", reasoningEffort="medium"
    )
    assert route.to_api_dict()["reasoningEffort"] == "medium"
