"""HTTP API tests for Chat Roles, RBAC, Access Preview Simulator, and extended Admin endpoints."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
from httpx import ASGITransport, AsyncClient, MockTransport, Response

from app.channels.registry import WEBSITE, ChannelRegistry
from app.conversations.store import ConversationOrigin, record_conversation_turn
from app.hot_data.store import upsert_hot_data_source
from app.hot_data.types import UpsertHotDataSourceInput
from app.main import create_app
from app.roles.types import ALL_AGENT_TOOLS
from app.storage.db import Database
from tests.channel_harness import PigeonAdapter
from tests.conftest import FakeEmbeddingAdapter, FakeKVStore, make_test_config

ENV_HEADERS = {"Authorization": "Bearer super-secret-admin-key"}


@pytest.fixture
async def app_env(db: Database) -> AsyncIterator[tuple[AsyncClient, Database, FakeKVStore]]:
    kv = FakeKVStore()
    registry = ChannelRegistry([PigeonAdapter()])
    app = create_app(
        config=make_test_config(),
        db=db,
        kv=kv,
        embeddings=FakeEmbeddingAdapter(8),
        http_client=AsyncClient(transport=MockTransport(lambda _: Response(500))),
        enable_scheduler=False,
        channel_registry=registry,
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        yield client, db, kv


async def _make_key(client: AsyncClient, role: str) -> dict[str, str]:
    res = await client.post(
        "/api/admin/access/keys",
        headers=ENV_HEADERS,
        json={"name": f"{role}-key", "role": role},
    )
    assert res.status_code == 201, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


async def _create_pigeon_channel(
    client: AsyncClient,
    *,
    name: str = "Pigeon Channel",
    agent_id: str | None = None,
    default_role_id: str = "guest",
) -> dict:
    res = await client.post(
        "/api/admin/channels",
        headers=ENV_HEADERS,
        json={
            "adapter": "pigeon",
            "name": name,
            "agentId": agent_id,
            "defaultRoleId": default_role_id,
            "credentials": {"ring": "ring-123"},
        },
    )
    assert res.status_code == 201, res.text
    return res.json()["connection"]


class TestRolesRBAC:
    async def test_rbac_enforcement_for_all_admin_roles(
        self, app_env: tuple[AsyncClient, Database, FakeKVStore]
    ) -> None:
        client, _, _ = app_env
        owner_h = await _make_key(client, "owner")
        editor_h = await _make_key(client, "editor")
        agent_h = await _make_key(client, "agent")
        auditor_h = await _make_key(client, "auditor")

        conn = await _create_pigeon_channel(client)
        conn_id = conn["id"]

        # Read endpoints: all 4 admin roles get 200.
        for headers in (owner_h, editor_h, agent_h, auditor_h):
            assert (await client.get("/api/admin/roles", headers=headers)).status_code == 200
            assert (
                await client.get(f"/api/admin/channels/{conn_id}/user-roles", headers=headers)
            ).status_code == 200
            assert (
                await client.post(
                    "/api/admin/roles/preview",
                    headers=headers,
                    json={"connectionId": conn_id, "userId": "u-1"},
                )
            ).status_code == 200

        # Write endpoints: agent and auditor get 403.
        for headers in (agent_h, auditor_h):
            res = await client.post(
                "/api/admin/roles",
                headers=headers,
                json={"id": "vip", "name": "VIP"},
            )
            assert res.status_code == 403
            res = await client.put(
                "/api/admin/roles/guest",
                headers=headers,
                json={"name": "Guest"},
            )
            assert res.status_code == 403
            res = await client.delete("/api/admin/roles/guest", headers=headers)
            assert res.status_code == 403
            res = await client.put(
                f"/api/admin/channels/{conn_id}/user-roles/u-1",
                headers=headers,
                json={"roleId": "guest"},
            )
            assert res.status_code == 403
            res = await client.delete(
                f"/api/admin/channels/{conn_id}/user-roles/u-1",
                headers=headers,
            )
            assert res.status_code == 403

        # Write endpoints: editor and owner succeed.
        create_res = await client.post(
            "/api/admin/roles",
            headers=editor_h,
            json={"id": "vip", "name": "VIP"},
        )
        assert create_res.status_code == 201, create_res.text

        assign_res = await client.put(
            f"/api/admin/channels/{conn_id}/user-roles/u-1",
            headers=editor_h,
            json={"roleId": "vip", "displayName": "Alice"},
        )
        assert assign_res.status_code == 200, assign_res.text
        assert assign_res.json()["assignment"]["updatedBy"] == "editor-key"

        del_assign = await client.delete(
            f"/api/admin/channels/{conn_id}/user-roles/u-1",
            headers=owner_h,
        )
        assert del_assign.status_code == 200
        del_role = await client.delete("/api/admin/roles/vip", headers=owner_h)
        assert del_role.status_code == 200


class TestChatRolesCRUD:
    async def test_full_role_lifecycle_and_validation(
        self, app_env: tuple[AsyncClient, Database, FakeKVStore]
    ) -> None:
        client, _, _ = app_env

        # Initial list contains seeded guest role with usage counts and tools list.
        res = await client.get("/api/admin/roles", headers=ENV_HEADERS)
        assert res.status_code == 200
        body = res.json()
        assert body["tools"] == list(ALL_AGENT_TOOLS)
        assert [r["id"] for r in body["roles"]] == ["guest"]
        assert body["roles"][0]["isSystem"] is True
        assert body["roles"][0]["usage"]["channels"] >= 1  # website default

        # Reject internal policy.
        bad_internal = await client.post(
            "/api/admin/roles",
            headers=ENV_HEADERS,
            json={
                "id": "bad-role",
                "name": "Bad",
                "kbAccessMode": "allowlist",
                "knowledgeBaseIds": ["internal"],
            },
        )
        assert bad_internal.status_code == 400

        # Reject unknown tool.
        bad_tool = await client.post(
            "/api/admin/roles",
            headers=ENV_HEADERS,
            json={
                "id": "bad-tool",
                "name": "Bad Tool",
                "toolsMode": "allowlist",
                "allowedTools": ["drop_database"],
            },
        )
        assert bad_tool.status_code == 400

        # Reject unknown KB.
        bad_kb = await client.post(
            "/api/admin/roles",
            headers=ENV_HEADERS,
            json={
                "id": "bad-kb",
                "name": "Bad KB",
                "kbAccessMode": "allowlist",
                "knowledgeBaseIds": ["does-not-exist"],
            },
        )
        assert bad_kb.status_code == 400

        # Create a custom KB and a VIP role.
        kb_res = await client.post(
            "/api/admin/kb/bases",
            headers=ENV_HEADERS,
            json={"name": "VIP Docs", "description": "Exclusive VIP docs"},
        )
        assert kb_res.status_code == 201
        vip_kb = kb_res.json()["id"]

        created = await client.post(
            "/api/admin/roles",
            headers=ENV_HEADERS,
            json={
                "id": "vip",
                "name": "VIP Customer",
                "description": "Priority access",
                "kbAccessMode": "allowlist",
                "knowledgeBaseIds": ["public", vip_kb],
                "toolsMode": "allowlist",
                "allowedTools": ["search_kb", "build_handoff_card"],
                "handoffRule": "always",
                "preferredTier": "closer",
                "allowedRouteIds": ["route-pro"],
                "rateLimitPer10Min": 50,
                "rateLimitPerDay": 500,
                "canUseCache": False,
                "instructions": "Ưu tiên hỗ trợ khách VIP.",
            },
        )
        assert created.status_code == 201, created.text
        role = created.json()["role"]
        assert role["id"] == "vip"
        assert role["isSystem"] is False
        assert role["knowledgeBaseIds"] == sorted(["public", vip_kb])
        assert role["allowedTools"] == ["build_handoff_card", "search_kb"]
        assert role["rateLimitPer10Min"] == 50
        assert role["canUseCache"] is False

        # Duplicate ID -> 409.
        dup = await client.post(
            "/api/admin/roles",
            headers=ENV_HEADERS,
            json={"id": "vip", "name": "VIP Duplicate"},
        )
        assert dup.status_code == 409

        # Guest role is editable but cannot be deleted (409).
        edit_guest = await client.put(
            "/api/admin/roles/guest",
            headers=ENV_HEADERS,
            json={
                "name": "Khách vãng lai",
                "kbAccessMode": "allowlist",
                "knowledgeBaseIds": ["public"],
                "handoffRule": "after_attempts",
            },
        )
        assert edit_guest.status_code == 200, edit_guest.text
        assert edit_guest.json()["role"]["isSystem"] is True
        assert edit_guest.json()["role"]["kbAccessMode"] == "allowlist"

        del_guest = await client.delete("/api/admin/roles/guest", headers=ENV_HEADERS)
        assert del_guest.status_code == 409

        # Update missing role -> 404.
        missing = await client.put(
            "/api/admin/roles/nonexistent",
            headers=ENV_HEADERS,
            json={"name": "Nope"},
        )
        assert missing.status_code == 404

        # Role in use as channel default cannot be deleted -> 409.
        conn = await _create_pigeon_channel(client, default_role_id="vip")
        assert (await client.delete("/api/admin/roles/vip", headers=ENV_HEADERS)).status_code == 409

        # Revert channel default to guest, then assign user override -> still 409.
        upd_conn = await client.put(
            f"/api/admin/channels/{conn['id']}",
            headers=ENV_HEADERS,
            json={"name": conn["name"], "agentId": None, "defaultRoleId": "guest"},
        )
        assert upd_conn.status_code == 200
        await client.put(
            f"/api/admin/channels/{conn['id']}/user-roles/u-vip",
            headers=ENV_HEADERS,
            json={"roleId": "vip"},
        )
        assert (await client.delete("/api/admin/roles/vip", headers=ENV_HEADERS)).status_code == 409

        # Remove user override, then delete succeeds.
        assert (
            await client.delete(
                f"/api/admin/channels/{conn['id']}/user-roles/u-vip", headers=ENV_HEADERS
            )
        ).status_code == 200
        assert (await client.delete("/api/admin/roles/vip", headers=ENV_HEADERS)).status_code == 200
        assert (await client.delete("/api/admin/roles/vip", headers=ENV_HEADERS)).status_code == 404


class TestChannelsUserRolesAndPreview:
    async def test_channel_default_role_on_website_and_external(
        self, app_env: tuple[AsyncClient, Database, FakeKVStore]
    ) -> None:
        client, _, _ = app_env

        await client.post(
            "/api/admin/roles",
            headers=ENV_HEADERS,
            json={"id": "member", "name": "Member"},
        )
        agent_res = await client.post(
            "/api/admin/agents",
            headers=ENV_HEADERS,
            json={"name": "Sales Bot", "instructions": "Sell nicely."},
        )
        assert agent_res.status_code == 201
        agent_id = agent_res.json()["agent"]["id"]

        # Website updates both agentId and defaultRoleId.
        web_res = await client.put(
            f"/api/admin/channels/{WEBSITE}",
            headers=ENV_HEADERS,
            json={"name": "Website", "agentId": agent_id, "defaultRoleId": "member"},
        )
        assert web_res.status_code == 200, web_res.text
        web_conn = web_res.json()["connection"]
        assert web_conn["agentId"] == agent_id
        assert web_conn["defaultRoleId"] == "member"

        # External channel preserves both agentId and defaultRoleId.
        ext_conn = await _create_pigeon_channel(
            client, name="Zalo VIP", agent_id=agent_id, default_role_id="member"
        )
        assert ext_conn["agentId"] == agent_id
        assert ext_conn["defaultRoleId"] == "member"

        # Unknown defaultRoleId is rejected.
        bad = await client.put(
            f"/api/admin/channels/{ext_conn['id']}",
            headers=ENV_HEADERS,
            json={"name": "Zalo VIP", "agentId": agent_id, "defaultRoleId": "ghost-role"},
        )
        assert bad.status_code == 400

    async def test_user_role_assignments_search_and_crud(
        self, app_env: tuple[AsyncClient, Database, FakeKVStore]
    ) -> None:
        client, _, _ = app_env
        await client.post(
            "/api/admin/roles", headers=ENV_HEADERS, json={"id": "vip", "name": "VIP"}
        )
        await client.post(
            "/api/admin/roles", headers=ENV_HEADERS, json={"id": "staff", "name": "Staff"}
        )
        conn = await _create_pigeon_channel(client)
        cid = conn["id"]

        # 404 for unknown connection.
        assert (
            await client.get("/api/admin/channels/missing/user-roles", headers=ENV_HEADERS)
        ).status_code == 404

        # Upsert two assignments.
        r1 = await client.put(
            f"/api/admin/channels/{cid}/user-roles/zalo_100",
            headers=ENV_HEADERS,
            json={"roleId": "vip", "displayName": "Nguyen Van A", "note": "Gold tier"},
        )
        assert r1.status_code == 200
        assert r1.json()["assignment"]["roleId"] == "vip"

        r2 = await client.put(
            f"/api/admin/channels/{cid}/user-roles/zalo_200",
            headers=ENV_HEADERS,
            json={"roleId": "staff", "displayName": "Tran Thi B"},
        )
        assert r2.status_code == 200

        # List all, filter by q, filter by roleId.
        listing = (
            await client.get(f"/api/admin/channels/{cid}/user-roles", headers=ENV_HEADERS)
        ).json()
        assert listing["connectionId"] == cid
        assert listing["defaultRoleId"] == "guest"
        assert len(listing["assignments"]) == 2

        by_q = (
            await client.get(f"/api/admin/channels/{cid}/user-roles?q=nguyen", headers=ENV_HEADERS)
        ).json()
        assert [a["userId"] for a in by_q["assignments"]] == ["zalo_100"]

        by_role = (
            await client.get(
                f"/api/admin/channels/{cid}/user-roles?roleId=staff", headers=ENV_HEADERS
            )
        ).json()
        assert [a["userId"] for a in by_role["assignments"]] == ["zalo_200"]

        # Delete override -> 200, second delete -> 404.
        assert (
            await client.delete(
                f"/api/admin/channels/{cid}/user-roles/zalo_100", headers=ENV_HEADERS
            )
        ).status_code == 200
        assert (
            await client.delete(
                f"/api/admin/channels/{cid}/user-roles/zalo_100", headers=ENV_HEADERS
            )
        ).status_code == 404

    async def test_access_preview_simulator(
        self, app_env: tuple[AsyncClient, Database, FakeKVStore]
    ) -> None:
        client, db, kv = app_env

        vip_kb = (
            await client.post("/api/admin/kb/bases", headers=ENV_HEADERS, json={"name": "VIP KB"})
        ).json()["id"]

        # Create 3 hot-data sources: public (enabled), vip (enabled), vip-disabled (disabled).
        now = datetime(2026, 12, 28, tzinfo=UTC)
        await upsert_hot_data_source(
            db=db,
            kv=kv,
            source_id="hot-public",
            data=UpsertHotDataSourceInput(
                name="Public Promo",
                inputMode="file",
                inlineContent="Promo 10%",
                policyId="public",
                enabled=True,
            ),
            now=now,
        )
        await upsert_hot_data_source(
            db=db,
            kv=kv,
            source_id="hot-vip",
            data=UpsertHotDataSourceInput(
                name="VIP Price List",
                inputMode="file",
                inlineContent="VIP 50% off",
                policyId=vip_kb,
                enabled=True,
            ),
            now=now,
        )
        await upsert_hot_data_source(
            db=db,
            kv=kv,
            source_id="hot-vip-off",
            data=UpsertHotDataSourceInput(
                name="VIP Disabled",
                inputMode="file",
                inlineContent="Off",
                policyId=vip_kb,
                enabled=False,
            ),
            now=now,
        )

        # Restrict guest to public KB only and fast tier.
        await client.put(
            "/api/admin/roles/guest",
            headers=ENV_HEADERS,
            json={
                "name": "Guest",
                "kbAccessMode": "allowlist",
                "knowledgeBaseIds": ["public"],
                "toolsMode": "allowlist",
                "allowedTools": ["search_kb"],
                "handoffRule": "disabled",
                "preferredTier": "fast",
                "allowedRouteIds": ["route-fast"],
                "rateLimitPer10Min": 5,
                "rateLimitPerDay": 20,
            },
        )

        # Create VIP role with public + vip_kb, handoff always, closer tier, higher rate limit.
        await client.post(
            "/api/admin/roles",
            headers=ENV_HEADERS,
            json={
                "id": "vip",
                "name": "VIP",
                "kbAccessMode": "allowlist",
                "knowledgeBaseIds": ["public", vip_kb],
                "toolsMode": "allowlist",
                "allowedTools": ["search_kb", "build_handoff_card", "get_hot_data"],
                "handoffRule": "always",
                "preferredTier": "closer",
                "allowedRouteIds": ["route-pro", "route-fast"],
                "rateLimitPer10Min": 100,
                "rateLimitPerDay": 1000,
            },
        )

        # Create custom agent with both KBs, build_handoff_card + get_hot_data, and route-pro/route-fast.
        agent_id = (
            await client.post(
                "/api/admin/agents",
                headers=ENV_HEADERS,
                json={
                    "name": "Support Pro",
                    "instructions": "Help users.",
                    "tools": ["build_handoff_card", "get_hot_data"],
                    "knowledgeBaseIds": ["public", vip_kb],
                    "modelConfig": {
                        "routeIds": ["route-pro", "route-fast"],
                        "preferredTier": "auto",
                    },
                },
            )
        ).json()["agent"]["id"]

        conn = await _create_pigeon_channel(client, agent_id=agent_id, default_role_id="guest")
        cid = conn["id"]

        await client.put(
            f"/api/admin/channels/{cid}/user-roles/u-vip",
            headers=ENV_HEADERS,
            json={"roleId": "vip"},
        )

        # Preview for unassigned user -> guest (channel_default).
        guest_res = await client.post(
            "/api/admin/roles/preview",
            headers=ENV_HEADERS,
            json={"connectionId": cid, "userId": "u-guest"},
        )
        assert guest_res.status_code == 200, guest_res.text
        guest_data = guest_res.json()
        assert guest_data["connectionId"] == cid
        assert guest_data["agentId"] == agent_id
        assert guest_data["role"]["id"] == "guest"
        assert guest_data["roleSource"] == "channel_default"
        assert guest_data["principal"]["subject"] == f"{cid}:u-guest"
        assert guest_data["principal"]["roleId"] == "guest"
        assert guest_data["principal"]["assurance"] == "channel"
        assert guest_data["principal"]["policyIds"] == ["public"]
        assert guest_data["principal"]["cacheScope"]
        assert guest_data["executionPolicy"]["effectiveTools"] == ["search_kb"]
        assert guest_data["executionPolicy"]["effectiveHandoffRule"] == "disabled"
        assert guest_data["executionPolicy"]["effectiveRouteIds"] == ["route-fast"]
        assert guest_data["executionPolicy"]["rateLimitPer10Min"] == 5
        assert guest_data["executionPolicy"]["rateLimitPerDay"] == 20
        assert guest_data["effectiveHotDataIds"] == ["hot-public"]

        # Preview for VIP user -> vip (override).
        vip_res = await client.post(
            "/api/admin/roles/preview",
            headers=ENV_HEADERS,
            json={"connectionId": cid, "userId": "u-vip"},
        )
        assert vip_res.status_code == 200, vip_res.text
        vip_data = vip_res.json()
        assert vip_data["role"]["id"] == "vip"
        assert vip_data["roleSource"] == "override"
        assert vip_data["principal"]["policyIds"] == sorted(["public", vip_kb])
        assert vip_data["executionPolicy"]["effectiveTools"] == [
            "build_handoff_card",
            "get_hot_data",
            "search_kb",
        ]
        assert vip_data["executionPolicy"]["effectiveHandoffRule"] == "always"
        assert vip_data["executionPolicy"]["effectiveRouteIds"] == ["route-pro", "route-fast"]
        assert vip_data["executionPolicy"]["preferredTier"] == "closer"
        assert vip_data["executionPolicy"]["rateLimitPer10Min"] == 100
        assert sorted(vip_data["effectiveHotDataIds"]) == ["hot-public", "hot-vip"]

        # Missing connection -> 404.
        missing = await client.post(
            "/api/admin/roles/preview",
            headers=ENV_HEADERS,
            json={"connectionId": "no-such-conn", "userId": None},
        )
        assert missing.status_code == 404


class TestExtendedAgentsBasesAndConversations:
    async def test_agent_extended_config_and_isolated_vector_base(
        self, app_env: tuple[AsyncClient, Database, FakeKVStore]
    ) -> None:
        client, _, _ = app_env

        # Create KB with isolatedVector=True and custom embeddingModel.
        base_res = await client.post(
            "/api/admin/kb/bases",
            headers=ENV_HEADERS,
            json={
                "name": "Isolated VIP",
                "description": "Own vector namespace",
                "isolatedVector": True,
                "embeddingModel": "text-embedding-3-large",
            },
        )
        assert base_res.status_code == 201, base_res.text
        base_id = base_res.json()["id"]

        bases = (await client.get("/api/admin/kb/bases", headers=ENV_HEADERS)).json()["bases"]
        created_base = next(b for b in bases if b["id"] == base_id)
        assert created_base["vectorNamespace"] == f"kb:{base_id}"
        assert created_base["embeddingModel"] == "text-embedding-3-large"

        # Create & update Agent with modelConfig, retrievalConfig, persona.
        create_agent = await client.post(
            "/api/admin/agents",
            headers=ENV_HEADERS,
            json={
                "name": "Enterprise Bot",
                "instructions": "Be thorough.",
                "knowledgeBaseIds": [base_id],
                "modelConfig": {
                    "routeIds": ["route-pro"],
                    "preferredTier": "closer",
                    "decisionRouterMode": "heuristic",
                    "temperature": 0.2,
                    "maxTokens": 2048,
                },
                "retrievalConfig": {
                    "topK": 8,
                    "maxContextTokens": 2400,
                    "searchMode": "vector",
                    "semanticCacheEnabled": False,
                },
                "persona": {
                    "botPronoun": "tôi",
                    "userPronoun": "quý khách",
                    "warmthLevel": 2,
                    "useEmoji": "none",
                    "strictGuardrails": ["Không tiết lộ giá nội bộ"],
                },
            },
        )
        assert create_agent.status_code == 201, create_agent.text
        agent = create_agent.json()["agent"]
        assert agent["modelConfig"]["routeIds"] == ["route-pro"]
        assert agent["modelConfig"]["temperature"] == 0.2
        assert agent["retrievalConfig"]["topK"] == 8
        assert agent["retrievalConfig"]["searchMode"] == "vector"
        assert agent["retrievalConfig"]["semanticCacheEnabled"] is False
        assert agent["persona"]["botPronoun"] == "tôi"
        assert agent["persona"]["strictGuardrails"] == ["Không tiết lộ giá nội bộ"]

        # PUT updates the extended fields.
        upd_agent = await client.put(
            f"/api/admin/agents/{agent['id']}",
            headers=ENV_HEADERS,
            json={
                "name": "Enterprise Bot v2",
                "instructions": "Be thorough v2.",
                "knowledgeBaseIds": [base_id],
                "modelConfig": {"routeIds": ["route-fast"], "preferredTier": "fast"},
                "retrievalConfig": {"topK": 6, "searchMode": "fts"},
                "persona": {"botPronoun": "em", "userPronoun": "anh/chị"},
            },
        )
        assert upd_agent.status_code == 200, upd_agent.text
        updated = upd_agent.json()["agent"]
        assert updated["modelConfig"]["routeIds"] == ["route-fast"]
        assert updated["retrievalConfig"]["searchMode"] == "fts"
        assert updated["persona"]["botPronoun"] == "em"

        # GET /api/admin/agents includes all extended fields.
        listed = (await client.get("/api/admin/agents", headers=ENV_HEADERS)).json()["agents"]
        assert listed[0]["modelConfig"]["preferredTier"] == "fast"
        assert listed[0]["retrievalConfig"]["topK"] == 6
        assert listed[0]["persona"]["userPronoun"] == "anh/chị"

    async def test_conversations_include_external_user_and_effective_role(
        self, app_env: tuple[AsyncClient, Database, FakeKVStore]
    ) -> None:
        client, db, _ = app_env

        await client.post(
            "/api/admin/roles", headers=ENV_HEADERS, json={"id": "vip", "name": "VIP"}
        )
        conn = await _create_pigeon_channel(client, default_role_id="guest")
        cid = conn["id"]

        now = datetime(2026, 12, 28, tzinfo=UTC)
        await record_conversation_turn(
            db,
            session_id=f"{cid}:chat-1",
            lang="vi",
            user_message_id="u1",
            assistant_message_id="a1",
            user_content="Xin chào",
            image_count=0,
            assistant_content="Chào bạn",
            layer="l2",
            origin=ConversationOrigin(
                channel="pigeon",
                connection_id=cid,
                customer_name="Khách A",
                external_user_id="ext_user_1",
                role_id="guest",
            ),
            now=now,
        )

        # Before override: effectiveRoleId == guest (channel default).
        listing = (await client.get("/api/admin/conversations", headers=ENV_HEADERS)).json()
        [conv] = listing["conversations"]
        assert conv["externalUserId"] == "ext_user_1"
        assert conv["lastRoleId"] == "guest"
        assert conv["effectiveRoleId"] == "guest"

        # Assign VIP override -> effectiveRoleId immediately becomes vip in list & detail!
        await client.put(
            f"/api/admin/channels/{cid}/user-roles/ext_user_1",
            headers=ENV_HEADERS,
            json={"roleId": "vip"},
        )

        listing2 = (await client.get("/api/admin/conversations", headers=ENV_HEADERS)).json()
        assert listing2["conversations"][0]["effectiveRoleId"] == "vip"
        assert listing2["conversations"][0]["lastRoleId"] == "guest"

        detail = (
            await client.get(f"/api/admin/conversations/{cid}:chat-1", headers=ENV_HEADERS)
        ).json()
        assert detail["conversation"]["externalUserId"] == "ext_user_1"
        assert detail["conversation"]["lastRoleId"] == "guest"
        assert detail["conversation"]["effectiveRoleId"] == "vip"

        # Delete override -> effectiveRoleId reverts to guest.
        await client.delete(f"/api/admin/channels/{cid}/user-roles/ext_user_1", headers=ENV_HEADERS)
        detail2 = (
            await client.get(f"/api/admin/conversations/{cid}:chat-1", headers=ENV_HEADERS)
        ).json()
        assert detail2["conversation"]["effectiveRoleId"] == "guest"
