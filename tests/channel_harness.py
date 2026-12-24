"""An app with one made-up channel, so the tests show what a new adapter needs and nothing more."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from app.agent.loop import SupportAgentDeps
from app.channels.base import (
    ChannelAdapter,
    ChannelContext,
    CredentialField,
    InboundMessage,
    WebhookRejected,
    WebhookRequest,
    WebhookResult,
)
from app.channels.registry import ChannelRegistry
from app.channels.worker import ChannelWorker
from app.llm.types import ImageAttachment, LLMRequest, LLMResponse, LLMUsage, ProviderKind, ToolCall
from app.main import create_app
from app.storage.db import Database
from app.storage.vector_store import SQLiteNumpyVectorStore
from tests.conftest import FakeEmbeddingAdapter, FakeKVStore, make_test_config

ADMIN = {"Authorization": "Bearer super-secret-admin-key"}
NOTIFY_URL = "https://notify.example/hook"


class PigeonAdapter(ChannelAdapter):
    """Everything a channel needs. `failures` holds errors for the next sends."""

    type = "pigeon"
    label = "Pigeon Post"
    credential_fields = (CredentialField("ring", "Ring number"),)
    max_text_chars = 400
    reply_notes = "- Write small."

    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []
        self.failures: list[Exception] = []
        self.rings: list[str] = []
        self.on_send: Callable[[], Awaitable[None]] | None = None

    def receive(self, ctx: ChannelContext, request: WebhookRequest) -> WebhookResult:
        if request.method == "GET":
            return WebhookResult(body=request.query.get("challenge", ""))
        if request.headers.get("x-ring") != ctx.credentials["ring"]:
            raise WebhookRejected(401, "Unknown pigeon")
        return WebhookResult(messages=[InboundMessage(**m) for m in request.json()])

    async def send_text(self, ctx: ChannelContext, chat_id: str, text: str) -> None:
        self.rings.append(ctx.credentials["ring"])
        if self.on_send is not None:
            await self.on_send()
        if self.failures:
            raise self.failures.pop(0)
        self.sent.append((chat_id, text))

    async def fetch_image(self, ctx: ChannelContext, ref: str) -> ImageAttachment:
        if ref == "broken":
            raise ValueError("no picture")
        return ImageAttachment(mime_type="image/png", data="AAAA")


class ScriptedLLM:
    kind: ProviderKind = "openai-compatible"

    def __init__(self) -> None:
        self.answer = "Dạ **bản Free** dùng được ngay ạ."
        self.requests: list[LLMRequest] = []
        # Tool calls for the next requests; afterwards the model answers.
        self.tool_calls: list[ToolCall] = []
        self.before: Callable[[], Awaitable[None]] | None = None

    async def complete(self, req: LLMRequest) -> LLMResponse:
        self.requests.append(req)
        if self.before is not None:
            await self.before()
        calls = [self.tool_calls.pop(0)] if self.tool_calls else []
        return LLMResponse(
            content="" if calls else self.answer,
            tool_calls=calls,
            usage=LLMUsage(input_tokens=1, cached_input_tokens=0, output_tokens=1),
            finish_reason="tool_calls" if calls else "stop",
            provider="openai-compatible",
            model="test-model",
        )

    def prompt(self, index: int = -1) -> str:
        return "\n".join(str(m.content) for m in self.requests[index].messages)

    def tools(self, index: int = -1) -> set[str]:
        return {tool.name for tool in self.requests[index].tools or []}


@dataclass
class Harness:
    db: Database
    pigeon: PigeonAdapter = field(default_factory=PigeonAdapter)
    llm: ScriptedLLM = field(default_factory=ScriptedLLM)
    kv: FakeKVStore = field(default_factory=FakeKVStore)
    embeddings: FakeEmbeddingAdapter = field(default_factory=FakeEmbeddingAdapter)
    now: datetime = datetime(2026, 12, 24, 3, tzinfo=UTC)
    config: dict[str, str] = field(default_factory=dict)
    # What owner alerts and other outgoing requests were made.
    http_requests: list[httpx.Request] = field(default_factory=list)
    connection_id: str = ""

    def __post_init__(self) -> None:
        self.vectors = SQLiteNumpyVectorStore(self.db)
        self.app = self.make_app(ChannelRegistry([self.pigeon]))
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="https://bot.example"
        )

    def _respond(self, request: httpx.Request) -> httpx.Response:
        self.http_requests.append(request)
        return httpx.Response(200, json={"ok": True, "result": {}})

    def make_app(self, registry: ChannelRegistry) -> Any:
        http = httpx.AsyncClient(transport=httpx.MockTransport(self._respond))
        app = create_app(
            config=make_test_config(
                **{"NOTIFY_WEBHOOK_URL": NOTIFY_URL, "DAILY_TOKEN_BUDGET": "1000000", **self.config}
            ),
            db=self.db,
            kv=self.kv,
            vector_store=self.vectors,
            embeddings=self.embeddings,
            http_client=http,
            now=lambda: self.now,
            enable_scheduler=False,
            channel_registry=registry,
            agent_deps_factory=lambda c, d, k, v, w: SupportAgentDeps(
                db=d,
                kv=k,
                vector_store=v,
                embeddings=self.embeddings,
                llm=self.llm,
                primary_model="test-model",
                escalation_model="test-model",
                config=c,
                wait_until=w,
                http_client=http,
                now=lambda: self.now,
            ),
        )
        app.state.channel_worker = ChannelWorker(app.state.runtime, registry, sleep=self._no_wait)
        return app

    @staticmethod
    async def _no_wait(_seconds: float) -> None:
        return None

    @property
    def worker(self) -> ChannelWorker:
        return self.app.state.channel_worker

    @property
    def alerts(self) -> list[str]:
        return [r.content.decode() for r in self.http_requests if str(r.url) == NOTIFY_URL]

    async def admin(self, method: str, path: str, body: Any = None, status: int = 200) -> Any:
        res = await self.client.request(method, f"/api/admin/{path}", headers=ADMIN, json=body)
        assert res.status_code == status, res.text
        return res.json()

    async def connect(self, name: str = "Pigeon A", ring: str = "R-1", **body: Any) -> str:
        created = await self.admin(
            "POST",
            "channels",
            {"adapter": "pigeon", "name": name, "credentials": {"ring": ring}, **body},
            201,
        )
        self.connection_id = self.connection_id or created["connection"]["id"]
        return created["connection"]["id"]

    async def post(
        self, *messages: dict[str, Any], ring: str = "R-1", connection_id: str | None = None
    ) -> httpx.Response:
        return await self.client.post(
            f"/api/channels/{connection_id or self.connection_id}/webhook",
            headers={"X-Ring": ring},
            json=[
                {"chat_id": "c1", "user_id": "u1", "display_name": "Trần Đức", **m}
                for m in messages
            ],
        )

    async def say(self, message_id: str, text: str | None = None, **extra: Any) -> None:
        """One second passes, the customer writes, and the bot answers."""
        self.now += timedelta(seconds=1)
        res = await self.post({"message_id": message_id, "text": text, **extra})
        assert res.status_code == 200, res.text
        await self.worker.drain()

    async def conversations(self, **query: str) -> list[dict[str, Any]]:
        params = "&".join(f"{k}={v}" for k, v in {"status": "all", **query}.items())
        return (await self.admin("GET", f"conversations?{params}"))["conversations"]

    async def transcript(self, chat_id: str = "c1") -> list[tuple[str, str]]:
        rows = await self.db.fetchall(
            """SELECT role, content FROM conversation_messages
               WHERE session_id = ? ORDER BY rowid""",
            (f"{self.connection_id}:{chat_id}",),
        )
        return [(row["role"], row["content"]) for row in rows]
