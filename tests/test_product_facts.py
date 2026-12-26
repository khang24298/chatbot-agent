"""1-to-1 port of local-mcp-support-agent/test/product-facts.test.ts."""

from __future__ import annotations

import re
from pathlib import Path

import httpx
import pytest

from app.agent.product_facts import LAST_KNOWN_RELEASE, LastKnownRelease, is_local_mcp_brand
from app.agent.prompt import (
    OFFICIAL_FREE_GDRIVE_URL,
    OFFICIAL_SUPPORT_EMAIL,
    OFFICIAL_TELEGRAM_HANDLE,
    STATIC_SYSTEM_PREFIX,
    build_static_system_prefix,
)
from app.persona.store import build_default_persona, compute_persona_version
from app.persona.types import LastKnownReleaseOverride
from app.tools.get_latest_release import GetLatestReleaseArgs, execute_get_latest_release

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_no_source_claims_local_mcp_always_asks_for_approval() -> None:
    claim = re.compile(
        r"(?:Local MCP|hệ thống)[\s*]*(?:sẽ\s*)?luôn[\s*]*(?:dừng|chờ)|luôn (?:dừng )?chờ (?:khách )?(?:bấm )?duyệt|"
        r"always pauses? for",
        re.IGNORECASE,
    )
    files = [
        *(REPO_ROOT / "kb").rglob("*.md"),
        *(REPO_ROOT / "app").rglob("*.py"),
        REPO_ROOT / "evals/sales-behavior/dataset.json",
        REPO_ROOT / "evals/visme-sales-eval-60/dataset-60.json",
        REPO_ROOT / "evals/visme-sales-eval-60/holdout-20.json",
    ]
    hits = [str(f) for f in files if claim.search(f.read_text(encoding="utf-8"))]
    assert hits == []


class TestVietnameseProductFactsInSalesProPrompt:
    def test_includes_all_core_facts_in_vietnamese_prompt(self) -> None:
        prefix = build_static_system_prefix(build_default_persona(), "vi")
        for fact in [
            "0đ",
            OFFICIAL_FREE_GDRIVE_URL,
            "20.000đ/tháng/máy",
            "100.000đ/máy",
            "đúng 18 tool",
            "Delegate",
            "tiết kiệm đến x3 token",
            "<hot_data_context>",
            "KHÔNG đọc được ảnh",
            "72 giờ",
            "glibc >= 2.28",
            f"v{LAST_KNOWN_RELEASE.version}",
            OFFICIAL_TELEGRAM_HANDLE,
            OFFICIAL_SUPPORT_EMAIL,
            "ứng dụng AI quyết định có hỏi duyệt",
            "Local MCP không có bước hỏi duyệt riêng",
            "hoặc chạy lệnh terminal",
            "hóa đơn VAT",
        ]:
            assert fact in prefix
        assert "readOnlyHint" not in prefix
        assert "luôn dừng lại chờ" not in prefix

    def test_uses_persona_contacts_and_keeps_prefix_byte_stable_across_turns(self) -> None:
        persona = build_default_persona()
        custom = persona.model_copy(
            update={
                "contacts": persona.contacts.model_copy(update={"zalo_phone": "0901234567"}),
            }
        )
        prefix = build_static_system_prefix(custom, "vi")
        assert "nhắn Zalo 0901234567" in prefix
        assert build_static_system_prefix(custom, "vi") == prefix

    def test_does_not_inject_local_mcp_facts_for_other_brands(self) -> None:
        persona = build_default_persona().model_copy(update={"brand_name": "Acme Corp"})
        assert "Bảng sự thật sản phẩm" not in build_static_system_prefix(persona, "vi")
        assert is_local_mcp_brand("Local MCP") is True
        assert is_local_mcp_brand("Local MCP Reseller ABC") is False

    def test_unconfirmed_terms_are_neither_claimed_nor_denied_in_vietnamese(self) -> None:
        prefix = build_static_system_prefix(build_default_persona(), "vi")
        assert not re.search(r"chưa có chính sách[^\n]*(?:VAT|SLA)", prefix, re.IGNORECASE)
        unconfirmed = next(ln for ln in prefix.splitlines() if "Chưa được xác nhận" in ln)
        for term in ("hóa đơn VAT", "hợp đồng", "báo giá", "SLA", "người phụ trách", "tổng tiền"):
            assert term in unconfirmed
        known = next(ln for ln in prefix.splitlines() if "giá công bố duy nhất" in ln)
        for term in ("giảm giá", "trọn đời", "hoàn tiền", "miễn phí cài hộ"):
            assert term in known
            assert term not in unconfirmed

    def test_unconfirmed_terms_in_english_prefixes(self) -> None:
        for prefix in (
            STATIC_SYSTEM_PREFIX,
            build_static_system_prefix(build_default_persona(), "en"),
        ):
            unconfirmed = next(ln for ln in prefix.splitlines() if "NOT CONFIRMED" in ln)
            assert "VAT invoices" in unconfirmed
            assert "SLA" in unconfirmed
            assert "refunds" not in unconfirmed

    def test_other_brands_get_the_generic_rule_only(self) -> None:
        persona = build_default_persona().model_copy(update={"brand_name": "Acme Corp"})
        vi = build_static_system_prefix(persona, "vi")
        en = build_static_system_prefix(persona, "en")
        assert "không khẳng định là không có" in vi
        assert "never state that it does not exist" in en
        assert "Chưa được xác nhận" not in vi
        assert "NOT CONFIRMED" not in en

    def test_matches_kb_files_for_version_and_pricing(self) -> None:
        kb_truth = (REPO_ROOT / "kb" / "00-product-truth.md").read_text(encoding="utf-8")
        kb_pricing = (REPO_ROOT / "kb" / "01-pricing-and-plans.md").read_text(encoding="utf-8")
        kb_install = (REPO_ROOT / "kb" / "03-install-and-troubleshooting.md").read_text(
            encoding="utf-8"
        )
        kb_support_err = (REPO_ROOT / "kb" / "support" / "12-support-tra-cuu-loi.md").read_text(
            encoding="utf-8"
        )
        hot_changelog = (REPO_ROOT / "kb-hot" / "changelog.md").read_text(encoding="utf-8")
        hot_features = (REPO_ROOT / "kb-hot" / "features.md").read_text(encoding="utf-8")
        hot_issues = (REPO_ROOT / "kb-hot" / "known-issues.md").read_text(encoding="utf-8")

        # Tier 1 static KB bridges to Tier 2 hot-data
        assert "{{hot:changelog}}" in kb_truth
        assert "{{hot:features}}" in kb_truth
        assert "{{hot:features}}" in kb_pricing
        assert "{{hot:known-issues}}" in kb_install
        assert "{{hot:known-issues}}" in kb_support_err
        assert "20.000đ/tháng/máy" in kb_pricing
        assert "100.000đ/máy" in kb_pricing

        # Tier 2 hot-data owns live release/feature/known-issues details within char budget
        assert f"v{LAST_KNOWN_RELEASE.version}" in hot_changelog
        assert LAST_KNOWN_RELEASE.published_at in hot_changelog
        assert "18 core MCP tools" in hot_features
        assert "Delegate" in hot_features
        assert "CONFIG_ERROR" in hot_issues
        for doc in (hot_changelog, hot_features, hot_issues):
            assert len(doc) <= 4000

    @pytest.mark.asyncio
    async def test_allows_admin_persona_overrides_for_product_facts_and_last_known_release(
        self,
    ) -> None:
        base = build_default_persona()
        custom = base.model_copy(
            update={
                "brand_name": "Acme Corp",
                "product_facts_vi": "## 0. Bảng sự thật Acme\n- Gói Pro: 99.000đ/tháng",
                "product_facts_en": "## 0. Acme Product Facts\n- Pro plan: $4/month",
                "last_known_release": LastKnownReleaseOverride(
                    version="2.0.0",
                    published_at="2027-01-15",
                ),
            }
        )

        vi_prefix = build_static_system_prefix(custom, "vi")
        assert "Bảng sự thật Acme" in vi_prefix
        assert "99.000đ/tháng" in vi_prefix
        assert "Bảng sự thật sản phẩm" not in vi_prefix
        assert "20.000đ/tháng/máy" not in build_static_system_prefix(
            custom.model_copy(update={"golden_dialogues_vi": []}),
            "vi",
        )

        en_prefix = build_static_system_prefix(custom, "en")
        assert "Acme Product Facts" in en_prefix
        assert "$4/month" in en_prefix

        # Version hash rotates whenever facts or release override changes.
        assert compute_persona_version(custom) != compute_persona_version(base)

        # Default Local MCP facts also pick up lastKnownRelease when productFactsVi is omitted.
        release_only = base.model_copy(
            update={
                "last_known_release": LastKnownReleaseOverride(
                    version="1.9.9",
                    published_at="2027-02-01",
                ),
            }
        )
        assert "v1.9.9 (2027-02-01)" in build_static_system_prefix(release_only, "vi")

        # get_latest_release fallback honors lastKnownRelease override.
        class _FakeKV:
            async def get(self, namespace: str, key: str) -> str | None:
                return None

            async def put(
                self, namespace: str, key: str, value: str, *, ttl_seconds: int | None = None
            ) -> None:
                return None

        transport = httpx.MockTransport(lambda req: httpx.Response(500, text="nope"))
        async with httpx.AsyncClient(transport=transport) as client:
            rel = await execute_get_latest_release(
                GetLatestReleaseArgs(platform="windows"),
                kv=_FakeKV(),  # type: ignore[arg-type]
                manifest_url="https://example.com/manifest.json",
                http_client=client,
                last_known_release=LastKnownRelease(version="1.9.9", published_at="2027-02-01"),
            )

        assert rel["stale"] is True
        assert rel["version"] == "1.9.9"
        assert rel["publishedAt"] == "2027-02-01"
