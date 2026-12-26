"""Tests for multi-channel live admin reply, human takeover pause, and rich text formatting."""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

import httpx
import pytest

from app.channels.adapters.zalo_bot import ZaloBotAdapter
from app.channels.base import ChannelContext, ChannelSendError
from app.channels.store import chat_id_from_session_id, get_contact, session_id_for
from app.channels.text import to_zalo_markdown
from app.conversations.store import record_conversation_turn
from app.identity.admin import create_admin_key
from app.routes.admin_conversations import INDEFINITE_PAUSE_ISO
from app.storage.db import Database
from tests.channel_harness import ADMIN, Harness


def test_chat_id_from_session_id_round_trip() -> None:
    for chat_id in ("c100", "group:user_42", "chat with spaces", "nhóm/việt:123"):
        sid = session_id_for("pigeon-1234abcd", chat_id)
        assert chat_id_from_session_id("pigeon-1234abcd", sid) == chat_id
    assert chat_id_from_session_id("website", "web-session-1") is None
    assert chat_id_from_session_id("pigeon-1234abcd", "other:c100") is None


@pytest.mark.asyncio
async def test_zalo_bot_adapter_uses_markdown_parse_mode() -> None:
    adapter = ZaloBotAdapter()
    assert adapter.rich_format == "zalo-markdown"
    formatted = adapter.format_reply(
        "Chào bạn, xem **2 bước** {green}quan trọng{/green}:\n\n* [Trang chủ](https://example.com)\n* Chạy `local-mcp`"
    )
    assert "**2 bước** {green}quan trọng{/green}" in formatted
    assert "- Trang chủ: https://example.com" in formatted
    assert "- Chạy `local-mcp`" in formatted
    assert to_zalo_markdown("```sh\necho hi\n```") == "echo hi"

    sent: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"ok": True, "result": {"message_id": "m1"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        ctx = ChannelContext(
            connection_id="zalo-bot-1",
            credentials={"bot_token": "123:secret"},
            webhook_secret="sec",
            http=client,
        )
        await adapter.send_text(ctx, "c100", formatted)

    assert len(sent) == 1
    assert sent[0]["chat_id"] == "c100"
    assert sent[0]["parse_mode"] == "markdown"
    assert sent[0]["text"] == formatted


@pytest.mark.asyncio
async def test_admin_live_reply_and_takeover_on_generic_channel(db: Database) -> None:
    """Proves channel-agnostic (D-06) live reply, chunking, takeover pause, and worker silence."""
    h = Harness(db)
    try:
        conn_id = await h.connect()
        await h.say("m1", "Xin chào", chat_id="c100")
        assert len(h.pigeon.sent) == 1
        assert len(h.llm.requests) == 1

        session_id = session_id_for(conn_id, "c100")

        # Detail includes multi-channel capabilities
        detail = await h.admin("GET", f"conversations/{session_id}")
        assert detail["conversation"]["canReply"] is True
        assert detail["conversation"]["maxReplyChars"] == 400
        assert detail["conversation"]["richFormat"] == "plain"
        assert detail["conversation"]["botPausedUntil"] is None

        # Send a long reply (> 400 chars) to verify chunk splitting + default 60m pause
        long_md = "Chào bạn, **đây là hướng dẫn** chi tiết:\n\n" + (
            "Đây là đoạn hướng dẫn dài. " * 20
        )
        res = await h.admin(
            "POST",
            f"conversations/{session_id}/reply",
            {"markdown": long_md},
        )
        assert res["ok"] is True
        assert res["chunksSent"] >= 2
        assert res["message"]["layer"] == "human_admin"
        assert res["message"]["provider"] == "human"
        assert res["message"]["model"] == "admin"
        assert res["botPausedUntil"] is not None
        assert len(h.pigeon.sent) == 1 + res["chunksSent"]
        # PigeonAdapter uses plain formatting, so bold markers are stripped before sending
        assert "**" not in h.pigeon.sent[-1][1]

        # While paused, an incoming customer message is recorded without calling LLM or sending
        prev_sent = len(h.pigeon.sent)
        prev_llm = len(h.llm.requests)
        await h.say("m2", "Cảm ơn admin nhé", chat_id="c100")
        assert len(h.llm.requests) == prev_llm
        assert len(h.pigeon.sent) == prev_sent

        after_pause = await h.admin("GET", f"conversations/{session_id}")
        assert after_pause["conversation"]["botPausedUntil"] == res["botPausedUntil"]
        assert any(
            m["role"] == "user" and "Cảm ơn admin nhé" in m["content"]
            for m in after_pause["messages"]
        )
        assert any(m["layer"] == "human_admin" for m in after_pause["messages"])

        # Resume AI via /bot-pause -> next customer message gets an AI reply again
        resume = await h.admin(
            "POST",
            f"conversations/{session_id}/bot-pause",
            {"paused": False},
        )
        assert resume == {"ok": True, "botPausedUntil": None}

        await h.say("m3", "Hỏi thêm về gói Pro", chat_id="c100")
        assert len(h.llm.requests) == prev_llm + 1
        assert len(h.pigeon.sent) == prev_sent + 1
    finally:
        await h.client.aclose()


@pytest.mark.asyncio
async def test_pause_modes_indefinite_zero_and_errors(db: Database) -> None:
    h = Harness(db)
    try:
        conn_id = await h.connect()
        await h.say("m1", "Alo", chat_id="c200")
        session_id = session_id_for(conn_id, "c200")

        # pauseMinutes: 0 leaves botPausedUntil unchanged (None)
        r0 = await h.admin(
            "POST",
            f"conversations/{session_id}/reply",
            {"markdown": "Trả lời nhanh", "pauseMinutes": 0},
        )
        assert r0["botPausedUntil"] is None

        # pauseMinutes: null pauses indefinitely
        r_inf = await h.admin(
            "POST",
            f"conversations/{session_id}/reply",
            {"markdown": "Anh chờ em kiểm tra", "pauseMinutes": None},
        )
        assert r_inf["botPausedUntil"] == INDEFINITE_PAUSE_ISO
        contact = await get_contact(h.db, conn_id, "c200")
        assert contact.bot_paused_until == INDEFINITE_PAUSE_ISO

        # Quota exceeded maps to 429; generic send failure maps to 502
        h.pigeon.failures.append(ChannelSendError("quota full", quota_exceeded=True))
        await h.admin(
            "POST",
            f"conversations/{session_id}/reply",
            {"markdown": "Thử gửi lúc hết quota"},
            status=429,
        )
        h.pigeon.failures.append(ChannelSendError("upstream 500"))
        await h.admin(
            "POST",
            f"conversations/{session_id}/reply",
            {"markdown": "Thử gửi lỗi mạng"},
            status=502,
        )

        # Website conversation cannot receive push replies or bot pause
        await record_conversation_turn(
            h.db,
            session_id="web-sess-1",
            user_message_id="u1",
            assistant_message_id="a1",
            lang="vi",
            user_content="Xin chào web",
            assistant_content="Chào bạn",
            image_count=0,
            layer="agent",
            now=h.now,
        )
        await h.admin("POST", "conversations/web-sess-1/reply", {"markdown": "Hi"}, status=400)
        await h.admin("POST", "conversations/web-sess-1/bot-pause", {"paused": True}, status=400)
        await h.admin("POST", "conversations/does-not-exist/reply", {"markdown": "Hi"}, status=404)

        # RBAC: auditor is blocked (403), agent is allowed (200)
        _, auditor_token = await create_admin_key(
            h.db, name="auditor-test", role="auditor", created_by="owner", now=h.now
        )
        _, agent_token = await create_admin_key(
            h.db, name="agent-test", role="agent", created_by="owner", now=h.now
        )
        r_aud = await h.client.post(
            f"/api/admin/conversations/{session_id}/reply",
            headers={"Authorization": f"Bearer {auditor_token}"},
            json={"markdown": "Auditor cannot send"},
        )
        assert r_aud.status_code == 403

        r_agent = await h.client.post(
            f"/api/admin/conversations/{session_id}/bot-pause",
            headers={"Authorization": f"Bearer {agent_token}"},
            json={"paused": True, "minutes": 30},
        )
        assert r_agent.status_code == 200
        assert r_agent.json()["botPausedUntil"] is not None

        # Advance clock past 30 minutes -> AI resumes automatically without explicit unpause
        h.now = h.now + timedelta(minutes=31)
        prev_llm = len(h.llm.requests)
        await h.say("m2", "Hết 30 phút rồi", chat_id="c200")
        assert len(h.llm.requests) == prev_llm + 1

        # Verify list endpoint returns botPausedUntil + canReply
        listing = await h.client.get("/api/admin/conversations", headers=ADMIN)
        assert listing.status_code == 200
        by_sid = {c["sessionId"]: c for c in listing.json()["conversations"]}
        assert by_sid[session_id]["canReply"] is True
        assert by_sid["web-sess-1"]["canReply"] is False
    finally:
        await h.client.aclose()
