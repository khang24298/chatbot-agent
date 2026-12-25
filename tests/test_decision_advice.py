"""What a decision model adds to a chat turn, and the turn without it."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx

from app.agent.loop import SupportAgentDeps
from app.decision.router import DECISION_BREAKER, DecisionRouter, save_decision_config
from app.storage.db import Database
from tests.conftest import FakeKVStore
from tests.test_turn_pipeline import _LLM, _deps, _say

QUESTION = "Cài mãi không được, bực quá shop ơi"


def _choice(value: str, prob: float = 0.9) -> dict[str, Any]:
    return {"choice": value, "probabilities": {value: prob}}


def _advice(**overrides: Any) -> httpx.Response:
    answers = {
        "tier": _choice("standard_consult"),
        "sales_stage": _choice("browsing"),
        "tone": _choice("empathetic"),
        "depth": _choice("deep"),
        "web_search": {"noul": 0.9},
        **overrides,
    }
    return httpx.Response(200, json={"answers": answers})


async def _with_jev(
    db: Database,
    kv: FakeKVStore,
    llm: _LLM,
    handler: Callable[[httpx.Request], httpx.Response],
) -> SupportAgentDeps:
    deps = await _deps(
        db, kv, llm, TAVILY_API_KEY="tvly-1", TYPESAFE_API_KEY="ts-1", OPENROUTER_API_KEY="or-1"
    )
    await save_decision_config(db, {"provider": "typesafe-jev", "apiKeyEnv": "TYPESAFE_API_KEY"})
    deps.decision_router = DecisionRouter(
        db=db,
        config=deps.config,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        breaker=DECISION_BREAKER,
    )
    return deps


async def test_advice_sets_tone_effort_and_search_hint(db: Database, fake_kv: FakeKVStore) -> None:
    asked: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        asked.append(json.loads(req.content))
        return _advice()

    llm = _LLM("Dạ em xin lỗi anh ạ.")
    result = await _say(await _with_jev(db, fake_kv, llm, handler), QUESTION)
    assert {"tone", "depth", "web_search"} <= {q["id"] for q in asked[0]["questions"]}
    assert "Our own product: " in asked[0]["state"]
    assert "ghi nhận cảm xúc" in llm.prompt
    assert "<tool_hint>" in llm.prompt and "gọi web_search trước" in llm.prompt
    assert llm.answers[0].suggested_effort == "medium"
    assert result.decision is not None and result.decision.tone == "empathetic"


async def test_unsure_or_unknown_advice_changes_nothing(db: Database, fake_kv: FakeKVStore) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return _advice(
            tone=_choice("empathetic", 0.3), depth=_choice("bottomless"), web_search={"noul": 0.4}
        )

    llm = _LLM("Vâng ạ.")
    await _say(await _with_jev(db, fake_kv, llm, handler), QUESTION)
    assert "ghi nhận cảm xúc" not in llm.prompt and "<tool_hint>" not in llm.prompt
    assert llm.answers[0].suggested_effort is None


async def test_dead_decision_model_never_stops_the_chat(db: Database, fake_kv: FakeKVStore) -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ConnectError("jev is down")

    llm = _LLM("Vâng ạ.")
    deps = await _with_jev(db, fake_kv, llm, handler)
    for i in range(5):
        result = await _say(deps, f"{QUESTION} lần {i}")
        assert result.answer and result.decision is not None
        assert result.decision.fallback_to_default
    # After three failures in a row customers no longer wait for it.
    assert calls == 3
    # Saving the settings gives it another chance at once.
    await save_decision_config(db, {"provider": "typesafe-jev", "apiKeyEnv": "TYPESAFE_API_KEY"})
    await _say(deps, f"{QUESTION} nữa")
    assert calls == 4


async def test_everything_optional_down_at_once(
    db: Database, fake_kv: FakeKVStore, monkeypatch: Any
) -> None:
    async def _broken_vault(*_: object, **__: object) -> None:
        raise RuntimeError("vault unreadable")

    monkeypatch.setattr("app.tools.web_search.load_vault_key_map", _broken_vault)
    monkeypatch.setattr("app.decision.router.load_vault_key_map", _broken_vault)
    llm = _LLM("Vâng ạ.")
    deps = await _with_jev(db, fake_kv, llm, lambda _: httpx.Response(500))
    assert (await _say(deps, QUESTION)).answer
