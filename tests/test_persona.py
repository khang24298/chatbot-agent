"""1-to-1 port of local-mcp-support-agent/test/persona.test.ts (store/schema/prompt/handoff).

HTTP /api/admin/persona endpoint assertions are wired in Phase 5.
"""

from __future__ import annotations

import re

import pytest
from pydantic import ValidationError

from app.agent.prompt import (
    GoldenExamplePromptItem,
    build_dynamic_user_turn,
    build_static_system_message,
    build_static_system_prefix,
)
from app.llm.factory import resolve_cache_key
from app.persona.store import (
    PERSONA_META_KEY,
    build_default_persona,
    clear_persona_cache,
    compute_persona_version,
    get_agent_persona,
    save_agent_persona,
)
from app.persona.types import (
    DEFAULT_ENTERPRISE_SALES_PRESET,
    DEFAULT_LOCAL_MCP_PERSONA_INPUT,
    AgentPersonaInput,
    GoldenDialogue,
    PersonaContacts,
)
from app.storage.db import Database
from app.tools.build_handoff_card import BuildHandoffCardArgs, create_static_handoff_card


class TestSalesPersonaStudioAndVietnamesePromptCaching:
    def test_validates_agent_persona_input_and_rejects_invalid_payloads(self) -> None:
        valid = AgentPersonaInput.model_validate(
            DEFAULT_LOCAL_MCP_PERSONA_INPUT.model_dump(by_alias=True)
        )
        assert valid.mode == "cost-saver"
        assert valid.brand_name == "Local MCP"

        preset = AgentPersonaInput.model_validate(
            DEFAULT_ENTERPRISE_SALES_PRESET.model_dump(by_alias=True)
        )
        assert preset.mode == "sales-pro"

        bad_payload = DEFAULT_LOCAL_MCP_PERSONA_INPUT.model_dump(by_alias=True)
        bad_payload["mode"] = "invalid-mode"
        bad_payload["viRegister"]["warmthLevel"] = 99
        with pytest.raises(ValidationError):
            AgentPersonaInput.model_validate(bad_payload)

    def test_produces_byte_identical_static_prefixes_for_vi_and_en_without_runtime_ids(
        self,
    ) -> None:
        persona = build_default_persona()
        vi1 = build_static_system_prefix(persona, "vi")
        vi2 = build_static_system_prefix(persona, "vi")
        en1 = build_static_system_prefix(persona, "en")
        en2 = build_static_system_prefix(persona, "en")

        assert vi1.encode("utf-8") == vi2.encode("utf-8")
        assert en1.encode("utf-8") == en2.encode("utf-8")
        assert vi1 != en1

        # Vietnamese prefix must be written in natural Vietnamese with register & banned phrases
        assert "chuyên viên tư vấn bán hàng" in vi1
        assert f'tự xưng "{persona.vi_register.bot_pronoun}"' in vi1
        assert f'gọi khách là "{persona.vi_register.user_pronoun}"' in vi1
        assert "Dưới đây là" in vi1
        assert "Hội thoại mẫu chuẩn giọng" in vi1

        # Zero runtime timestamps, UUIDs, session/request IDs
        for prefix in (vi1, en1):
            assert not re.search(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", prefix)
            assert not re.search(
                r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
                prefix,
                re.IGNORECASE,
            )
            assert not re.search(r"session[_-]?id\s*:", prefix, re.IGNORECASE)
            assert not re.search(r"request[_-]?id\s*:", prefix, re.IGNORECASE)

        sys_msg = build_static_system_message(persona, "vi")
        assert sys_msg.role == "system"
        assert sys_msg.content == vi1

    def test_rotates_persona_version_and_cache_key_on_pronoun_or_golden_dialogue_change(
        self,
    ) -> None:
        base = build_default_persona()
        key_base = resolve_cache_key("kb123", base.version, "vi")

        changed_pronoun = DEFAULT_LOCAL_MCP_PERSONA_INPUT.model_copy(
            update={
                "vi_register": DEFAULT_LOCAL_MCP_PERSONA_INPUT.vi_register.model_copy(
                    update={"bot_pronoun": "mình"}
                )
            }
        )
        changed_pronoun_version = compute_persona_version(changed_pronoun)
        assert changed_pronoun_version != base.version
        assert resolve_cache_key("kb123", changed_pronoun_version, "vi") != key_base

        changed_golden = DEFAULT_LOCAL_MCP_PERSONA_INPUT.model_copy(
            update={
                "golden_dialogues_vi": [
                    *DEFAULT_LOCAL_MCP_PERSONA_INPUT.golden_dialogues_vi,
                    GoldenDialogue(
                        user="Có xuất hóa đơn VAT không?",
                        assistant="Dạ bên em có hỗ trợ xuất hóa đơn ạ.",
                    ),
                ]
            }
        )
        changed_golden_version = compute_persona_version(changed_golden)
        assert changed_golden_version != base.version
        assert resolve_cache_key("kb123", changed_golden_version, "vi") != key_base

        # Backward-compatible 1-arg signature unchanged
        assert resolve_cache_key("kb123") == "local-mcp-support:kb123"

    def test_reads_contacts_and_templates_in_handoff_card_and_injects_sales_tags(self) -> None:
        custom_persona = build_default_persona().model_copy(
            update={
                "brand_name": "Acme Corp",
                "contacts": PersonaContacts(
                    zalo_phone="0901234567",
                    telegram_handle="@acmesupport",
                    support_email="sales@acme.vn",
                    handoff_templates_vi={
                        "buy_pro": "Đặt gói Acme Enterprise ngay qua Zalo",
                    },
                ),
            }
        )

        vi_card = create_static_handoff_card(
            BuildHandoffCardArgs(intent="buy_pro", summary="Team 30 nhân sự", lang="vi"),
            custom_persona,
        )
        assert vi_card.title == "Đặt gói Acme Enterprise ngay qua Zalo"
        assert vi_card.contact_value == "Zalo 0901234567"
        assert vi_card.contact_url == "https://zalo.me/0901234567"
        assert "[Acme Corp]" in vi_card.copy_text
        assert vi_card.secondary_channel is not None
        assert vi_card.secondary_channel["contactValue"] == "sales@acme.vn"

        turn = build_dynamic_user_turn(
            query="Giá cao quá em ơi",
            lang="vi",
            sales_guidance="Đồng cảm trước, làm rõ ROI và gợi ý dùng thử Free.",
            customer_memory='{"companySize":"team 25 người","needs":["cần xuất VAT"]}',
            golden_examples=[
                GoldenExamplePromptItem(
                    tag="objection",
                    question="Sao đắt thế?",
                    answer="Dạ em hiểu anh/chị cân nhắc chi phí ạ...",
                )
            ],
        )
        assert "<sales_guidance>" in turn
        assert "Đồng cảm trước" in turn
        assert "<customer_memory>" in turn
        assert "team 25 người" in turn
        assert "<golden_examples>" in turn
        assert 'tag="objection"' in turn

    @pytest.mark.asyncio
    async def test_persists_persona_in_sqlite_kb_meta_and_caches_in_process(
        self,
        db: Database,
    ) -> None:
        clear_persona_cache(db)

        # Default fallback when kb_meta has no persona row yet
        initial = await get_agent_persona(db)
        assert initial.mode == "cost-saver"
        assert initial.brand_name == "Local MCP"

        # Save updated persona in SQLite kb_meta
        updated_payload = DEFAULT_LOCAL_MCP_PERSONA_INPUT.model_dump(by_alias=True)
        updated_payload["mode"] = "sales-pro"
        updated_payload["viRegister"]["botPronoun"] = "bên em"

        saved = await save_agent_persona(db, updated_payload)
        assert saved.mode == "sales-pro"
        assert saved.vi_register.bot_pronoun == "bên em"
        assert saved.version != initial.version

        row = await db.fetchone("SELECT value FROM kb_meta WHERE key = ?", (PERSONA_META_KEY,))
        assert row is not None

        # Round-trip bypassing in-process cache
        reloaded = await get_agent_persona(db, bypass_cache=True)
        assert reloaded.version == saved.version
        assert reloaded.mode == "sales-pro"
        assert reloaded.vi_register.bot_pronoun == "bên em"

        # Saving default rotates version back
        saved2 = await save_agent_persona(db, DEFAULT_LOCAL_MCP_PERSONA_INPUT)
        assert saved2.version == initial.version
        assert saved2.version != saved.version


class TestAdminPersonaHttpRoutes:
    @pytest.mark.asyncio
    async def test_persona_routes_require_admin_bearer_auth_and_round_trip(
        self,
        db: Database,
    ) -> None:
        import httpx

        from app.main import create_app
        from app.storage.vector_store import SQLiteNumpyVectorStore
        from tests.conftest import FakeEmbeddingAdapter, FakeKVStore, make_test_config

        clear_persona_cache(db)
        cfg = make_test_config(ADMIN_API_KEY="phase5-admin-secret")
        app = create_app(
            config=cfg,
            db=db,
            kv=FakeKVStore(),
            vector_store=SQLiteNumpyVectorStore(db),
            embeddings=FakeEmbeddingAdapter(),
            enable_scheduler=False,
        )
        headers = {"Authorization": "Bearer phase5-admin-secret"}
        transport = httpx.ASGITransport(app=app)

        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 401 without Bearer token
            unauth_get = await client.get("/api/admin/persona")
            assert unauth_get.status_code == 401
            unauth_put = await client.put("/api/admin/persona", json={})
            assert unauth_put.status_code == 401

            # GET returns default persona + presets
            get_res = await client.get("/api/admin/persona", headers=headers)
            assert get_res.status_code == 200
            body = get_res.json()
            assert body["persona"]["mode"] == "cost-saver"
            assert "localMcp" in body["presets"]
            assert "enterpriseSales" in body["presets"]

            # PUT invalid payload -> 400
            bad_res = await client.put(
                "/api/admin/persona",
                headers=headers,
                json={"mode": "invalid-mode"},
            )
            assert bad_res.status_code == 400

            # PUT valid sales-pro persona -> 200 & persisted
            payload = DEFAULT_LOCAL_MCP_PERSONA_INPUT.model_dump(by_alias=True)
            payload["mode"] = "sales-pro"
            payload["brandName"] = "Acme Local MCP"
            put_res = await client.put("/api/admin/persona", headers=headers, json=payload)
            assert put_res.status_code == 200
            saved = put_res.json()
            assert saved["ok"] is True
            assert saved["persona"]["mode"] == "sales-pro"
            assert saved["persona"]["brandName"] == "Acme Local MCP"

            get_after = await client.get("/api/admin/persona", headers=headers)
            assert get_after.status_code == 200
            assert get_after.json()["persona"]["version"] == saved["persona"]["version"]
