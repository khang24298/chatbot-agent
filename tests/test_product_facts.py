"""1-to-1 port of local-mcp-support-agent/test/product-facts.test.ts."""

from __future__ import annotations

from pathlib import Path

from app.agent.product_facts import LAST_KNOWN_RELEASE, is_local_mcp_brand
from app.agent.prompt import (
    OFFICIAL_FREE_GDRIVE_URL,
    OFFICIAL_ZALO_PHONE,
    build_static_system_prefix,
)
from app.persona.store import build_default_persona

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestVietnameseProductFactsInSalesProPrompt:
    def test_includes_all_core_facts_in_vietnamese_prompt(self) -> None:
        prefix = build_static_system_prefix(build_default_persona(), "vi")
        for fact in [
            "0đ",
            OFFICIAL_FREE_GDRIVE_URL,
            "20.000đ/tháng/máy",
            "100.000đ/máy",
            "đúng 20 tool",
            "KHÔNG đọc được ảnh",
            "72 giờ",
            "glibc >= 2.38",
            f"v{LAST_KNOWN_RELEASE.version}",
            OFFICIAL_ZALO_PHONE,
            "luôn dừng lại chờ khách bấm duyệt",
            "hoặc chạy lệnh terminal",
            "hóa đơn VAT",
        ]:
            assert fact in prefix
        assert "readOnlyHint" not in prefix

    def test_uses_persona_contacts_and_keeps_prefix_byte_stable_across_turns(self) -> None:
        persona = build_default_persona()
        custom = persona.model_copy(
            update={
                "contacts": persona.contacts.model_copy(update={"zalo_phone": "0901234567"}),
            }
        )
        prefix = build_static_system_prefix(custom, "vi")
        assert "nhắn Zalo 0901234567" in prefix
        assert OFFICIAL_ZALO_PHONE not in prefix
        assert build_static_system_prefix(custom, "vi") == prefix

    def test_does_not_inject_local_mcp_facts_for_other_brands(self) -> None:
        persona = build_default_persona().model_copy(update={"brand_name": "Acme Corp"})
        assert "Bảng sự thật sản phẩm" not in build_static_system_prefix(persona, "vi")
        assert is_local_mcp_brand("Local MCP") is True
        assert is_local_mcp_brand("Local MCP Reseller ABC") is False

    def test_matches_kb_files_for_version_and_pricing(self) -> None:
        kb_truth = (REPO_ROOT / "kb" / "00-product-truth.md").read_text(encoding="utf-8")
        kb_pricing = (REPO_ROOT / "kb" / "01-pricing-and-plans.md").read_text(encoding="utf-8")

        assert f"`v{LAST_KNOWN_RELEASE.version}`" in kb_truth
        assert LAST_KNOWN_RELEASE.published_at in kb_truth
        assert "20 core MCP tools" in kb_truth
        assert "20.000đ/tháng/máy" in kb_pricing
        assert "100.000đ/máy" in kb_pricing
