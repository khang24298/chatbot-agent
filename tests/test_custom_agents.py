"""Custom agents: own prompt, tools and documents, kept apart from the default bot."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from app.agent.loop import SupportAgentDeps, SupportAgentInput, run_support_agent
from app.agent.profile import AgentProfile, build_profile_system_message, may_hand_off
from app.custom_agents.templates import AGENT_TEMPLATES
from app.llm.types import ToolCall
from app.storage.db import DEFAULT_MIGRATIONS_DIR, Database
from scripts.ingest_kb import find_seed_files
from tests.channel_harness import Harness

PUBLIC_DOC = "# Bảo hành\n\nBảo hành theo chính sách CHUNGPUBLIC của website."
OWN_DOC = "# Bảo hành\n\nBảo hành theo quy trình RIENGSUPPORT cho kỹ thuật."
INTERNAL_DOC = "# Bảo hành\n\nBảo hành theo giá vốn NOIBOSECRET."
QUESTION = "Bảo hành theo chính sách nào?"


@pytest.fixture
async def h(db: Database) -> Harness:
    harness = Harness(db)
    base = (await harness.admin("POST", "kb/bases", {"name": "Hỗ trợ kỹ thuật"}, 201))["id"]
    assert base == "ho-tro-ky-thuat"
    for source_id, policy, content in (
        ("doc-public", "public", PUBLIC_DOC),
        ("doc-own", base, OWN_DOC),
        ("doc-internal", "internal", INTERNAL_DOC),
    ):
        await harness.admin("PUT", f"kb/docs/{source_id}", _doc(content, policy))
    return harness


def _doc(content: str, policy: str) -> dict[str, str]:
    return {
        "name": "Bảo hành",
        "lang": "vi",
        "category": "general",
        "content": content,
        "accessPolicy": policy,
    }


async def _agent(h: Harness, **changes: Any) -> str:
    body = {
        "name": "Kỹ thuật",
        "instructions": "Bạn là KỸ THUẬT VIÊN.",
        "tools": ["build_handoff_card"],
        "knowledgeBaseIds": ["ho-tro-ky-thuat"],
        **changes,
    }
    return (await h.admin("POST", "agents", body, 201))["agent"]["id"]


async def _website(h: Harness, message: str) -> dict[str, Any]:
    token = (await h.client.post("/api/chat/session", json={"lang": "vi"})).json()["token"]
    res = await h.client.post(
        "/api/chat", headers={"Authorization": f"Bearer {token}"}, json={"message": message}
    )
    assert res.status_code == 200, res.text
    return res.json()


class TestKnowledgeBases:
    async def test_each_bot_reads_only_its_own_documents(self, h: Harness) -> None:
        await h.connect(agentId=await _agent(h))
        await h.say("m1", QUESTION)
        prompt = h.llm.prompt()
        assert "RIENGSUPPORT" in prompt and "KỸ THUẬT VIÊN" in prompt
        assert "CHUNGPUBLIC" not in prompt and "NOIBOSECRET" not in prompt
        # The channel's writing rules reach the agent; the core does not know where they come from.
        assert "- Write small." in prompt

        await _website(h, QUESTION)
        prompt = h.llm.prompt()
        assert "CHUNGPUBLIC" in prompt
        assert "RIENGSUPPORT" not in prompt and "KỸ THUẬT VIÊN" not in prompt

    async def test_the_search_tool_is_kept_apart_too(self, h: Harness) -> None:
        await h.connect(agentId=await _agent(h))
        h.llm.tool_calls = [ToolCall(id="t1", name="search_kb", arguments={"query": QUESTION})]
        await h.say("m1", "Giúp em với")
        assert "RIENGSUPPORT" in h.llm.prompt()
        assert "CHUNGPUBLIC" not in h.llm.prompt() and "NOIBOSECRET" not in h.llm.prompt()

    async def test_a_bot_without_documents_reads_nothing(self, h: Harness) -> None:
        await h.connect(agentId=await _agent(h, knowledgeBaseIds=[]))
        await h.say("m1", QUESTION)
        assert not any(w in h.llm.prompt() for w in ("RIENGSUPPORT", "CHUNGPUBLIC", "NOIBOSECRET"))

    async def test_a_base_can_be_shared_by_ticking_it(self, h: Harness) -> None:
        await h.connect(agentId=await _agent(h, knowledgeBaseIds=["public", "ho-tro-ky-thuat"]))
        await h.say("m1", QUESTION)
        assert "RIENGSUPPORT" in h.llm.prompt() and "CHUNGPUBLIC" in h.llm.prompt()

    async def test_copies_are_independent(self, h: Harness) -> None:
        url = "kb/bases/ho-tro-ky-thuat/copy"
        first = await h.admin("POST", url, {"sourceIds": ["doc-public", "gone"]})
        assert first == {"copied": ["doc-public"], "skipped": [], "notFound": ["gone"]}
        copy = "kb/docs/ho-tro-ky-thuat:doc-public"
        await h.admin("PUT", copy, _doc("# Bảo hành\n\nBản sao đã SỬA.", "ho-tro-ky-thuat"))
        again = await h.admin("POST", url, {"sourceIds": ["doc-public"]})
        assert again["skipped"] == ["doc-public"]
        assert "SỬA" in (await h.admin("GET", copy))["content"]
        assert "CHUNGPUBLIC" in (await h.admin("GET", "kb/docs/doc-public"))["content"]

    async def test_bases_in_use_and_unknown_bases_are_refused(self, h: Harness) -> None:
        await h.admin("PUT", "kb/docs/x", _doc("# A\n\nb", "no-such-base"), 400)
        await h.admin("DELETE", "kb/bases/public", status=409)
        await h.admin("DELETE", "kb/bases/ho-tro-ky-thuat", status=409)
        agent_id = await _agent(h)
        await h.admin("DELETE", "kb/docs/doc-own")
        await h.admin("DELETE", "kb/bases/ho-tro-ky-thuat", status=409)
        await h.admin("DELETE", f"agents/{agent_id}")
        await h.admin("DELETE", "kb/bases/ho-tro-ky-thuat")
        ids = [b["id"] for b in (await h.admin("GET", "kb/bases"))["bases"]]
        assert ids == ["public", "internal"]

    def test_folders_become_bases(self) -> None:
        seeds = find_seed_files(Path(__file__).resolve().parents[1] / "kb")
        support = [s for s in seeds if "support" in s.path.name]
        assert len(support) == 4
        assert all(s.base_id == "support" for s in support)
        assert all(s.source_id.startswith("seed:support:") for s in support)
        assert {s.base_id for s in seeds if s not in support} == {"public"}


class TestAgents:
    async def test_invalid_input_and_agents_in_use(self, h: Harness) -> None:
        good = {"name": "A", "instructions": "B"}
        for change in (
            {"name": ""},
            {"instructions": " "},
            {"tools": ["rm_rf"]},
            {"knowledgeBaseIds": ["internal"]},
            {"knowledgeBaseIds": ["nope"]},
        ):
            await h.admin("POST", "agents", {**good, **change}, 400)
        assert (await h.admin("GET", "agents"))["agents"] == []

        agent_id = await _agent(h)
        await h.connect(agentId=agent_id)
        assert "Pigeon A" in (await h.admin("DELETE", f"agents/{agent_id}", status=409))["error"]
        await h.admin("PUT", f"channels/{h.connection_id}", {"name": "A", "agentId": None})
        await h.admin("DELETE", f"agents/{agent_id}")
        await h.admin("PUT", f"agents/{agent_id}", good, 404)

    async def test_an_agent_can_answer_on_the_website(self, h: Harness) -> None:
        agent_id = await _agent(h)
        await h.admin("PUT", "channels/website", {"name": "x", "agentId": agent_id})
        body = await _website(h, QUESTION)
        assert "RIENGSUPPORT" in h.llm.prompt()
        [conversation] = await h.conversations(connection="website")
        assert conversation["agentName"] == "Kỹ thuật"
        assert conversation["sessionId"] == body["sessionId"]
        assert conversation["leadState"] is None

    async def test_saved_answers_are_not_shared(self, h: Harness) -> None:
        await _website(h, QUESTION)
        asked = len(h.llm.requests)
        assert (await _website(h, QUESTION))["layer"] in ("l0", "l1")
        # Reads exactly what the website reads: only being another agent keeps the answers apart.
        await h.connect(agentId=await _agent(h, knowledgeBaseIds=["public"]))
        h.llm.answer = "Câu trả lời của KỸ THUẬT."
        await h.say("m1", QUESTION)
        assert len(h.llm.requests) == asked + 1
        assert "KỸ THUẬT" not in (await _website(h, QUESTION))["answer"]

    async def test_only_chosen_tools_can_run(self, h: Harness) -> None:
        await h.connect(agentId=await _agent(h, tools=[]))
        h.llm.tool_calls = [
            ToolCall(
                id="t1",
                name="build_handoff_card",
                arguments={"intent": "buy_pro", "summary": "mua", "lang": "vi"},
            )
        ]
        await h.say("m1", "Em muốn mua Pro, gọi 0912345678")
        assert h.llm.tools() == {"search_kb"}
        assert "👉" not in h.pigeon.sent[-1][1] and h.alerts == []

    async def test_customer_name_and_link_in_the_owner_alert(self, h: Harness) -> None:
        await h.connect(agentId=await _agent(h))
        h.llm.tool_calls = [
            ToolCall(
                id="t1",
                name="build_handoff_card",
                arguments={"intent": "buy_pro", "summary": "Mua 2 máy", "lang": "vi"},
            )
        ]
        await h.say("m1", "Em muốn mua Pro cho 2 máy")
        assert "👉" in h.pigeon.sent[-1][1]
        [alert] = h.alerts
        assert "Trần Đức" in alert and "https://bot.example/admin#conversations/" in alert

    async def test_a_long_repair_keeps_its_first_messages(self, h: Harness) -> None:
        await h.connect(agentId=await _agent(h))
        await h.say("m0", "Em dùng WINDOWS11 bản Pro")
        for i in range(1, 10):
            await h.say(f"m{i}", f"bước {i} chưa được")
        assert "WINDOWS11" in h.llm.prompt()


def _profile(**changes: Any) -> AgentProfile:
    values: dict[str, Any] = {
        "agent_id": "a",
        "version": "1",
        "instructions": "Giúp khách.",
        "tools": frozenset({"build_handoff_card"}),
        "handoff_rule": "after_attempts",
    }
    return AgentProfile(**{**values, **changes})


class TestHandOffRule:
    @pytest.mark.parametrize(
        "text",
        [
            "cho em gặp nhân viên",
            "Em muốn mua thêm 1 máy",
            "LICENSE_EXPIRED là sao",
            "số em 0912345678",
            "can I talk to someone",
        ],
    )
    def test_offered_when_a_person_is_needed(self, text: str) -> None:
        assert may_hand_off(_profile(), text, [])

    @pytest.mark.parametrize(
        "text",
        ["em gặp lỗi 401", "không liên hệ được máy chủ license", "cài đặt mãi không được"],
    )
    def test_first_tries_to_help(self, text: str) -> None:
        class Reply:
            role = "assistant"

        assert not may_hand_off(_profile(), text, [Reply()] * 2)
        assert may_hand_off(_profile(), text, [Reply()] * 3)
        assert may_hand_off(_profile(handoff_rule="always"), text, [])
        assert not may_hand_off(_profile(tools=frozenset()), text, [Reply()] * 3)

    async def test_a_promised_technical_hand_off_is_not_an_order(self, h: Harness) -> None:
        h.llm.answer = "Dạ em đã chuyển thông tin cho người phụ trách ạ."
        agent_id = await _agent(h, handoffRule="after_attempts")
        await h.connect(agentId=agent_id)
        await h.say("m1", "Em gọi lại số 0912345678 giúp, máy báo lỗi 502")
        assert "👉" in h.pigeon.sent[-1][1]
        assert "troubleshooting_escalation" in h.alerts[0]


class TestWebSearch:
    CALL = ToolCall(id="t1", name="web_search", arguments={"query": "claude status"})

    @staticmethod
    def _searches(h: Harness) -> int:
        return sum(r.url.host == "api.tavily.com" for r in h.http_requests)

    async def test_needs_both_the_tick_and_a_key(self, h: Harness) -> None:
        with_tool = await _agent(h, tools=["web_search"])
        await h.connect(agentId=with_tool)
        await h.say("m1", QUESTION)
        assert h.llm.tools() == {"search_kb"} and "web_search" not in h.llm.prompt()

        await h.admin("PUT", "keys/TAVILY_API_KEY", {"value": "tvly-test-123456"})
        h.llm.tool_calls = [self.CALL]
        await h.say("m2", QUESTION)
        assert h.llm.tools() == {"search_kb", "web_search"}
        assert "## Tra cứu web" in h.llm.prompt() and "RIENGSUPPORT" in h.llm.prompt()
        assert "<tool_hint>" not in h.llm.prompt()
        assert self._searches(h) == 1

    async def test_an_agent_without_the_tick_cannot_search(self, h: Harness) -> None:
        await h.admin("PUT", "keys/TAVILY_API_KEY", {"value": "tvly-test-123456"})
        await h.connect(agentId=await _agent(h, tools=[]))
        h.llm.tool_calls = [self.CALL]
        await h.say("m1", QUESTION)
        assert h.llm.tools() == {"search_kb"}
        assert self._searches(h) == 0
        assert h.pigeon.sent

    async def test_the_channel_answers_while_search_is_down(
        self, h: Harness, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def _down(*_: object) -> None:
            raise ConnectionError("tavily is down")

        monkeypatch.setattr("app.tools.web_search._search", _down)
        await h.admin("PUT", "keys/TAVILY_API_KEY", {"value": "tvly-test-123456"})
        await h.connect(agentId=await _agent(h, tools=["web_search"]))
        h.llm.tool_calls = [self.CALL]
        await h.say("m1", QUESTION)
        assert "dùng được ngay" in h.pigeon.sent[-1][1]
        assert "tavily is down" not in h.llm.prompt()


class TestPrompt:
    def test_is_stable_and_says_what_it_cannot_do(self) -> None:
        first, second = (
            build_profile_system_message(_profile(), channel_notes="- Ngắn.") for _ in range(2)
        )
        assert first == second and "- Ngắn." in str(first.content)
        without = str(build_profile_system_message(_profile(tools=frozenset())).content)
        assert "đừng hứa" in without and "build_handoff_card" not in without

    async def test_template_can_be_saved_as_it_is(self, h: Harness) -> None:
        for template in AGENT_TEMPLATES:
            body = {**template, "knowledgeBaseIds": []}
            await h.admin("POST", "agents", body, 201)

    async def test_the_default_bot_is_unchanged_by_the_extension(self, h: Harness) -> None:
        deps: SupportAgentDeps = h.app.state.runtime.build_agent_deps()
        await run_support_agent(SupportAgentInput(query="Cài đặt sao?", lang="vi"), deps)
        assert h.llm.tools() == {
            "search_kb",
            "get_latest_release",
            "build_handoff_card",
            "diagnose_setup",
            "get_hot_data",
        }


async def test_upgrading_an_existing_database_keeps_its_data(tmp_path: Path) -> None:
    old = tmp_path / "old-migrations"
    old.mkdir()
    for file in DEFAULT_MIGRATIONS_DIR.glob("*.sql"):
        if file.name < "0007":
            (old / file.name).write_text(file.read_text())
    path = tmp_path / "support.db"
    async with Database(path, migrations_dir=old) as db:
        await db.migrate()
    now = datetime.now(UTC).isoformat()
    with sqlite3.connect(path) as raw:
        raw.execute(
            """INSERT INTO conversations (session_id, lang, status, flagged, message_count,
                 last_user_message, created_at, updated_at)
               VALUES ('s-old', 'vi', 'open', 0, 2, 'câu hỏi cũ', ?, ?)""",
            (now, now),
        )
        raw.execute(
            """INSERT INTO kb_sources (source_id, provider, name, mime_type, lang, category,
                 modified_time, content_hash, chunk_count, synced_at, policy_id)
               VALUES ('d-old', 'admin', 'Cũ', 'text/markdown', 'vi', 'general', ?, 'h', 0, ?,
                 'internal')""",
            (now, now),
        )
    async with Database(path) as db:
        assert await db.migrate() == [
            "0007_channels_and_agents.sql",
            "0008_channel_persona.sql",
            "0009_channel_human_takeover.sql",
            "0010_agent_config_and_chat_roles.sql",
            "0011_active_learning.sql",
        ]
        h = Harness(db)
        [conversation] = await h.conversations(connection="website")
        assert conversation["lastUserMessage"] == "câu hỏi cũ"
        docs = {b["id"]: b["docCount"] for b in (await h.admin("GET", "kb/bases"))["bases"]}
        assert docs == {"public": 0, "internal": 1}
