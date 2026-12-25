"""ChatGPT sign-in, the Codex adapter, and what happens to the chat when either one fails."""

from __future__ import annotations

import asyncio
import base64
import json
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from app.llm.fallback_router import FallbackLLMRouter
from app.llm.openai_codex import OpenAICodexAdapter, normalize_codex_model_id
from app.llm.openai_codex_auth import (
    CodexCredentials,
    CodexLoginError,
    CodexReconnectRequired,
    _save_credentials,
    disconnect_codex_account,
    get_codex_access,
    get_codex_connection_status,
    is_codex_connected,
    poll_codex_device_login,
    start_codex_device_login,
)
from app.llm.routing_store import clear_isolate_routing_cache, save_routing_config
from app.llm.routing_types import ModelRouteConfig, ModelRoutingConfigInput
from app.llm.types import LLMMessage, LLMProviderError, LLMRequest, ToolDefinition
from app.main import create_app
from app.storage.db import Database
from tests.conftest import FakeEmbeddingAdapter, FakeKVStore, make_test_config

CONFIG = make_test_config()
ADMIN = {"Authorization": "Bearer super-secret-admin-key"}
HOUR = 3600
Handler = Callable[[httpx.Request], httpx.Response]


def _jwt(claims: dict[str, Any]) -> str:
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"h.{body}.s"


def _access(name: str, expires_in: int = HOUR) -> str:
    return _jwt(
        {
            "name": name,
            "exp": int(time.time()) + expires_in,
            "https://api.openai.com/auth": {"chatgpt_account_id": "acct-1234567890"},
        }
    )


ID_TOKEN = _jwt({"email": "owner@example.com"})


def _tokens(name: str) -> dict[str, str]:
    return {"access_token": _access(name), "refresh_token": f"rt-{name}", "id_token": ID_TOKEN}


async def _connect(db: Database, expires_in: int = HOUR) -> CodexCredentials:
    creds = CodexCredentials(
        access_token=_access("old", expires_in),
        refresh_token="rt-old",
        id_token=ID_TOKEN,
        account_id="acct-1234567890",
        email="owner@example.com",
        expires_at=int(time.time()) + expires_in,
        fedramp=False,
        updated_at="2026-01-01T00:00:00Z",
    )
    await _save_credentials(db, CONFIG, creds, datetime.now(UTC))
    return creds


def _client(handler: Handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _sse(*events: dict[str, Any]) -> httpx.Response:
    text = "".join(f"data: {json.dumps(e)}\n\n" for e in events)
    return httpx.Response(200, text=text, headers={"content-type": "text/event-stream"})


def _answer(text: str = "Xin chào") -> httpx.Response:
    return _sse(
        {"type": "response.output_text.delta", "delta": text},
        {
            "type": "response.completed",
            "response": {
                "model": "gpt-6-luna",
                "status": "completed",
                "usage": {"input_tokens": 10, "output_tokens": 2},
            },
        },
    )


def _request(**kwargs: Any) -> LLMRequest:
    return LLMRequest(
        **{"model": "gpt-6-luna", "messages": [LLMMessage(role="user", content="hi")], **kwargs}
    )


def _adapter(db: Database, handler: Handler) -> OpenAICodexAdapter:
    return OpenAICodexAdapter(db=db, config=CONFIG, http_client=_client(handler))


def test_model_id_loses_the_openai_prefix() -> None:
    assert normalize_codex_model_id(" openai/gpt-6-luna ") == "gpt-6-luna"
    assert normalize_codex_model_id("gpt-6-luna") == "gpt-6-luna"


# ---------------------------------------------------------------------------
# Sign-in
# ---------------------------------------------------------------------------


async def test_device_login_stores_encrypted_tokens(db: Database) -> None:
    approved = False

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/usercode"):
            return httpx.Response(
                200, json={"device_auth_id": "dev-1", "user_code": "ABCD-EFGH", "interval": "3"}
            )
        if req.url.path.endswith("/deviceauth/token"):
            if not approved:
                return httpx.Response(403)
            return httpx.Response(200, json={"authorization_code": "c", "code_verifier": "v"})
        return httpx.Response(200, json=_tokens("new"))

    client = _client(handler)
    login = await start_codex_device_login(http_client=client)
    assert (login.user_code, login.interval) == ("ABCD-EFGH", 3.0)

    async def poll() -> dict[str, Any] | None:
        return await poll_codex_device_login(
            db, CONFIG, device_auth_id="dev-1", user_code="ABCD-EFGH", http_client=client
        )

    assert await poll() is None
    assert not await is_codex_connected(db, CONFIG)
    approved = True
    status = await poll()
    assert status is not None and status["connected"] and status["email"] == "owner@example.com"
    assert "acct-1234567890" not in json.dumps(status)

    rows = str(await db.fetchall("SELECT * FROM kb_meta"))
    for secret in ("rt-new", _tokens("new")["access_token"], "owner@example.com"):
        assert secret not in rows


async def test_network_trouble_while_polling_is_not_an_error(db: Database) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    result = await poll_codex_device_login(
        db, CONFIG, device_auth_id="d", user_code="u", http_client=_client(handler)
    )
    assert result is None


async def test_unreadable_sign_in_counts_as_disconnected(db: Database) -> None:
    await _connect(db)
    other = make_test_config(SECRETS_ENCRYPTION_KEY="another-key-entirely")
    assert await get_codex_connection_status(db, other) == {"connected": False}


async def test_disconnect_deletes_tokens_even_if_revoking_fails(db: Database) -> None:
    await _connect(db)

    def handler(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    await disconnect_codex_account(db, CONFIG, http_client=_client(handler))
    assert await get_codex_connection_status(db, CONFIG) == {"connected": False}


# ---------------------------------------------------------------------------
# Refresh
# ---------------------------------------------------------------------------


async def test_parallel_requests_share_one_refresh(db: Database) -> None:
    await _connect(db, expires_in=-10)
    refreshes = 0

    async def handler(_: httpx.Request) -> httpx.Response:
        nonlocal refreshes
        refreshes += 1
        await asyncio.sleep(0.01)
        return httpx.Response(200, json=_tokens("new"))

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    got = await asyncio.gather(
        *[get_codex_access(db, CONFIG, http_client=client) for _ in range(5)]
    )
    assert refreshes == 1
    assert {c.refresh_token for c in got} == {"rt-new"}


async def test_a_customer_leaving_does_not_lose_the_new_refresh_token(db: Database) -> None:
    await _connect(db, expires_in=-10)
    asked, reply = asyncio.Event(), asyncio.Event()

    async def handler(_: httpx.Request) -> httpx.Response:
        asked.set()
        await reply.wait()
        return httpx.Response(200, json=_tokens("new"))

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    caller = asyncio.create_task(get_codex_access(db, CONFIG, http_client=client))
    await asked.wait()
    caller.cancel()
    with pytest.raises(asyncio.CancelledError):
        await caller
    reply.set()
    assert (await get_codex_access(db, CONFIG, http_client=client)).refresh_token == "rt-new"


async def test_early_refresh_failure_keeps_using_the_valid_token(db: Database) -> None:
    creds = await _connect(db, expires_in=60)
    client = _client(lambda _: httpx.Response(503))
    assert await get_codex_access(db, CONFIG, http_client=client) == creds


async def test_outage_does_not_sign_the_account_out_but_a_refusal_does(db: Database) -> None:
    await _connect(db, expires_in=-10)
    with pytest.raises(CodexLoginError):
        await get_codex_access(db, CONFIG, http_client=_client(lambda _: httpx.Response(503)))
    assert await is_codex_connected(db, CONFIG)
    with pytest.raises(CodexReconnectRequired):
        await get_codex_access(db, CONFIG, http_client=_client(lambda _: httpx.Response(401)))
    assert not await is_codex_connected(db, CONFIG)


# ---------------------------------------------------------------------------
# Adapter
# ---------------------------------------------------------------------------


async def test_request_headers_payload_and_tool_calls(db: Database) -> None:
    await _connect(db)
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        item = {"type": "function_call", "call_id": "c1", "name": "search_kb"}
        return _sse(
            {"type": "response.output_item.added", "output_index": 0, "item": item},
            {
                "type": "response.output_item.done",
                "output_index": 0,
                "item": {**item, "arguments": '{"query":"giá"}'},
            },
            {"type": "response.completed", "response": {"status": "completed"}},
        )

    tool = ToolDefinition(name="search_kb", description="d", parameters={"type": "object"})
    response = await _adapter(db, handler).complete(
        _request(model="openai/gpt-6-luna", tools=[tool], reasoning_effort="auto")
    )
    assert [(c.name, c.arguments) for c in response.tool_calls] == [("search_kb", {"query": "giá"})]
    assert str(seen[0].url) == "https://chatgpt.com/backend-api/codex/responses"
    assert seen[0].headers["chatgpt-account-id"] == "acct-1234567890"
    assert seen[0].headers["originator"] == "codex_cli_rs"
    body = json.loads(seen[0].content)
    assert (body["model"], body["stream"], body["store"]) == ("gpt-6-luna", True, False)
    assert body["reasoning"]["effort"] == "low"


async def test_401_renews_the_sign_in_once(db: Database) -> None:
    old = await _connect(db)
    used: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/oauth/token":
            return httpx.Response(200, json=_tokens("new"))
        used.append(req.headers["authorization"])
        return httpx.Response(401) if old.access_token in used[-1] else _answer()

    assert (await _adapter(db, handler).complete(_request())).content == "Xin chào"
    assert len(used) == 2


@pytest.mark.parametrize(
    "broken",
    [
        _sse({"type": "response.output_text.delta", "delta": "Nửa câu"}),
        httpx.Response(500, text="oops"),
        httpx.Response(401),
    ],
    ids=["cut off", "http 500", "still refused"],
)
async def test_every_failure_is_one_the_router_understands(
    db: Database, broken: httpx.Response
) -> None:
    await _connect(db)

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/oauth/token":
            return httpx.Response(200, json=_tokens("new"))
        return httpx.Response(
            broken.status_code, content=broken.content, headers=dict(broken.headers)
        )

    with pytest.raises(LLMProviderError):
        await _adapter(db, handler).complete(_request())


# ---------------------------------------------------------------------------
# Loose coupling: the next route answers
# ---------------------------------------------------------------------------


async def _routed(db: Database, codex: Handler) -> tuple[str, list[str]]:
    clear_isolate_routing_cache()
    await save_routing_config(
        db,
        ModelRoutingConfigInput(
            routes=[
                ModelRouteConfig(
                    id="codex", label="Codex", provider="openai-codex", model="gpt-6-luna"
                ),
                ModelRouteConfig(
                    id="backup",
                    label="Backup",
                    provider="openai-compatible",
                    baseUrl="https://backup.example.com/v1",
                    model="m",
                    apiKeyEnv="LLM_API_KEY",
                ),
            ]
        ),
    )
    hosts: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        hosts.append(req.url.host)
        if req.url.host == "backup.example.com":
            message = {"role": "assistant", "content": "backup"}
            return httpx.Response(
                200, json={"choices": [{"message": message, "finish_reason": "stop"}]}
            )
        return codex(req)

    router = FallbackLLMRouter(db=db, config=CONFIG, http_client=_client(handler))
    return (await router.complete(_request())).content, hosts


async def test_connected_account_answers(db: Database) -> None:
    await _connect(db)
    assert await _routed(db, lambda _: _answer()) == ("Xin chào", ["chatgpt.com"])


async def test_signed_out_route_is_skipped_without_a_call(db: Database) -> None:
    assert await _routed(db, lambda _: _answer()) == ("backup", ["backup.example.com"])


def _timeout(_: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout("slow")


@pytest.mark.parametrize(
    "codex",
    [
        _timeout,
        lambda _: _sse({"type": "response.failed", "response": {"error": {"message": "busy"}}}),
        lambda _: httpx.Response(500),
        lambda _: httpx.Response(401),
    ],
    ids=["timeout", "failed event", "http 500", "sign-in refused"],
)
async def test_codex_outage_falls_to_the_next_route(db: Database, codex: Handler) -> None:
    await _connect(db)
    answer, _ = await _routed(db, codex)
    assert answer == "backup"


# ---------------------------------------------------------------------------
# Admin API
# ---------------------------------------------------------------------------


async def test_admin_connect_discover_and_disconnect(db: Database) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path.endswith("/usercode"):
            return httpx.Response(200, json={"device_auth_id": "d", "user_code": "U-1"})
        if path.endswith("/deviceauth/token"):
            return httpx.Response(200, json={"authorization_code": "c", "code_verifier": "v"})
        if path.endswith("/models"):
            shown = {"slug": "gpt-6-luna", "visibility": "list"}
            return httpx.Response(
                200, json={"models": [shown, {"slug": "x", "visibility": "hide"}]}
            )
        return httpx.Response(200, json=_tokens("new"))

    app = create_app(
        config=CONFIG,
        db=db,
        kv=FakeKVStore(),
        embeddings=FakeEmbeddingAdapter(8),
        http_client=_client(handler),
        enable_scheduler=False,
    )
    base = "/api/admin/openai-codex"
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t", headers=ADMIN) as c:
        start = (await c.post(f"{base}/device/start")).json()
        assert start["verificationUrl"] == "https://auth.openai.com/codex/device"
        body = {"deviceAuthId": start["deviceAuthId"], "userCode": start["userCode"]}
        polled = (await c.post(f"{base}/device/poll", json=body)).json()
        assert polled["status"] == "connected"
        assert "rt-new" not in json.dumps(polled)
        assert [m["id"] for m in (await c.get(f"{base}/models")).json()["models"]] == ["gpt-6-luna"]

        key = await c.post("/api/admin/access/keys", json={"name": "e", "role": "editor"})
        editor = {"Authorization": f"Bearer {key.json()['token']}"}
        seen = (await c.get(f"{base}/status", headers=editor)).json()
        assert seen["connection"] == {"connected": True}

        assert (await c.post(f"{base}/disconnect")).json() == {"ok": True}
        assert (await c.get("/api/admin/models")).json()["codexConnection"] == {"connected": False}
        assert (await c.get(f"{base}/models")).status_code == 502
