"""Channels: a new adapter needs no other change, and customers get each answer exactly once."""

from __future__ import annotations

import asyncio
import json
import sys
from dataclasses import asdict
from datetime import timedelta
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest

from app.agent.loop import build_fallback_answer
from app.agent.prompt import OFFICIAL_TELEGRAM_HANDLE
from app.channels.adapters.zalo_bot import ZaloBotAdapter
from app.channels.base import (
    ChannelContext,
    ChannelSendError,
    InboundMessage,
    WebhookRejected,
    WebhookRequest,
)
from app.channels.registry import ChannelRegistry, discover_adapters
from app.channels.store import session_id_for
from app.channels.text import split_message, to_plain_text
from app.channels.worker import (
    _NOTICES,
    LEASE_MS,
    PHOTO_NOTE,
    UNREADABLE_NOTE,
    UNSEEN_PHOTO_NOTE,
)
from app.security.redact import redact_secrets
from app.storage.db import Database
from tests.channel_harness import ADMIN, Harness, PigeonAdapter

# As a channel without settings of its own sends them.
VI = type(_NOTICES["vi"])(
    **{
        name: text.format(
            bot="em",
            user="anh/chị",
            User="Anh/chị",
            contact=f"Telegram {OFFICIAL_TELEGRAM_HANDLE}",
            when="{when}",
        )
        for name, text in asdict(_NOTICES["vi"]).items()
    }
)
PLAIN = "Dạ bản Free dùng được ngay ạ."
REFUSED = ChannelSendError("pigeon refused", refused=True)
TEMPORARY = ChannelSendError("pigeon is tired", temporary=True)


@pytest.fixture
async def h(db: Database) -> Harness:
    harness = Harness(db)
    await harness.connect()
    return harness


class TestAdapters:
    def test_zalo_is_found(self) -> None:
        assert [a.type for a in discover_adapters().all()] == ["zalo-bot"]

    def test_a_broken_adapter_does_not_affect_the_others(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        package = tmp_path / "some_adapters"
        package.mkdir()
        (package / "__init__.py").write_text("")
        (package / "broken.py").write_text("import a_library_nobody_installed")
        (package / "good.py").write_text(
            "from tests.channel_harness import PigeonAdapter as Base\n"
            "class Good(Base):\n    type = 'good'\n"
        )
        monkeypatch.syspath_prepend(str(tmp_path))
        try:
            module: ModuleType = __import__("some_adapters")
            assert [a.type for a in discover_adapters(module).all()] == ["good"]
        finally:
            for name in [n for n in sys.modules if n.startswith("some_adapters")]:
                del sys.modules[name]

    def test_two_adapters_cannot_share_a_type(self) -> None:
        with pytest.raises(ValueError):
            ChannelRegistry([PigeonAdapter(), PigeonAdapter()])

    async def test_a_failing_channel_does_not_stop_another(self, h: Harness) -> None:
        other = await h.connect("Pigeon B", ring="R-2")
        h.pigeon.failures = [RuntimeError("bug in the adapter")]
        await h.say("m1", "Bản Free có gì?")
        await h.post(
            {"message_id": "m1", "text": "Bản Free có gì?"}, ring="R-2", connection_id=other
        )
        await h.worker.drain()
        assert h.pigeon.rings == ["R-1", "R-2"]
        assert len(h.pigeon.sent) == 1


class TestWebhook:
    async def test_handshake_wrong_secret_and_unknown_or_disabled_channel(self, h: Harness) -> None:
        url = f"/api/channels/{h.connection_id}/webhook"
        assert (await h.client.get(f"{url}?challenge=42")).text == "42"
        assert (await h.post({"message_id": "m1"}, ring="stolen")).status_code == 401
        assert (await h.post(connection_id="website")).status_code == 404
        assert (await h.post(connection_id="nope")).status_code == 404
        await h.admin("PUT", f"channels/{h.connection_id}", {"name": "A", "enabled": False})
        assert (await h.post({"message_id": "m1"})).status_code == 503
        assert await h.db.fetchall("SELECT * FROM channel_inbox") == []

    async def test_keys_are_hidden_before_anything_is_stored(self, h: Harness) -> None:
        await h.post({"message_id": "m1", "text": "https://a.vn/mcp?key=abc123XYZ lỗi 401"})
        assert "abc123XYZ" not in str(await h.db.fetchall("SELECT * FROM channel_inbox"))
        await h.worker.drain()
        assert "abc123XYZ" not in h.llm.prompt()
        assert (await h.transcript())[0][1] == "https://a.vn/mcp?key=[đã ẩn] lỗi 401"

    async def test_an_oversized_body_is_refused(self, h: Harness) -> None:
        assert (await h.post({"message_id": "m1", "text": "x" * 1_100_000})).status_code == 413


class TestAnswering:
    async def test_plain_text_one_disclosure_and_history(self, h: Harness) -> None:
        await h.say("m1", "Bản Free có gì?")
        await h.say("m2", "Cài thế nào?")
        assert h.pigeon.sent == [("c1", f"{VI.disclosure}\n\n{PLAIN}"), ("c1", PLAIN)]
        assert "Bản Free có gì?" in h.llm.prompt()

    async def test_messages_older_than_a_day_are_not_context(self, h: Harness) -> None:
        await h.say("m1", "Bản Free có gì?")
        h.now += timedelta(hours=25)
        await h.say("m2", "Cài thế nào?")
        assert "Bản Free có gì?" not in h.llm.prompt()

    async def test_the_same_message_is_answered_once(self, h: Harness) -> None:
        await h.say("m1", "Bản Free có gì?")
        await h.say("m1", "Bản Free có gì?")
        assert len(h.pigeon.sent) == 1

    async def test_pictures(self, h: Harness) -> None:
        await h.say("m1", "Lỗi gì đây?", images=["shot"])
        assert h.llm.requests[-1].messages[-1].images
        assert await h.transcript() == [
            ("user", f"Lỗi gì đây?\n{PHOTO_NOTE}"),
            ("assistant", h.llm.answer),
        ]
        asked = len(h.llm.requests)
        await h.say("m2", images=["broken"])
        assert h.pigeon.sent[-1][1] == VI.photo_failed
        await h.say("m3")
        assert h.pigeon.sent[-1][1] == VI.unreadable
        assert len(h.llm.requests) == asked
        assert [c for r, c in await h.transcript() if r == "user"][1:] == [
            UNSEEN_PHOTO_NOTE,
            UNREADABLE_NOTE,
        ]
        await h.say("m4", "Ảnh này ạ", images=["broken"])
        assert UNSEEN_PHOTO_NOTE in h.llm.prompt()

    async def test_a_very_long_message_says_it_was_cut(self, h: Harness) -> None:
        await h.say("m1", "a " * 1900 + "CUỐI")
        assert "CUỐI" in h.llm.prompt()
        assert VI.shortened not in h.pigeon.sent[-1][1]
        await h.say("m2", "b " * 2100)
        assert h.pigeon.sent[-1][1].endswith(VI.shortened)

    async def test_own_disclosure_text(self, h: Harness) -> None:
        await h.admin(
            "PUT", f"channels/{h.connection_id}", {"name": "A", "disclosure": "Em là bot."}
        )
        await h.say("m1", "Bản Free có gì?")
        assert h.pigeon.sent == [("c1", f"Em là bot.\n\n{PLAIN}")]

    async def test_one_chat_in_order_others_not_held_up(self, h: Harness) -> None:
        gate = asyncio.Event()

        async def slow_first() -> None:
            if len(h.llm.requests) == 1:
                await gate.wait()

        h.llm.before = slow_first
        await h.post({"message_id": "m1", "text": "một"}, {"message_id": "m2", "text": "hai"})
        await h.post({"message_id": "m3", "text": "ba", "chat_id": "c2"})
        drain = asyncio.create_task(h.worker.drain())
        while not h.pigeon.sent:
            await asyncio.sleep(0.001)
        assert [chat for chat, _ in h.pigeon.sent] == ["c2"]
        gate.set()
        await drain
        assert [c for r, c in await h.transcript() if r == "user"] == ["một", "hai"]


class TestLimits:
    async def test_customer_is_told_once_and_a_phone_number_is_reported(self, db: Database) -> None:
        h = Harness(db, config={"RATE_LIMIT_PER_10_MIN": "1"})
        await h.connect()
        await h.say("m1", "Bản Free có gì?")
        await h.say("m2", "Gọi em số 0912345678")
        await h.say("m3", "Alo?")
        assert [t for _, t in h.pigeon.sent[1:]] == [VI.over_limit.format(when=VI.after_minutes)]
        assert ("user", "Alo?") in await h.transcript()
        assert len(h.alerts) == 1 and "0912345678" in h.alerts[0] and "Trần Đức" in h.alerts[0]

    async def test_a_lost_counter_does_not_cost_an_answer(
        self, h: Harness, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def broken(**_: Any) -> None:
            raise RuntimeError("kv is down")

        monkeypatch.setattr("app.channels.worker.check_rate_limit", broken)
        await h.say("m1", "Bản Free có gì?")
        assert len(h.pigeon.sent) == 1


class TestFailures:
    @pytest.fixture
    def broken_agent(self, monkeypatch: pytest.MonkeyPatch) -> list[int]:
        import app.channels.worker as worker

        left, real = [99], worker.run_support_agent

        async def flaky(*args: Any) -> Any:
            if left[0] > 0:
                left[0] -= 1
                raise RuntimeError("agent crashed")
            return await real(*args)

        monkeypatch.setattr(worker, "run_support_agent", flaky)
        return left

    async def test_tries_again_while_nothing_was_sent(
        self, h: Harness, broken_agent: list[int]
    ) -> None:
        broken_agent[0] = 1
        await h.say("m1", "Bản Free có gì?")
        assert h.pigeon.sent == [] and await h.transcript() == []
        h.now += timedelta(seconds=11)
        await h.worker.drain()
        assert len(h.pigeon.sent) == 1 and len(await h.transcript()) == 2

    async def test_fallback_reply_after_the_third_try(
        self, h: Harness, broken_agent: list[int]
    ) -> None:
        await h.say("m1", "Bản Free có gì?")
        for _ in range(4):
            h.now += timedelta(seconds=11)
            await h.worker.drain()
        assert h.pigeon.sent == [("c1", f"{VI.disclosure}\n\n{build_fallback_answer('vi')}")]
        assert broken_agent[0] == 96
        [conversation] = await h.conversations(status="flagged")
        assert conversation["messageCount"] == 1

    async def test_a_message_survives_a_restart(self, h: Harness) -> None:
        async def never() -> None:
            await asyncio.Event().wait()

        h.llm.before = never
        await h.post({"message_id": "m1", "text": "Bản Free có gì?"})
        h.worker.start()
        while not h.llm.requests:
            await asyncio.sleep(0.001)
        await h.worker.stop()
        [row] = await h.db.fetchall("SELECT status, runs FROM channel_inbox")
        assert row == {"status": "waiting", "runs": 0}

        h.llm.before = None
        h.app = h.make_app(ChannelRegistry([h.pigeon]))
        await h.worker.drain()
        assert len(h.pigeon.sent) == 1

    async def test_a_killed_run_is_picked_up_when_its_lease_ends(self, h: Harness) -> None:
        await h.post({"message_id": "m1", "text": "Bản Free có gì?"})
        await h.db.execute(
            "UPDATE channel_inbox SET status = 'processing', runs = 1, lease_until = ?",
            (int(h.now.timestamp() * 1000) + LEASE_MS,),
            commit=True,
        )
        await h.worker.drain()
        assert h.pigeon.sent == []
        h.now += timedelta(milliseconds=LEASE_MS + 1)
        await h.worker.drain()
        assert len(h.pigeon.sent) == 1

    async def test_a_reply_cut_off_while_sending_is_flagged_not_repeated(self, h: Harness) -> None:
        await h.post({"message_id": "m1", "text": "Bản Free có gì?"})
        await h.db.execute(
            "UPDATE channel_inbox SET status = 'sending', runs = 1, lease_until = 1", commit=True
        )
        await h.worker.drain()
        await h.worker._clean_up()
        assert h.pigeon.sent == []
        [conversation] = await h.conversations(status="flagged")
        assert conversation["lastUserMessage"] == "Bản Free có gì?"

    async def test_shutdown_lets_a_reply_that_is_going_out_finish(self, h: Harness) -> None:
        sending = asyncio.Event()

        async def slow() -> None:
            sending.set()
            await asyncio.sleep(0.05)

        h.pigeon.on_send = slow
        await h.post({"message_id": "m1", "text": "Bản Free có gì?"})
        h.worker.start()
        await sending.wait()
        await h.worker.stop()
        assert len(h.pigeon.sent) == 1 and len(await h.transcript()) == 2


class TestDelivery:
    async def test_sends_again_after_a_temporary_refusal(self, h: Harness) -> None:
        h.pigeon.failures = [TEMPORARY, TEMPORARY]
        await h.say("m1", "Bản Free có gì?")
        assert len(h.pigeon.sent) == 1
        assert await h.conversations(status="flagged") == []

    async def test_a_refused_answer_is_not_logged_and_disclosure_comes_later(
        self, h: Harness
    ) -> None:
        h.pigeon.failures = [REFUSED]
        await h.say("m1", "Bản Free có gì?")
        assert await h.transcript() == [("user", "Bản Free có gì?")]
        [conversation] = await h.conversations(status="flagged")
        assert "pigeon refused" in conversation["flagReason"]
        channels = (await h.admin("GET", "channels"))["connections"]
        assert channels[1]["lastError"] == "pigeon refused"

        await h.say("m2", "Alo?")
        assert h.pigeon.sent[-1][1].startswith(VI.disclosure)
        # Some models refuse two customer turns in a row.
        roles = [m.role for m in h.llm.requests[-1].messages if m.role != "system"]
        assert all(a != b for a, b in zip(roles, roles[1:], strict=False))
        assert (await h.admin("GET", "channels"))["connections"][1]["lastError"] is None

    async def test_flags_the_chat_when_every_model_fails(self, h: Harness) -> None:
        async def down() -> None:
            raise ConnectionError("model is down")

        h.llm.before = down
        await h.say("m1", "Bản Free có gì?")
        assert build_fallback_answer("vi") in h.pigeon.sent[-1][1]
        [conversation] = await h.conversations(status="flagged")
        assert "model" in conversation["flagReason"]

    async def test_an_unclear_send_is_not_repeated(self, h: Harness) -> None:
        h.pigeon.failures = [TimeoutError("https://pigeon.example/R-1/send")]
        await h.say("m1", "Bản Free có gì?")
        assert h.pigeon.rings == ["R-1"]
        assert len(await h.transcript()) == 2
        [conversation] = await h.conversations(status="flagged")
        assert "R-1" not in conversation["flagReason"]

    async def test_used_up_quota_stops_the_model_and_alerts_once_a_month(self, h: Harness) -> None:
        quota = ChannelSendError("no more pigeons", quota_exceeded=True)
        h.pigeon.failures = [quota]
        await h.say("m1", "Bản Free có gì?")
        await h.say("m2", "Alo?")
        assert len(h.llm.requests) == 1 and len(h.alerts) == 1
        assert json.loads(h.alerts[0])["event"] == "channel.quota_exceeded"
        assert ("user", "Alo?") in await h.transcript()

        h.now += timedelta(hours=7)
        h.pigeon.failures = [quota]
        await h.say("m3", "Còn đó không?")
        assert len(h.alerts) == 1
        h.now += timedelta(hours=7)
        await h.say("m4", "Alo nữa?")
        assert len(h.pigeon.sent) == 1

    async def test_a_disabled_or_unreadable_channel_keeps_the_message(self, h: Harness) -> None:
        await h.post({"message_id": "m1", "text": "Bản Free có gì?"})
        await h.db.execute(
            "UPDATE channel_connections SET enabled = 0 WHERE adapter = 'pigeon'", commit=True
        )
        await h.worker.drain()
        assert h.llm.requests == [] and h.pigeon.sent == []
        assert len(await h.conversations(status="flagged")) == 1


class TestConversations:
    async def test_customer_names_filter_and_search(self, h: Harness) -> None:
        other = await h.connect("Pigeon B", ring="R-2")
        await h.say("m1", "Bản Free có gì?")
        await h.post(
            {"message_id": "m1", "text": "Hi", "chat_id": "c/2 é", "display_name": "Lan"},
            ring="R-2",
            connection_id=other,
        )
        await h.worker.drain()

        listing = await h.admin("GET", "conversations?status=all")
        assert {c["customerName"] for c in listing["conversations"]} == {"Trần Đức", "Lan"}
        names = {k["name"]: k["total"] for k in listing["connections"]}
        assert names == {"Website": 0, "Pigeon A": 1, "Pigeon B": 1}

        [found] = await h.conversations(connection=other)
        assert (found["customerName"], found["channel"]) == ("Lan", "pigeon")
        [found] = await h.conversations(q="tran%20duc")
        assert found["customerName"] == "Trần Đức"
        assert await h.conversations(q="tran", connection=other) == []

        # A chat ID with odd characters still has a working page.
        path = httpx.URL(f"https://x/{session_id_for(other, 'c/2 é')}").raw_path.decode()[1:]
        detail = await h.admin("GET", f"conversations/{path}")
        assert detail["conversation"]["customerName"] == "Lan"

    async def test_a_new_message_reopens_and_deleting_the_channel_keeps_chats(
        self, h: Harness
    ) -> None:
        await h.say("m1", "Bản Free có gì?")
        [c] = await h.conversations()
        await h.admin("PATCH", f"conversations/{c['sessionId']}", {"status": "resolved"})
        await h.say("m2", "Alo?", display_name=None)
        [c] = await h.conversations(status="open")
        assert c["customerName"] == "Trần Đức"

        await h.admin("DELETE", f"channels/{h.connection_id}")
        listing = await h.admin("GET", "conversations?status=all")
        assert len(listing["conversations"]) == 1
        assert any("đã xóa" in k["name"] for k in listing["connections"])


class TestConnections:
    async def test_tokens_are_encrypted_and_never_returned(self, db: Database) -> None:
        h = Harness(db)
        ring = "R-very-secret-ring-number"
        await h.connect(ring=ring)
        res = await h.client.get("/api/admin/channels", headers=ADMIN)
        stored = str(await db.fetchall("SELECT * FROM channel_connections"))
        assert ring not in res.text and ring not in stored
        # Saving without the token keeps it.
        saved = await h.admin("PUT", f"channels/{h.connection_id}", {"name": "Renamed"})
        assert ring not in str(saved) and saved["connection"]["name"] == "Renamed"
        assert (await h.post({"message_id": "m1", "text": "a"}, ring=ring)).status_code == 200

    async def test_invalid_input(self, h: Harness) -> None:
        base = {"adapter": "pigeon", "name": "x", "credentials": {"ring": "R"}}
        for change in (
            {"adapter": "fax"},
            {"credentials": {}},
            {"credentials": {"ring": "R", "color": "blue"}},
            {"agentId": "nobody"},
            {"name": " "},
        ):
            await h.admin("POST", "channels", {**base, **change}, 400)
        bad = {**base, "credentials": {"ring": {"secret": "hunter2"}}}
        assert "hunter2" not in str(await h.admin("POST", "channels", bad, 400))
        await h.admin("DELETE", "channels/website", status=400)
        await h.admin("PUT", "channels/nope", {"name": "x"}, 404)


def _zalo_ctx(handler: Any) -> ChannelContext:
    return ChannelContext(
        connection_id="zalo-bot-1",
        credentials={"bot_token": "123:secret-token"},
        webhook_secret="webhook-secret-value",
        http=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )


def _event(**message: Any) -> dict[str, Any]:
    return {
        "event_name": "message.text.received",
        "message": {
            "message_id": "m1",
            "from": {"id": "u1", "display_name": "Ted", "is_bot": False},
            "chat": {"id": "c1", "chat_type": "PRIVATE"},
            **message,
        },
    }


class TestZaloBot:
    zalo = ZaloBotAdapter()

    def _receive(self, body: Any, secret: str = "webhook-secret-value") -> list[InboundMessage]:
        request = WebhookRequest(
            method="POST",
            headers={"x-bot-api-secret-token": secret},
            query={},
            body=json.dumps(body).encode(),
        )
        return self.zalo.receive(_zalo_ctx(lambda _: httpx.Response(500)), request).messages

    def test_reads_events(self) -> None:
        with pytest.raises(WebhookRejected) as rejected:
            self._receive(_event(text="hi"), secret="wrong")
        assert rejected.value.status == 403

        expected = InboundMessage("m1", "c1", "u1", display_name="Ted", text="Chào shop")
        assert self._receive(_event(text="Chào shop")) == [expected]
        assert self._receive({"ok": True, "result": _event(text="Chào shop")}) == [expected]
        for ignored in (
            _event(text="hi", chat={"id": "g1", "chat_type": "GROUP"}),
            _event(text="hi", **{"from": {"id": "b", "is_bot": True}}),
            {"event_name": "follow"},
            [],
            None,
        ):
            assert self._receive(ignored) == []

    def test_reads_captions_links_and_pictures(self) -> None:
        [photo] = self._receive(_event(photo_url="https://p.example/a.jpg", caption="Lỗi này"))
        assert (photo.text, photo.images) == ("Lỗi này", ("https://p.example/a.jpg",))
        [link] = self._receive(_event(text="Xem", link_url="https://a.vn"))
        assert link.text == "Xem\nhttps://a.vn"
        [link] = self._receive(_event(text="Xem https://a.vn", link_url="https://a.vn"))
        assert link.text == "Xem https://a.vn"
        [sticker] = self._receive(_event())
        assert (sticker.text, sticker.images) == (None, ())

    @pytest.mark.parametrize(
        ("response", "refused", "temporary", "quota"),
        [
            ({"ok": False, "error_code": 403, "description": "busy"}, True, True, False),
            ({"ok": False, "error_code": 429, "description": "quota"}, True, False, True),
            ({"ok": False, "error_code": 400, "description": "bad"}, True, False, False),
            (httpx.Response(502, text="<html>"), False, False, False),
            (httpx.ReadTimeout("https://x/bot123:secret-token/"), False, False, False),
        ],
    )
    async def test_send_errors(
        self, response: Any, refused: bool, temporary: bool, quota: bool
    ) -> None:
        def handler(_: httpx.Request) -> httpx.Response:
            if isinstance(response, Exception):
                raise response
            if isinstance(response, dict):
                return httpx.Response(200, json=response)
            return response

        with pytest.raises(ChannelSendError) as caught:
            await self.zalo.send_text(_zalo_ctx(handler), "c1", "hi")
        error = caught.value
        assert (error.refused, error.temporary, error.quota_exceeded) == (refused, temporary, quota)
        assert "secret-token" not in str(error)

    async def test_connects_through_the_admin_api(self, db: Database) -> None:
        h = Harness(db)
        h.app = h.make_app(ChannelRegistry([self.zalo]))
        h.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=h.app), base_url="https://bot.example"
        )
        created = await h.admin(
            "POST",
            "channels",
            {"adapter": "zalo-bot", "name": "Zalo", "credentials": {"bot_token": "1:tok"}},
            201,
        )
        cid = created["connection"]["id"]
        await h.admin("POST", f"channels/{cid}/connect", {"publicUrl": "http://localhost"}, 400)
        connected = await h.admin(
            "POST", f"channels/{cid}/connect", {"publicUrl": "https://bot.example/admin"}
        )
        assert connected["connection"]["webhookConnectedAt"]
        [request] = h.http_requests
        assert request.url.path == "/bot1:tok/setWebhook"
        body = json.loads(request.content)
        assert body["url"] == f"https://bot.example/api/channels/{cid}/webhook"

        # Zalo now sends that secret with every event.
        event = await h.client.post(
            f"/api/channels/{cid}/webhook",
            headers={"X-Bot-Api-Secret-Token": body["secret_token"]},
            json=_event(text="Bản Free có gì?"),
        )
        assert event.status_code == 200
        await h.worker.drain()
        sent = json.loads(h.http_requests[-1].content)
        assert sent["chat_id"] == "c1"
        assert sent["parse_mode"] == "markdown"
        assert sent["text"].endswith("Dạ **bản Free** dùng được ngay ạ.")
        [conversation] = await h.conversations(connection=cid)
        assert conversation["customerName"] == "Ted"


class TestText:
    def test_markdown_is_removed_but_identifiers_stay(self) -> None:
        text = "## Giá\n**Pro** *20.000đ* `MCP_API_KEY` 2*3*4\n* một\n[Trang](https://a.vn)"
        assert to_plain_text(text) == (
            "Giá\nPro 20.000đ MCP_API_KEY 2*3*4\n- một\nTrang: https://a.vn"
        )

    def test_long_replies_are_split_without_losing_words(self) -> None:
        text = "\n\n".join(f"Đoạn {i} " + "chữ 😀 " * 60 for i in range(12))
        chunks = split_message(text, 500)
        assert all(len(c.encode("utf-16-le")) // 2 <= 500 for c in chunks)
        assert " ".join(chunks).split() == text.split()

    def test_hides_keys_and_leaves_errors_alone(self) -> None:
        key = "aB3" + "x" * 40
        for secret in (
            "MCP_LICENSE_KEY=lmcp-1234567890",
            "Authorization: Bearer abcdefghijkl123",
            "lmcp_abcdefgh123",
            key,
        ):
            assert "[đã ẩn]" in redact_secrets(f"em gửi {secret} ạ")
        for harmless in (
            "LICENSE_KEY_MISMATCH khi chạy local-mcp-server restart",
            "401 Missing Authorization header or key parameter",
            "http://localhost:8123/health trả về 200",
        ):
            assert redact_secrets(harmless) == harmless
