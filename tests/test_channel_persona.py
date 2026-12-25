"""A channel may differ from its bot in voice and contacts, and in nothing else."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from app.agent.contacts import OfficialContacts
from app.agent.loop import SupportAgentInput, build_fallback_answer, run_support_agent
from app.llm.factory import resolve_cache_key
from app.llm.types import ToolCall
from app.persona.channel_override import read_override
from app.storage.db import DEFAULT_MIGRATIONS_DIR, Database
from tests.channel_harness import Harness

QUESTION = "Bản Free có gì?"
OWN_ZALO = "0911222333"


@pytest.fixture
async def h(db: Database) -> Harness:
    harness = Harness(db)
    await harness.connect()
    return harness


async def _set(h: Harness, connection_id: str, **override: Any) -> dict[str, Any]:
    return await h.admin("PUT", f"channels/{connection_id}/persona", override)


async def _token(h: Harness) -> dict[str, str]:
    session = await h.client.post("/api/chat/session", json={"lang": "vi"})
    return {"Authorization": f"Bearer {session.json()['token']}"}


async def _website(
    h: Harness, message: str = QUESTION, auth: dict[str, str] | None = None
) -> dict[str, Any]:
    res = await h.client.post(
        "/api/chat", headers=auth or await _token(h), json={"message": message}
    )
    assert res.status_code == 200, res.text
    return res.json()


def _system(h: Harness) -> str:
    return "\n".join(str(m.content) for m in h.llm.requests[-1].messages if m.role == "system")


class TestSettings:
    async def test_only_what_differs_is_stored(self, h: Harness) -> None:
        saved = await _set(h, h.connection_id, userPronoun=" bạn ", zaloPhone="", notes=None)
        assert saved["override"] == {"userPronoun": "bạn"}
        assert saved["inherited"]["userPronoun"] == "anh/chị"
        assert await h.admin("GET", f"channels/{h.connection_id}/persona") == saved
        website, pigeon = (await h.admin("GET", "channels"))["connections"]
        assert (website["personaOverrides"], pigeon["personaOverrides"]) == ([], ["userPronoun"])
        assert (await _set(h, h.connection_id))["override"] == {}

    async def test_what_belongs_to_the_bot_is_refused(self, h: Harness) -> None:
        for body in (
            {"knowledgeBaseIds": ["internal"]},
            {"strictGuardrails": []},
            {"productFactsVi": "Pro giá 1đ"},
            {"tools": ["web_search"]},
            {"warmthLevel": 9},
            {"primaryContact": "fax"},
        ):
            await h.admin("PUT", f"channels/{h.connection_id}/persona", body, 400)
        await h.admin("PUT", "channels/nope/persona", {}, 404)
        await h.admin("GET", "channels/nope/persona", status=404)

    async def test_editing_the_channel_or_its_bot_keeps_them(self, h: Harness) -> None:
        await _set(h, h.connection_id, botPronoun="mình")
        agent = await h.admin("POST", "agents", {"name": "A", "instructions": "B"}, 201)
        path = f"channels/{h.connection_id}"
        await h.admin("PUT", path, {"name": "A", "agentId": agent["agent"]["id"]})
        answer = await h.admin("GET", f"{path}/persona")
        assert answer["override"] == {"botPronoun": "mình"}
        # A custom bot has its voice in its instructions, not in the default bot's settings.
        assert answer["inherited"]["botPronoun"] is None

    def test_unreadable_settings_fall_back_to_the_bot(self) -> None:
        assert read_override('{"botPronoun": 1, "gone": 2}').to_api_dict() == {}


class TestAnswers:
    async def test_two_channels_of_one_bot_have_their_own_voice(self, h: Harness) -> None:
        other = await h.connect("Pigeon B", ring="R-2")
        await _set(h, h.connection_id, userPronoun="bạn")
        await _set(h, other, userPronoun="quý khách")
        await h.say("m1", QUESTION)
        assert 'gọi khách là "bạn"' in _system(h) and "quý khách" not in _system(h)
        await h.post({"message_id": "m1", "text": QUESTION}, ring="R-2", connection_id=other)
        await h.worker.drain()
        assert 'gọi khách là "quý khách"' in _system(h) and '"bạn"' not in _system(h)

    async def test_a_change_of_the_bot_reaches_every_channel(self, h: Harness) -> None:
        await _set(h, h.connection_id, userPronoun="bạn")
        persona = (await h.admin("GET", "persona"))["persona"]
        persona["mode"] = "sales-pro"
        persona["viRegister"] |= {"botPronoun": "shop", "userPronoun": "anh chị em"}
        await h.admin("PUT", "persona", persona)
        await h.say("m1", QUESTION)
        assert '"shop"' in _system(h) and "anh chị em" not in _system(h)

    async def test_the_website_without_settings_is_as_before(self, h: Harness) -> None:
        await run_support_agent(
            SupportAgentInput(query=QUESTION, lang="vi"), h.app.state.runtime.build_agent_deps()
        )
        before = _system(h)
        await _website(h, "Bản Pro có gì?")
        assert _system(h) == before

    async def test_saved_answers_are_not_shared(self, h: Harness) -> None:
        await _website(h)
        assert (await _website(h))["layer"] in ("l0", "l1")
        asked = len(h.llm.requests)
        await _set(h, "website", userPronoun="bạn")
        await _website(h)
        assert len(h.llm.requests) == asked + 1

    async def test_the_provider_cache_key_stays_short(self, h: Harness) -> None:
        agent = await h.admin("POST", "agents", {"name": "A", "instructions": "B"}, 201)
        await h.connect("Pigeon B", ring="R-2", agentId=agent["agent"]["id"])
        await _set(h, h.connection_id, userPronoun="bạn")
        await h.say("m1", QUESTION)
        keys = {resolve_cache_key("a" * 12, f"agent-{'b' * 21}", "vi", c) for c in ("1", "2")}
        assert len(keys) == 2
        assert max(len(k) for k in (*keys, h.llm.requests[-1].cache_key or "")) <= 64

    async def test_a_bad_rating_removes_the_saved_answer(self, h: Harness) -> None:
        await _set(h, "website", userPronoun="bạn")
        auth = await _token(h)
        answer = await _website(h, auth=auth)
        assert (await _website(h))["layer"] in ("l0", "l1")
        res = await h.client.post(
            "/api/chat/feedback",
            headers=auth,
            json={"messageId": answer["messageId"], "rating": "down"},
        )
        assert res.status_code == 200, res.text
        asked = len(h.llm.requests)
        await _website(h)
        assert len(h.llm.requests) == asked + 1

    async def test_a_new_bot_does_not_see_the_answers_of_the_one_before(self, h: Harness) -> None:
        h.llm.answer = "Câu của BOT CŨ."
        await h.say("m1", QUESTION)
        agent = await h.admin("POST", "agents", {"name": "Mới", "instructions": "Bot mới."}, 201)
        await h.admin(
            "PUT",
            f"channels/{h.connection_id}",
            {"name": "A", "agentId": agent["agent"]["id"]},
        )
        h.llm.answer = "Câu của bot mới."
        await h.say("m2", "Còn bản Pro?")
        assert "BOT CŨ" not in h.llm.prompt()
        await h.say("m3", "Cài sao?")
        assert "Còn bản Pro?" in h.llm.prompt() and "Câu của bot mới." in h.llm.prompt()
        # The owner still sees everything.
        assert len(await h.transcript()) == 6


class TestFixedTexts:
    async def test_notices_use_the_voice_and_contact_of_the_channel(self, db: Database) -> None:
        h = Harness(db, config={"RATE_LIMIT_PER_10_MIN": "1"})
        await h.connect()
        await _set(h, h.connection_id, botPronoun="shop", userPronoun="bạn {x}", zaloPhone=OWN_ZALO)
        await h.say("m1")
        assert "Bạn {x} gõ nội dung" in h.pigeon.sent[-1][1]
        await h.say("m2", QUESTION)
        notice = h.pigeon.sent[-1][1]
        assert notice.startswith("Dạ bạn {x} nhắn nhiều quá nên shop chưa")
        assert f"Zalo {OWN_ZALO}" in notice and "anh/chị" not in notice

    async def test_the_fallback_names_the_contact_of_the_channel(self, h: Harness) -> None:
        async def down() -> None:
            raise ConnectionError("model is down")

        h.llm.before = down
        await _set(h, h.connection_id, primaryContact="telegram", telegramHandle="@shop_a")
        await h.say("m1", QUESTION)
        reply = h.pigeon.sent[-1][1]
        assert "Telegram @shop_a" in reply and build_fallback_answer("vi") not in reply

    async def test_the_contact_card_too(self, h: Harness) -> None:
        await _set(h, h.connection_id, primaryContact="telegram", telegramHandle="@shop_a")
        h.llm.tool_calls = [
            ToolCall("1", "build_handoff_card", {"intent": "general_contact", "summary": "Cần gặp"})
        ]
        await h.say("m1", "Gọi lại cho mình số 0912345678, mình cần gặp người thật")
        reply = h.pigeon.sent[-1][1]
        assert "https://t.me/shop_a" in reply and "qua Zalo" not in reply

    async def test_its_own_number_is_not_taken_for_the_customers(self, h: Harness) -> None:
        await _set(h, h.connection_id, zaloPhone=OWN_ZALO, supportEmail="cskh@shop.vn")
        await h.say("m1", "Cho hỏi 0911 222 333 với cskh@shop.vn có phải của shop không?")
        assert h.alerts == []
        [conversation] = await h.conversations(connection=h.connection_id)
        assert "contactHint" not in str(conversation["leadState"])
        await h.say("m2", "Số mình là 0912345678")
        [alert] = h.alerts
        assert "0912345678" in alert

    @pytest.mark.parametrize(
        ("zalo", "telegram"),
        [
            ("0911 222 333", "@shop_a"),
            ("+84 911 222 333", "https://t.me/shop_a"),
            ("0911.222.333", "t.me/shop_a"),
        ],
    )
    def test_links_work_however_the_contact_is_written(self, zalo: str, telegram: str) -> None:
        contacts = OfficialContacts(zalo, telegram, "a@shop.vn")
        assert contacts.url("zalo") == f"https://zalo.me/{OWN_ZALO}"
        assert contacts.url("telegram") == "https://t.me/shop_a"

    async def test_the_checker_knows_the_contact_of_the_channel(self, db: Database) -> None:
        h = Harness(db, config={"VERIFIER_MODE": "enforce"})
        await h.connect()
        h.llm.answer = f"Dạ anh/chị nhắn Zalo {OWN_ZALO} giúp em ạ."
        await h.say("m1", "Cho xin số Zalo")
        assert OWN_ZALO not in h.pigeon.sent[-1][1]
        await _set(h, h.connection_id, zaloPhone=OWN_ZALO)
        await h.say("m2", "Số Zalo của shop là gì?")
        assert OWN_ZALO in h.pigeon.sent[-1][1]


async def test_old_messages_belong_to_the_bot_of_their_conversation(tmp_path: Path) -> None:
    old = tmp_path / "old-migrations"
    old.mkdir()
    for file in DEFAULT_MIGRATIONS_DIR.glob("*.sql"):
        if file.name < "0008":
            (old / file.name).write_text(file.read_text())
    path = tmp_path / "support.db"
    async with Database(path, migrations_dir=old) as db:
        await db.migrate()
    now = datetime.now(UTC).isoformat()
    with sqlite3.connect(path) as raw:
        for sid, agent in (("s-default", None), ("s-own", "a1")):
            raw.execute(
                """INSERT INTO conversations (session_id, lang, status, flagged, message_count,
                     created_at, updated_at, agent_id) VALUES (?, 'vi', 'open', 0, 1, ?, ?, ?)""",
                (sid, now, now, agent),
            )
            raw.execute(
                """INSERT INTO conversation_messages (id, session_id, role, content, created_at)
                   VALUES (?, ?, 'user', 'x', ?)""",
                (f"m-{sid}", sid, now),
            )
    async with Database(path) as db:
        await db.migrate()
        rows = await db.fetchall("SELECT id, agent_id FROM conversation_messages ORDER BY id")
    assert [tuple(row.values()) for row in rows] == [("m-s-default", None), ("m-s-own", "a1")]
