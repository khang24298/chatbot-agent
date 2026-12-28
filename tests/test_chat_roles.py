"""Unit tests for Chat Roles persistence store and pure policy-intersection resolver."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from app.custom_agents.types import AgentModelConfig, AgentRetrievalConfig
from app.roles import (
    DEFAULT_GUEST_ROLE_ID,
    ChannelUserRoleInput,
    ChatRole,
    ChatRoleInput,
    RoleInputError,
    build_role_prompt_notes,
    compute_effective_policy,
    delete_channel_user_role,
    delete_role,
    get_channel_user_role,
    get_role,
    get_role_usage_counts,
    list_channel_user_roles,
    list_roles,
    resolve_user_role,
    save_role,
    upsert_channel_user_role,
)
from app.storage.db import Database

T0 = datetime(2026, 12, 28, 10, 0, 0, tzinfo=UTC)
T1 = T0 + timedelta(minutes=5)


async def _create_kb(db: Database, kb_id: str, name: str | None = None) -> None:
    iso = T0.isoformat().replace("+00:00", "Z")
    await db.execute(
        """INSERT INTO knowledge_bases (id, name, description, created_at, updated_at)
           VALUES (?, ?, '', ?, ?)""",
        (kb_id, name or kb_id, iso, iso),
        commit=True,
    )


async def _create_channel(
    db: Database,
    conn_id: str,
    *,
    name: str = "Zalo OA",
    default_role_id: str = DEFAULT_GUEST_ROLE_ID,
) -> None:
    iso = T0.isoformat().replace("+00:00", "Z")
    await db.execute(
        """INSERT INTO channel_connections
             (id, adapter, name, enabled, credentials_json, disclosure, default_role_id,
              created_at, updated_at)
           VALUES (?, 'zalo', ?, 1, '{}', '', ?, ?, ?)""",
        (conn_id, name, default_role_id, iso, iso),
        commit=True,
    )


def _make_role(**overrides: object) -> ChatRole:
    defaults: dict[str, object] = {
        "id": "vip",
        "name": "VIP",
        "description": "",
        "is_system": False,
        "kb_access_mode": "allowlist",
        "knowledge_base_ids": ("public", "vip-docs"),
        "tools_mode": "inherit_agent",
        "allowed_tools": (),
        "handoff_rule": "inherit",
        "preferred_tier": "inherit",
        "allowed_route_ids": (),
        "rate_limit_per_10_min": None,
        "rate_limit_per_day": None,
        "can_use_cache": True,
        "instructions": "",
        "created_at": "2026-12-28T10:00:00Z",
        "updated_at": "2026-12-28T10:00:00Z",
    }
    defaults.update(overrides)
    return ChatRole(**defaults)  # type: ignore[arg-type]


class TestChatRoleStore:
    async def test_seeded_guest_role_and_ordering(self, db: Database) -> None:
        guest = await get_role(db, DEFAULT_GUEST_ROLE_ID)
        assert guest is not None
        assert guest.is_system is True
        assert guest.kb_access_mode == "all_agent_kbs"
        assert guest.tools_mode == "inherit_agent"
        assert guest.handoff_rule == "inherit"
        assert guest.can_use_cache is True

        await save_role(db, ChatRoleInput(id="zeta", name="Zeta"), now=T0)
        await save_role(db, ChatRoleInput(id="alpha", name="Alpha"), now=T0)

        roles = await list_roles(db)
        assert [r.id for r in roles] == ["guest", "alpha", "zeta"]

    async def test_create_slug_and_collision(self, db: Database) -> None:
        await _create_kb(db, "vip-docs", "VIP Docs")

        created = await save_role(
            db,
            ChatRoleInput(
                name="Khách hàng VIP",
                description="Ưu tiên hỗ trợ",
                kb_access_mode="allowlist",
                knowledge_base_ids=["public", "vip-docs"],
                tools_mode="allowlist",
                allowed_tools=["search_kb", "get_hot_data"],
                handoff_rule="always",
                preferred_tier="closer",
                allowed_route_ids=["route-pro", "route-fast"],
                rate_limit_per_10_min=50,
                rate_limit_per_day=300,
                can_use_cache=False,
                instructions="Ưu tiên giải quyết nhanh.",
            ),
            now=T0,
        )
        assert created is not None
        assert created.id == "khach-hang-vip"
        assert created.is_system is False
        assert created.knowledge_base_ids == ("public", "vip-docs")
        assert created.allowed_tools == ("get_hot_data", "search_kb")
        assert created.allowed_route_ids == ("route-pro", "route-fast")
        assert created.rate_limit_per_10_min == 50
        assert created.rate_limit_per_day == 300
        assert created.can_use_cache is False
        assert created.instructions == "Ưu tiên giải quyết nhanh."

        with pytest.raises(RoleInputError) as exc_info:
            await save_role(db, ChatRoleInput(name="Khách hàng VIP"), now=T0)
        assert exc_info.value.status_code == 409

    async def test_reject_internal_kb_and_missing_kb(self, db: Database) -> None:
        with pytest.raises(ValidationError, match="Internal documents"):
            ChatRoleInput(name="Staff", knowledge_base_ids=["internal"])

        # Defense-in-depth even if a model bypasses validation.
        bypassed = ChatRoleInput.model_construct(
            id="staff",
            name="Staff",
            description="",
            kb_access_mode="allowlist",
            knowledge_base_ids=["internal"],
            tools_mode="inherit_agent",
            allowed_tools=[],
            handoff_rule="inherit",
            preferred_tier="inherit",
            allowed_route_ids=[],
            rate_limit_per_10_min=None,
            rate_limit_per_day=None,
            can_use_cache=True,
            instructions="",
        )
        with pytest.raises(RoleInputError) as exc_info:
            await save_role(db, bypassed, now=T0)
        assert exc_info.value.status_code == 400

        with pytest.raises(RoleInputError) as missing_exc:
            await save_role(
                db, ChatRoleInput(id="partner", name="Partner", knowledge_base_ids=["nope"]), now=T0
            )
        assert missing_exc.value.status_code == 400
        assert "nope" in str(missing_exc.value)

    async def test_update_role_and_edit_guest_preserves_system_flag(self, db: Database) -> None:
        assert (
            await save_role(db, ChatRoleInput(name="Ghost"), role_id="does-not-exist", now=T0)
            is None
        )

        guest_before = await get_role(db, DEFAULT_GUEST_ROLE_ID)
        assert guest_before is not None

        updated = await save_role(
            db,
            ChatRoleInput(
                id="other-id-ignored",
                name="Khách vãng lai",
                kb_access_mode="allowlist",
                knowledge_base_ids=["public"],
                tools_mode="allowlist",
                allowed_tools=["search_kb"],
                handoff_rule="disabled",
                preferred_tier="fast",
                rate_limit_per_10_min=5,
                can_use_cache=True,
                instructions="Trả lời ngắn gọn.",
            ),
            role_id=DEFAULT_GUEST_ROLE_ID,
            now=T1,
        )
        assert updated is not None
        assert updated.id == DEFAULT_GUEST_ROLE_ID
        assert updated.is_system is True
        assert updated.kb_access_mode == "allowlist"
        assert updated.knowledge_base_ids == ("public",)
        assert updated.handoff_rule == "disabled"
        assert updated.version != guest_before.version

    async def test_delete_role_protections_and_usage_counts(self, db: Database) -> None:
        assert await delete_role(db, "missing") is False

        # Cannot delete system guest role.
        with pytest.raises(RoleInputError) as guest_exc:
            await delete_role(db, DEFAULT_GUEST_ROLE_ID)
        assert guest_exc.value.status_code == 409

        await _create_kb(db, "vip-docs")
        await save_role(
            db,
            ChatRoleInput(id="vip", name="VIP", knowledge_base_ids=["public", "vip-docs"]),
            now=T0,
        )
        await save_role(db, ChatRoleInput(id="staff", name="Staff"), now=T0)
        await _create_channel(db, "zalo-1", name="Zalo Main", default_role_id="vip")

        # Cannot delete when used as channel default_role_id.
        with pytest.raises(RoleInputError) as ch_exc:
            await delete_role(db, "vip")
        assert ch_exc.value.status_code == 409
        assert "Zalo Main" in str(ch_exc.value)

        # Assign staff override to a user.
        await upsert_channel_user_role(
            db,
            "zalo-1",
            "user_001",
            ChannelUserRoleInput(role_id="staff", display_name="Nguyễn A", note="Nhân viên"),
            updated_by="admin@local",
            now=T0,
        )

        counts = await get_role_usage_counts(db)
        assert counts["vip"] == {"channels": 1, "users": 0}
        assert counts["staff"] == {"channels": 0, "users": 1}
        assert counts["guest"]["users"] == 0

        # Cannot delete when assigned to a user.
        with pytest.raises(RoleInputError) as user_exc:
            await delete_role(db, "staff")
        assert user_exc.value.status_code == 409
        assert "1" in str(user_exc.value)

        # After removing user override, delete succeeds and cascades KB links.
        assert await delete_channel_user_role(db, "zalo-1", "user_001") is True
        assert await delete_role(db, "staff") is True
        assert await get_role(db, "staff") is None

    async def test_channel_user_roles_crud_and_filtering(self, db: Database) -> None:
        await _create_channel(db, "tg-1", name="Telegram Bot")
        await save_role(db, ChatRoleInput(id="vip", name="VIP"), now=T0)
        await save_role(db, ChatRoleInput(id="partner", name="Partner"), now=T0)

        # Validation errors for missing channel, missing role, blank user_id.
        with pytest.raises(RoleInputError) as no_conn:
            await upsert_channel_user_role(
                db,
                "no-such-conn",
                "u1",
                ChannelUserRoleInput(role_id="vip"),
                updated_by="a",
                now=T0,
            )
        assert no_conn.value.status_code == 404

        with pytest.raises(RoleInputError) as no_role:
            await upsert_channel_user_role(
                db, "tg-1", "u1", ChannelUserRoleInput(role_id="ghost"), updated_by="a", now=T0
            )
        assert no_role.value.status_code == 400

        with pytest.raises(RoleInputError) as blank_uid:
            await upsert_channel_user_role(
                db, "tg-1", "   ", ChannelUserRoleInput(role_id="vip"), updated_by="a", now=T0
            )
        assert blank_uid.value.status_code == 400

        first = await upsert_channel_user_role(
            db,
            "tg-1",
            "user_100",
            ChannelUserRoleInput(role_id="vip", display_name="Alice 100%", note="Initial"),
            updated_by="owner",
            now=T0,
        )
        assert first.role_id == "vip"
        assert first.created_at == first.updated_at

        # Upsert updates role while preserving created_at.
        updated = await upsert_channel_user_role(
            db,
            "tg-1",
            "user_100",
            ChannelUserRoleInput(role_id="partner", display_name="Alice 100%", note="Promoted"),
            updated_by="editor",
            now=T1,
        )
        assert updated.role_id == "partner"
        assert updated.created_at == first.created_at
        assert updated.updated_at > first.updated_at
        assert updated.updated_by == "editor"

        await upsert_channel_user_role(
            db,
            "tg-1",
            "user_200",
            ChannelUserRoleInput(role_id="vip", display_name="Bob"),
            updated_by="owner",
            now=T0,
        )

        fetched = await get_channel_user_role(db, "tg-1", "user_100")
        assert fetched == updated

        all_items = await list_channel_user_roles(db, "tg-1")
        assert [item.user_id for item in all_items] == ["user_100", "user_200"]

        by_role = await list_channel_user_roles(db, "tg-1", role_id="vip")
        assert [item.user_id for item in by_role] == ["user_200"]

        by_name = await list_channel_user_roles(db, "tg-1", query="100%")
        assert [item.user_id for item in by_name] == ["user_100"]

        by_uid = await list_channel_user_roles(db, "tg-1", query="USER_200")
        assert [item.user_id for item in by_uid] == ["user_200"]

        assert await delete_channel_user_role(db, "tg-1", "user_200") is True
        assert await delete_channel_user_role(db, "tg-1", "user_200") is False

    async def test_resolve_user_role_override_default_and_fallback(self, db: Database) -> None:
        await save_role(db, ChatRoleInput(id="customer", name="Customer"), now=T0)
        await save_role(db, ChatRoleInput(id="vip", name="VIP"), now=T0)
        await _create_channel(db, "zalo-2", default_role_id="customer")
        await upsert_channel_user_role(
            db,
            "zalo-2",
            "zalo_vip_9",
            ChannelUserRoleInput(role_id="vip"),
            updated_by="owner",
            now=T0,
        )

        # Explicit user override wins.
        role, source = await resolve_user_role(db, "zalo-2", "customer", "zalo_vip_9")
        assert role.id == "vip"
        assert source == "override"

        # Unknown user falls back to channel default.
        role, source = await resolve_user_role(db, "zalo-2", "customer", "zalo_other")
        assert role.id == "customer"
        assert source == "channel_default"

        # Anonymous (None / blank) uses channel default.
        role, source = await resolve_user_role(db, "zalo-2", "customer", None)
        assert role.id == "customer"
        assert source == "channel_default"

        role, source = await resolve_user_role(db, "zalo-2", "customer", "   ")
        assert role.id == "customer"
        assert source == "channel_default"

        # Missing default_role_id falls back to seeded 'guest'.
        role, source = await resolve_user_role(db, "zalo-2", "deleted-role", None)
        assert role.id == DEFAULT_GUEST_ROLE_ID
        assert source == "channel_default"


class TestEffectivePolicyResolver:
    def test_kb_policy_default_bot(self) -> None:
        role_all = _make_role(kb_access_mode="all_agent_kbs", knowledge_base_ids=("vip-docs",))
        pol_all = compute_effective_policy(
            role=role_all,
            role_source="channel_default",
            agent_kb_ids=None,
            agent_tools=None,
            agent_handoff_rule=None,
            agent_model_config=None,
            agent_retrieval_config=None,
        )
        assert pol_all.policy_ids == frozenset({"public"})

        role_allow = _make_role(
            kb_access_mode="allowlist",
            knowledge_base_ids=("public", "vip-docs", "internal"),
        )
        pol_allow = compute_effective_policy(
            role=role_allow,
            role_source="override",
            agent_kb_ids=None,
            agent_tools=None,
            agent_handoff_rule=None,
            agent_model_config=None,
            agent_retrieval_config=None,
        )
        assert pol_allow.policy_ids == frozenset({"public", "vip-docs"})
        assert "internal" not in pol_allow.policy_ids

    def test_kb_policy_custom_agent_intersection_and_internal_blocked(self) -> None:
        role_all = _make_role(kb_access_mode="all_agent_kbs", knowledge_base_ids=())
        pol_all = compute_effective_policy(
            role=role_all,
            role_source="channel_default",
            agent_kb_ids=("public", "vip-docs", "internal"),
            agent_tools=(),
            agent_handoff_rule="always",
            agent_model_config=None,
            agent_retrieval_config=None,
        )
        assert pol_all.policy_ids == frozenset({"public", "vip-docs"})

        role_allow = _make_role(
            kb_access_mode="allowlist",
            knowledge_base_ids=("vip-docs", "staff-docs", "internal"),
        )
        pol_inter = compute_effective_policy(
            role=role_allow,
            role_source="override",
            agent_kb_ids=("public", "vip-docs", "internal"),
            agent_tools=(),
            agent_handoff_rule="always",
            agent_model_config=None,
            agent_retrieval_config=None,
        )
        assert pol_inter.policy_ids == frozenset({"vip-docs"})

        # Disjoint sets yield empty frozenset (fail-closed).
        pol_empty = compute_effective_policy(
            role=_make_role(kb_access_mode="allowlist", knowledge_base_ids=("staff-docs",)),
            role_source="override",
            agent_kb_ids=("public",),
            agent_tools=(),
            agent_handoff_rule="always",
            agent_model_config=None,
            agent_retrieval_config=None,
        )
        assert pol_empty.policy_ids == frozenset()

    def test_tools_intersection(self) -> None:
        role_inherit = _make_role(tools_mode="inherit_agent", allowed_tools=("search_kb",))
        pol_inherit = compute_effective_policy(
            role=role_inherit,
            role_source="channel_default",
            agent_kb_ids=("public",),
            agent_tools=("get_hot_data", "web_search"),
            agent_handoff_rule="always",
            agent_model_config=None,
            agent_retrieval_config=None,
        )
        assert pol_inherit.allowed_tools is None

        role_allow = _make_role(
            tools_mode="allowlist",
            allowed_tools=("search_kb", "get_hot_data", "build_handoff_card"),
        )
        # Custom agent has get_hot_data + implicit search_kb, NOT build_handoff_card.
        pol_agent = compute_effective_policy(
            role=role_allow,
            role_source="override",
            agent_kb_ids=("public",),
            agent_tools=("get_hot_data", "web_search"),
            agent_handoff_rule="always",
            agent_model_config=None,
            agent_retrieval_config=None,
        )
        assert pol_agent.allowed_tools == frozenset({"search_kb", "get_hot_data"})

        # Default bot (agent_tools=None) uses role allowlist directly.
        pol_default = compute_effective_policy(
            role=role_allow,
            role_source="override",
            agent_kb_ids=None,
            agent_tools=None,
            agent_handoff_rule=None,
            agent_model_config=None,
            agent_retrieval_config=None,
        )
        assert pol_default.allowed_tools == frozenset(
            {"search_kb", "get_hot_data", "build_handoff_card"}
        )

    def test_handoff_rule_resolution(self) -> None:
        for role_rule, agent_rule, expected in [
            ("disabled", "always", "disabled"),
            ("disabled", None, "disabled"),
            ("always", "after_attempts", "always"),
            ("after_attempts", "always", "after_attempts"),
            ("inherit", "after_attempts", "after_attempts"),
            ("inherit", "always", "always"),
            ("inherit", None, None),
        ]:
            pol = compute_effective_policy(
                role=_make_role(handoff_rule=role_rule),
                role_source="channel_default",
                agent_kb_ids=None,
                agent_tools=None,
                agent_handoff_rule=agent_rule,  # type: ignore[arg-type]
                agent_model_config=None,
                agent_retrieval_config=None,
            )
            assert pol.handoff_rule == expected

    def test_routes_and_preferred_tier_resolution(self) -> None:
        # Both specify routes -> intersection preserving role order.
        pol_both = compute_effective_policy(
            role=_make_role(
                allowed_route_ids=("r-closer", "r-fast", "r-other"),
                preferred_tier="inherit",
            ),
            role_source="override",
            agent_kb_ids=("public",),
            agent_tools=(),
            agent_handoff_rule="always",
            agent_model_config=AgentModelConfig(
                route_ids=["r-fast", "r-closer"],
                preferred_tier="closer",
            ),
            agent_retrieval_config=None,
        )
        assert pol_both.allowed_route_ids == ("r-closer", "r-fast")
        assert pol_both.preferred_tier == "closer"

        # Role tier overrides agent tier; only role routes set.
        pol_role_only = compute_effective_policy(
            role=_make_role(allowed_route_ids=("r-fast",), preferred_tier="fast"),
            role_source="override",
            agent_kb_ids=("public",),
            agent_tools=(),
            agent_handoff_rule="always",
            agent_model_config=AgentModelConfig(route_ids=[], preferred_tier="closer"),
            agent_retrieval_config=None,
        )
        assert pol_role_only.allowed_route_ids == ("r-fast",)
        assert pol_role_only.preferred_tier == "fast"

        # Only agent routes set; agent tier auto -> None.
        pol_agent_only = compute_effective_policy(
            role=_make_role(allowed_route_ids=(), preferred_tier="inherit"),
            role_source="channel_default",
            agent_kb_ids=("public",),
            agent_tools=(),
            agent_handoff_rule="always",
            agent_model_config=AgentModelConfig(route_ids=["r-a", "r-b"], preferred_tier="auto"),
            agent_retrieval_config=None,
        )
        assert pol_agent_only.allowed_route_ids == ("r-a", "r-b")
        assert pol_agent_only.preferred_tier is None

        # Neither specifies routes -> empty tuple.
        pol_none = compute_effective_policy(
            role=_make_role(allowed_route_ids=(), preferred_tier="inherit"),
            role_source="channel_default",
            agent_kb_ids=None,
            agent_tools=None,
            agent_handoff_rule=None,
            agent_model_config=None,
            agent_retrieval_config=None,
        )
        assert pol_none.allowed_route_ids == ()
        assert pol_none.preferred_tier is None

    def test_cache_rate_limits_and_prompt_notes(self) -> None:
        role = _make_role(
            can_use_cache=True,
            rate_limit_per_10_min=20,
            rate_limit_per_day=100,
            instructions="  Chào hỏi trang trọng.  ",
        )
        pol_cache_off_by_agent = compute_effective_policy(
            role=role,
            role_source="override",
            agent_kb_ids=("public",),
            agent_tools=(),
            agent_handoff_rule="always",
            agent_model_config=None,
            agent_retrieval_config=AgentRetrievalConfig(semantic_cache_enabled=False),
        )
        assert pol_cache_off_by_agent.can_use_cache is False
        assert pol_cache_off_by_agent.rate_limit_per_10_min == 20
        assert pol_cache_off_by_agent.rate_limit_per_day == 100
        assert (
            pol_cache_off_by_agent.role_instructions
            == "## Chính sách cho vai trò hiện tại\nChào hỏi trang trọng."
        )

        pol_cache_off_by_role = compute_effective_policy(
            role=_make_role(can_use_cache=False, instructions="   "),
            role_source="override",
            agent_kb_ids=("public",),
            agent_tools=(),
            agent_handoff_rule="always",
            agent_model_config=None,
            agent_retrieval_config=AgentRetrievalConfig(semantic_cache_enabled=True),
        )
        assert pol_cache_off_by_role.can_use_cache is False
        assert pol_cache_off_by_role.role_instructions == ""
        assert build_role_prompt_notes(_make_role(instructions="")) == ""
