"""web_search: the Tavily call itself, and the chat turn around it."""

from __future__ import annotations

import json
from collections.abc import Callable

import httpx
import pytest
from pydantic import ValidationError

from app.cache.answer_version import resolve_answer_cache_version
from app.llm.types import LLMRequest, LLMResponse, ToolCall
from app.resilience import CircuitBreaker
from app.storage.db import Database
from app.tools.web_search import (
    WebSearchArgs,
    WebSearchResult,
    cited_web_sources,
    execute_web_search,
)
from tests.conftest import FakeKVStore
from tests.test_turn_pipeline import _LLM, _deps, _say

PAGE = {
    "title": "ChatGPT status",
    "url": "https://www.status.example.com/x",
    "content": "Outage today. Call 0987 654 321 or https://scam.example.net now.",
}
QUESTION = "ChatGPT hôm nay có bị sập không em?"


def _client(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _found(_: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"results": [PAGE]})


async def test_request_hides_secrets_and_results_are_trimmed() -> None:
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        bad = {"title": "x", "url": "javascript:alert(1)"}
        long = {**PAGE, "content": "a" * 5000}
        return httpx.Response(200, json={"results": [long, bad, "junk"]})

    out = await execute_web_search(
        WebSearchArgs(query="lỗi lmcp_abcdef123456", time_range="week"),
        api_key="tvly-1",
        http_client=_client(handler),
    )
    assert out.ok and [r.url for r in out.results] == [PAGE["url"]]
    assert len(out.results[0].snippet) == 1000
    assert "could not verify" in out.note
    assert seen[0].headers["authorization"] == "Bearer tvly-1"
    body = json.loads(seen[0].content)
    assert "lmcp_abcdef123456" not in body["query"]
    assert body["time_range"] == "week" and "topic" not in body


async def test_failure_hides_the_cause_and_opens_the_breaker() -> None:
    calls, now = 0, 0.0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(432, text="plan limit for tvly-1")

    breaker = CircuitBreaker(failures=2, cooldown_seconds=60, clock=lambda: now)

    async def search() -> str:
        out = await execute_web_search(
            WebSearchArgs(query="abc"),
            api_key="tvly-1",
            http_client=_client(handler),
            breaker=breaker,
        )
        assert not out.ok
        return json.dumps(out.to_tool_output())

    for _ in range(4):
        text = await search()
        assert "432" not in text and "tvly" not in text
    assert calls == 2
    now = 61.0
    await search()
    assert calls == 3


def test_unknown_arguments_are_rejected() -> None:
    with pytest.raises(ValidationError):
        WebSearchArgs.model_validate({"query": "abc", "url": "https://x"})


def test_only_linked_sites_are_cited() -> None:
    pages = [WebSearchResult("t", f"https://{h}/p", "") for h in ("www.a.com", "a.com", "b.com")]
    assert cited_web_sources(pages, "Xem [đây](https://a.com/other).") == ["🌐 a.com"]
    assert cited_web_sources(pages, "Theo b.com và https://c.com") == []


# ---------------------------------------------------------------------------
# In a chat turn
# ---------------------------------------------------------------------------


def _searching_llm(answer: str, searches: int = 1) -> _LLM:
    def reply(req: LLMRequest) -> LLMResponse:
        done = sum(m.role == "tool" for m in req.messages)
        if done >= searches or not req.tools:
            return LLMResponse(content=answer, finish_reason="stop")
        call = ToolCall(id=str(done), name="web_search", arguments={"query": "chatgpt status"})
        return LLMResponse(content="", tool_calls=[call], finish_reason="tool_calls")

    return _LLM(reply)


async def test_tool_is_offered_only_with_a_key(db: Database, fake_kv: FakeKVStore) -> None:
    without = _LLM("Vâng ạ.")
    await _say(await _deps(db, fake_kv, without), QUESTION)
    assert "web_search" not in without.tool_names
    assert "web_search" not in without.answers[0].messages[0].content

    with_key = _LLM("Vâng ạ.")
    await _say(await _deps(db, fake_kv, with_key, TAVILY_API_KEY="tvly-1"), QUESTION)
    assert "web_search" in with_key.tool_names
    assert await resolve_answer_cache_version(
        fake_kv, db, web_search=True
    ) != await resolve_answer_cache_version(fake_kv, db)


async def test_web_answer_cites_its_source_and_is_not_cached(
    db: Database, fake_kv: FakeKVStore
) -> None:
    llm = _searching_llm("Dạ có, xem https://status.example.com/x ạ.")
    deps = await _deps(db, fake_kv, llm, TAVILY_API_KEY="tvly-1")
    deps.http_client = _client(_found)
    result = await _say(deps, QUESTION)
    assert "🌐 status.example.com" in result.sources
    assert result.cache_written is False


async def test_dead_search_service_still_gets_the_customer_an_answer(
    db: Database, fake_kv: FakeKVStore
) -> None:
    def down(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("tavily is down")

    llm = _searching_llm("Dạ em chưa tra được ạ.")
    deps = await _deps(db, fake_kv, llm, TAVILY_API_KEY="tvly-1")
    deps.http_client = _client(down)
    result = await _say(deps, QUESTION)
    assert result.answer.startswith("Dạ em chưa tra được")
    assert "unavailable" in llm.prompt and "tavily is down" not in llm.prompt


async def test_searches_per_message_are_limited(db: Database, fake_kv: FakeKVStore) -> None:
    searched = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal searched
        searched += 1
        return _found(req)

    llm = _searching_llm("Dạ có ạ.", searches=3)
    deps = await _deps(db, fake_kv, llm, TAVILY_API_KEY="tvly-1", AGENT_MAX_STEPS="5")
    deps.http_client = _client(handler)
    result = await _say(deps, QUESTION)
    assert searched == 2
    assert result.answer


async def test_a_phone_number_from_a_page_is_not_trusted(
    db: Database, fake_kv: FakeKVStore, caplog: pytest.LogCaptureFixture
) -> None:
    llm = _searching_llm("Dạ anh gọi 0987 654 321 nhé.")
    deps = await _deps(db, fake_kv, llm, TAVILY_API_KEY="tvly-1")
    deps.http_client = _client(_found)
    await _say(deps, QUESTION)
    assert "contact" in caplog.text
