"""Unit tests for channel default_role_id, 4-tier persona + role resolution, history isolation, and cache versioning."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.cache.answer_version import resolve_answer_cache_version
from app.channels.base import CredentialField
from app.channels.bot import resolve_bot
from app.channels.registry import WEBSITE, ChannelRegistry
from app.channels.store import (
    ConnectionInputError,
    create_connection,
    get_connection,
    save_persona_override,
    update_connection,
)
from app.conversations.store import (
    ConversationOrigin,
    get_recent_history,
    record_conversation_turn,
    record_unanswered_message,
)
from app.custom_agents.store import AgentInput, save_agent
from app.custom_agents.types import AgentModelConfig, AgentPersonaOverride, AgentRetrievalConfig
from app.identity import Principal
from app.persona.channel_override import ChannelPersonaOverride
from app.persona.store import get_agent_persona
from app.rag.bases import create_base
from app.roles.store import save_role, upsert_channel_user_role
from app.roles.types import DEFAULT_GUEST_ROLE_ID, ChannelUserRoleInput, ChatRoleInput
from app.storage.db import Database
from tests.conftest import FakeKVStore, make_test_config

NOW = datetime(2026, 12, 28, 8, 0, 0, tzinfo=UTC)


class _DummyAdapter:
    type = "zalo"
    label = "Zalo"
    credential_fields = (CredentialField(name="token", label="Token", required=True),)
    reply_notes = ""


def _registry() -> ChannelRegistry:
    reg = ChannelRegistry()
    reg.register(_DummyAdapter())  # type: ignore[arg-type]
    return reg


async def _seed_kbs(db: Database, *kb_ids: str) -> None:
    for kb_id in kb_ids:
        created = await create_base(db, name=kb_id, description="", now=NOW)
        assert created == kb_id


class TestChannelDefaultRole:
    async def test_default_role_on_website_and_external_channels(self, db: Database) -> None:
        config = make_test_config()
        reg = _registry()

        website = await get_connection(db, WEBSITE)
        assert website is not None
        assert website.default_role_id == DEFAULT_GUEST_ROLE_ID
        assert website.to_api_dict()["defaultRoleId"] == DEFAULT_GUEST_ROLE_ID

        await _seed_kbs(db, "vip-docs")
        vip_role = await save_role(
            db,
            ChatRoleInput(
                id="vip", name="VIP", kbAccessMode="allowlist", knowledgeBaseIds=["vip-docs"]
            ),
            now=NOW,
        )
        assert vip_role is not None

        # Create external channel with explicit default_role_id
        conn = await create_connection(
            db,
            config,
            reg,
            adapter_type="zalo",
            name="Zalo VIP",
            agent_id=None,
            credentials={"token": "secret-tok"},
            disclosure="",
            default_role_id="vip",
            now=NOW,
        )
        assert conn.default_role_id == "vip"
        assert conn.to_api_dict()["defaultRoleId"] == "vip"

        # Default when omitted is guest
        conn_default = await create_connection(
            db,
            config,
            reg,
            adapter_type="zalo",
            name="Zalo Default",
            agent_id=None,
            credentials={"token": "secret-tok-2"},
            disclosure="",
            now=NOW,
        )
        assert conn_default.default_role_id == DEFAULT_GUEST_ROLE_ID

        # Invalid role rejected on create & update
        with pytest.raises(ConnectionInputError, match="Role not found"):
            await create_connection(
                db,
                config,
                reg,
                adapter_type="zalo",
                name="Bad Role",
                agent_id=None,
                credentials={"token": "secret-tok-3"},
                disclosure="",
                default_role_id="no-such-role",
                now=NOW,
            )

        with pytest.raises(ConnectionInputError, match="Role not found"):
            await update_connection(
                db,
                config,
                reg,
                conn.id,
                name="Zalo VIP",
                agent_id=None,
                enabled=True,
                credentials={},
                disclosure="",
                default_role_id="no-such-role",
                now=NOW,
            )

    async def test_website_update_allows_agent_and_default_role_while_locking_other_fields(
        self, db: Database
    ) -> None:
        config = make_test_config()
        reg = _registry()

        agent = await save_agent(
            db,
            AgentInput(name="Web Bot", instructions="Help web visitors."),
            now=NOW,
        )
        assert agent is not None
        await save_role(db, ChatRoleInput(id="member", name="Member"), now=NOW)

        before = await get_connection(db, WEBSITE)
        assert before is not None

        updated = await update_connection(
            db,
            config,
            reg,
            WEBSITE,
            name="Hijacked Name",
            agent_id=agent.id,
            enabled=False,
            credentials={"token": "ignored"},
            disclosure="Custom disclosure",
            default_role_id="member",
            now=NOW,
        )
        assert updated is not None
        assert updated.agent_id == agent.id
        assert updated.default_role_id == "member"
        # Locked fields unchanged
        assert updated.name == before.name
        assert updated.enabled is True
        assert updated.disclosure == ""
        assert updated.encrypted == before.encrypted


class TestResolveBotRoleAndPersona:
    async def test_guest_default_vs_channel_user_role_override_and_kb_ceiling(
        self, db: Database
    ) -> None:
        config = make_test_config()
        reg = _registry()
        await _seed_kbs(db, "kb-public-extra", "kb-vip", "kb-staff")

        # Agent ceiling: public + kb-vip (NOT kb-staff)
        agent = await save_agent(
            db,
            AgentInput(
                name="Sales Agent",
                instructions="Sell products.",
                tools=["get_hot_data", "web_search"],
                handoffRule="after_attempts",
                knowledgeBaseIds=["public", "kb-vip"],
                modelConfig=AgentModelConfig(routeIds=["r-fast", "r-pro"], preferredTier="fast"),
                retrievalConfig=AgentRetrievalConfig(topK=6, maxContextTokens=2000),
            ),
            now=NOW,
        )
        assert agent is not None

        # Role guest restricted to allowlist=["public"], role staff wants ["public", "kb-vip", "kb-staff"]
        await save_role(
            db,
            ChatRoleInput(
                name="Khách",
                kbAccessMode="allowlist",
                knowledgeBaseIds=["public"],
            ),
            role_id=DEFAULT_GUEST_ROLE_ID,
            now=NOW,
        )
        await save_role(
            db,
            ChatRoleInput(
                id="staff",
                name="Staff",
                kbAccessMode="allowlist",
                knowledgeBaseIds=["public", "kb-vip", "kb-staff"],
                preferredTier="closer",
                instructions="Ưu tiên trả lời chi tiết cho nhân viên nội bộ.",
            ),
            now=NOW,
        )

        conn = await create_connection(
            db,
            config,
            reg,
            adapter_type="zalo",
            name="Zalo Support",
            agent_id=agent.id,
            credentials={"token": "tok"},
            disclosure="",
            now=NOW,
        )
        await upsert_channel_user_role(
            db,
            conn.id,
            "u-staff-1",
            ChannelUserRoleInput(roleId="staff", displayName="An"),
            updated_by="admin",
            now=NOW,
        )

        # Guest user without override
        guest_bot = await resolve_bot(db, conn, session_id="s-guest", external_user_id="u-guest-1")
        assert guest_bot.role.id == "guest"
        assert guest_bot.execution_policy.role_source == "channel_default"
        assert guest_bot.principal == Principal(
            subject=f"{conn.id}:u-guest-1",
            policy_ids=frozenset({"public"}),
            assurance="channel",
            role_id="guest",
        )
        assert guest_bot.profile is not None
        assert guest_bot.profile.model_config.route_ids == ["r-fast", "r-pro"]
        assert guest_bot.profile.retrieval_config.top_k == 6

        # Staff user with override: KB intersected with agent ceiling (kb-staff excluded!)
        staff_bot = await resolve_bot(db, conn, session_id="s-staff", external_user_id="u-staff-1")
        assert staff_bot.role.id == "staff"
        assert staff_bot.execution_policy.role_source == "override"
        assert staff_bot.principal == Principal(
            subject=f"{conn.id}:u-staff-1",
            policy_ids=frozenset({"public", "kb-vip"}),
            assurance="channel",
            role_id="staff",
        )
        assert staff_bot.execution_policy.preferred_tier == "closer"
        assert "Ưu tiên trả lời chi tiết cho nhân viên nội bộ." in staff_bot.channel_notes

        # Anonymous website visitor -> assurance="none", visitor:<sid>
        website = await get_connection(db, WEBSITE)
        assert website is not None
        web_bot = await resolve_bot(db, website, session_id="sid-123")
        assert web_bot.principal.assurance == "none"
        assert web_bot.principal.subject == "visitor:sid-123"
        assert web_bot.principal.role_id == "guest"

    async def test_four_tier_persona_merge_and_backward_compatibility(self, db: Database) -> None:
        config = make_test_config()
        reg = _registry()

        # Backward compatibility: empty agent persona + empty channel override + empty role instructions
        website = await get_connection(db, WEBSITE)
        assert website is not None
        global_persona = await get_agent_persona(db)
        default_resolved = await resolve_bot(db, website, session_id="s-compat")
        assert default_resolved.channel_notes == ""
        assert default_resolved.persona.version == global_persona.version

        # Now test full 4-tier merge: Global -> Agent -> Channel Override -> Role instructions
        agent = await save_agent(
            db,
            AgentInput(
                name="VIP Agent",
                instructions="You are a VIP assistant.",
                persona=AgentPersonaOverride(
                    botPronoun="mình",
                    userPronoun="bạn",
                    zaloPhone="0900111222",
                    telegramHandle="@agent_vip",
                    bannedPhrases=["cấm-agent"],
                    strictGuardrails=["Không tự ý báo chiết khấu ngoài bảng giá."],
                    notes="Ghi chú từ agent.",
                ),
            ),
            now=NOW,
        )
        assert agent is not None

        await save_role(
            db,
            ChatRoleInput(
                id="vip-tier",
                name="VIP Tier",
                instructions="Luôn ưu tiên xử lý nhanh cho khách VIP.",
            ),
            now=NOW,
        )

        conn = await create_connection(
            db,
            config,
            reg,
            adapter_type="zalo",
            name="Zalo VIP",
            agent_id=agent.id,
            credentials={"token": "tok"},
            disclosure="",
            default_role_id="vip-tier",
            now=NOW,
        )
        conn_with_override = await save_persona_override(
            db,
            conn.id,
            ChannelPersonaOverride(
                userPronoun="quý khách",
                zaloPhone="0988777666",
                extraBannedPhrases=["cấm-kênh"],
                notes="Ghi chú từ kênh.",
            ),
            now=NOW,
        )
        assert conn_with_override is not None

        resolved = await resolve_bot(
            db, conn_with_override, session_id="s-4tier", external_user_id="zalo-u1"
        )
        # Channel wins over agent for user_pronoun and zalo_phone; agent wins over global for bot_pronoun & telegram
        assert resolved.persona.vi_register.bot_pronoun == "mình"
        assert resolved.persona.vi_register.user_pronoun == "quý khách"
        assert resolved.persona.contacts.zalo_phone == "0988777666"
        assert resolved.persona.contacts.telegram_handle == "@agent_vip"
        assert "cấm-agent" in resolved.persona.vi_register.banned_phrases
        assert "cấm-kênh" in resolved.persona.vi_register.banned_phrases
        assert "Không tự ý báo chiết khấu ngoài bảng giá." in resolved.persona.strict_guardrails

        # channel_notes contains merged agent+channel notes + role instructions block
        assert 'tự xưng "mình"' in resolved.channel_notes
        assert 'gọi khách là "quý khách"' in resolved.channel_notes
        assert "Zalo 0988777666" in resolved.channel_notes
        assert "Telegram @agent_vip" in resolved.channel_notes
        assert "Không tự ý báo chiết khấu ngoài bảng giá." in resolved.channel_notes
        assert "Ghi chú từ agent." in resolved.channel_notes
        assert "Ghi chú từ kênh." in resolved.channel_notes
        assert "## Chính sách cho vai trò hiện tại" in resolved.channel_notes
        assert "Luôn ưu tiên xử lý nhanh cho khách VIP." in resolved.channel_notes

    async def test_missing_custom_agent_raises_lookup_error(self, db: Database) -> None:
        website = await get_connection(db, WEBSITE)
        assert website is not None
        website.agent_id = "agent-deleted"
        with pytest.raises(LookupError, match="agent-deleted"):
            await resolve_bot(db, website, session_id="s-missing")


class TestHistoryPolicyScopeIsolation:
    async def test_downgrade_from_staff_to_guest_hides_staff_messages_but_keeps_legacy_null(
        self, db: Database
    ) -> None:
        staff_scope = Principal(
            subject="zalo-1:u1", policy_ids=frozenset({"public", "staff-kb"}), role_id="staff"
        ).cache_scope
        guest_scope = Principal(
            subject="zalo-1:u1", policy_ids=frozenset({"public"}), role_id="guest"
        ).cache_scope
        assert staff_scope != guest_scope

        # 1. Pre-0010 legacy turn (policy_scope=None)
        await record_conversation_turn(
            db,
            session_id="zalo-1:u1",
            lang="vi",
            user_message_id="u-legacy",
            assistant_message_id="a-legacy",
            user_content="Xin chào (legacy)",
            image_count=0,
            assistant_content="Chào bạn (legacy)",
            layer="l3",
            origin=ConversationOrigin(
                channel="zalo",
                connection_id="zalo-1",
                external_user_id="u1",
            ),
            now=NOW,
        )

        # 2. Staff turn (sensitive data)
        await record_conversation_turn(
            db,
            session_id="zalo-1:u1",
            lang="vi",
            user_message_id="u-staff",
            assistant_message_id="a-staff",
            user_content="Cho xem mã nội bộ",
            image_count=0,
            assistant_content="Mã nội bộ là CANARY-999",
            layer="l3",
            origin=ConversationOrigin(
                channel="zalo",
                connection_id="zalo-1",
                external_user_id="u1",
                role_id="staff",
            ),
            role_id="staff",
            policy_scope=staff_scope,
            now=NOW + timedelta(seconds=10),
        )

        # 3. Guest turn after downgrade (also test COALESCE preserves external_user_id when omitted)
        await record_conversation_turn(
            db,
            session_id="zalo-1:u1",
            lang="vi",
            user_message_id="u-guest",
            assistant_message_id="a-guest",
            user_content="Nhắc lại mã vừa nãy",
            image_count=0,
            assistant_content="Em không có thông tin đó ạ.",
            layer="l3",
            origin=ConversationOrigin(
                channel="zalo",
                connection_id="zalo-1",
                external_user_id=None,
                role_id="guest",
            ),
            role_id="guest",
            policy_scope=guest_scope,
            now=NOW + timedelta(seconds=20),
        )

        # 4. Unanswered message under guest scope
        await record_unanswered_message(
            db,
            session_id="zalo-1:u1",
            message_id="u-unanswered",
            lang="vi",
            content="Còn ai không?",
            origin=ConversationOrigin(channel="zalo", connection_id="zalo-1"),
            role_id="guest",
            policy_scope=guest_scope,
            now=NOW + timedelta(seconds=30),
        )

        # Conversation metadata persisted external_user_id (preserved via COALESCE) and last_role_id
        conv = await db.fetchone(
            "SELECT external_user_id, last_role_id FROM conversations WHERE session_id = ?",
            ("zalo-1:u1",),
        )
        assert conv == {"external_user_id": "u1", "last_role_id": "guest"}

        # Guest history sees legacy + guest messages, NEVER staff messages!
        guest_history = await get_recent_history(db, "zalo-1:u1", 20, policy_scope=guest_scope)
        guest_texts = [m.content for m in guest_history]
        assert "Xin chào (legacy)" in guest_texts
        assert "Chào bạn (legacy)" in guest_texts
        assert "Nhắc lại mã vừa nãy" in guest_texts
        assert "Còn ai không?" in guest_texts
        assert not any("CANARY-999" in t or "mã nội bộ" in t for t in guest_texts)

        # Staff history sees legacy + staff messages, NOT guest messages
        staff_history = await get_recent_history(db, "zalo-1:u1", 20, policy_scope=staff_scope)
        staff_texts = [m.content for m in staff_history]
        assert "Mã nội bộ là CANARY-999" in staff_texts
        assert "Nhắc lại mã vừa nãy" not in staff_texts

        # Without policy_scope filter (backward compatible): returns all messages
        all_history = await get_recent_history(db, "zalo-1:u1", 20)
        assert len(all_history) == 7


class TestAnswerCacheVersioning:
    async def test_cache_version_separates_role_agent_and_principal_scope(
        self, db: Database, fake_kv: FakeKVStore
    ) -> None:
        guest_p = Principal(subject="z:1", policy_ids=frozenset({"public"}), role_id="guest")
        vip_p = Principal(subject="z:2", policy_ids=frozenset({"public", "vip"}), role_id="vip")

        # Unchanged when role_version and agent_config_version are None or empty
        v_none = await resolve_answer_cache_version(fake_kv, db, guest_p)
        v_empty = await resolve_answer_cache_version(
            fake_kv, db, guest_p, role_version="", agent_config_version="   "
        )
        assert v_none == v_empty

        # Different principal cache_scope -> different version
        v_vip_scope = await resolve_answer_cache_version(fake_kv, db, vip_p)
        assert v_vip_scope != v_none

        # Different role_version -> different version even with same principal
        v_role_1 = await resolve_answer_cache_version(fake_kv, db, guest_p, role_version="role-v1")
        v_role_2 = await resolve_answer_cache_version(fake_kv, db, guest_p, role_version="role-v2")
        assert v_role_1 != v_none
        assert v_role_1 != v_role_2

        # Different agent_config_version -> different version
        v_agent_1 = await resolve_answer_cache_version(
            fake_kv, db, guest_p, role_version="role-v1", agent_config_version="agent-v1"
        )
        v_agent_2 = await resolve_answer_cache_version(
            fake_kv, db, guest_p, role_version="role-v1", agent_config_version="agent-v2"
        )
        assert v_agent_1 != v_role_1
        assert v_agent_1 != v_agent_2
