"""Hot-Data v2 unit & HTTP integration tests (1-to-1 parity with test/hot-data.test.ts)."""

from __future__ import annotations

import base64
import io
import json
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from app.agent.prompt import (
    STATIC_SYSTEM_PREFIX,
    build_dynamic_user_turn,
    build_static_system_message,
)
from app.hot_data import store as hot_store
from app.hot_data.parsers import (
    ParseOptions,
    assert_safe_hot_data_url,
    normalize_hot_data_url,
    parse_csv_to_hot_data,
    parse_json_to_hot_data,
    parse_xlsx_to_hot_data,
)
from app.hot_data.reader import read_hot_data_from_url
from app.hot_data.resolver import resolve_hot_data_for_turn
from app.hot_data.store import (
    apply_uploaded_hot_data,
    clear_hot_data_isolate_cache,
    delete_hot_data_source,
    sync_hot_data_source_from_url,
    upsert_hot_data_source,
)
from app.hot_data.types import UpsertHotDataSourceInput
from app.hot_data.webhook_adapters import compute_hmac_sha256_hex
from app.main import create_app
from app.rag.kb_admin import upsert_kb_doc
from app.storage.db import Database
from app.storage.vector_store import SQLiteNumpyVectorStore
from app.tools.get_hot_data import GetHotDataArgs, execute_get_hot_data
from tests.conftest import FakeEmbeddingAdapter, FakeKVStore, make_retrieved_chunk, make_test_config


def _make_minimal_xlsx(
    sheets: list[tuple[str, list[list[str]]]],
) -> bytes:
    """Build a valid minimal .xlsx ZIP archive in memory (no external deps)."""
    shared_strings: list[str] = []
    ss_index: dict[str, int] = {}

    def _ss_idx(val: str) -> int:
        if val not in ss_index:
            ss_index[val] = len(shared_strings)
            shared_strings.append(val)
        return ss_index[val]

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        sheet_tags: list[str] = []
        for idx, (sheet_name, rows) in enumerate(sheets, start=1):
            sheet_tags.append(f'<sheet name="{sheet_name}" sheetId="{idx}" r:id="rId{idx}"/>')
            row_xml_parts: list[str] = []
            for r_idx, row in enumerate(rows, start=1):
                cells: list[str] = []
                for c_idx, val in enumerate(row):
                    col_letter = chr(ord("A") + c_idx)
                    s_i = _ss_idx(val)
                    cells.append(f'<c r="{col_letter}{r_idx}" t="s"><v>{s_i}</v></c>')
                row_xml_parts.append(f'<row r="{r_idx}">{"".join(cells)}</row>')
            sheet_xml = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                f"<sheetData>{''.join(row_xml_parts)}</sheetData>"
                "</worksheet>"
            )
            zf.writestr(f"xl/worksheets/sheet{idx}.xml", sheet_xml)

        wb_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f"<sheets>{''.join(sheet_tags)}</sheets>"
            "</workbook>"
        )
        zf.writestr("xl/workbook.xml", wb_xml)

        si_tags = "".join(f"<si><t>{s}</t></si>" for s in shared_strings)
        ss_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f"{si_tags}</sst>"
        )
        zf.writestr("xl/sharedStrings.xml", ss_xml)

    return buf.getvalue()


class TestHotDataParsersAndSSRF:
    def test_normalizes_google_sheets_edit_and_pubhtml_and_github_blob_urls(self) -> None:
        sheet_edit = normalize_hot_data_url(
            "https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz/edit#gid=42"
        )
        assert "export?format=csv&gid=42" in sheet_edit.fetch_url
        assert sheet_edit.format_hint == "csv"

        sheet_pub = normalize_hot_data_url(
            "https://docs.google.com/spreadsheets/d/e/2PACX-1vTestSheetId/pubhtml?gid=7&single=true"
        )
        assert "/pub?" in sheet_pub.fetch_url
        assert "output=csv" in sheet_pub.fetch_url
        assert "gid=7" in sheet_pub.fetch_url

        gh = normalize_hot_data_url(
            "https://github.com/vietclans/local-mcp/blob/main/docs/pricing.md"
        )
        assert (
            gh.fetch_url
            == "https://raw.githubusercontent.com/vietclans/local-mcp/main/docs/pricing.md"
        )

    @pytest.mark.parametrize(
        "bad_url",
        [
            "http://example.com/data.csv",
            "https://localhost/data.csv",
            "https://127.0.0.1/secret.json",
            "https://10.0.0.5/internal.csv",
            "https://169.254.169.254/latest/meta-data/",
            "https://192.168.1.10/sheet.csv",
            "https://[::1]/local",
        ],
    )
    def test_ssrf_guard_blocks_non_https_and_private_ips(self, bad_url: str) -> None:
        with pytest.raises(ValueError):
            assert_safe_hot_data_url(bad_url)

    def test_parses_rfc4180_vietnamese_csv_to_markdown_table(self) -> None:
        csv_text = (
            "Gói,Giá,Ghi chú\n"
            'Cá nhân,"199,000đ","Hỗ trợ 1 máy,\ncập nhật miễn phí"\n'
            'Team,"599,000đ","Tối đa 5 thành viên"\n'
        )
        parsed = parse_csv_to_hot_data(csv_text)
        assert parsed.detected_format == "csv"
        assert parsed.row_count == 2
        assert "| Gói | Giá | Ghi chú |" in parsed.content
        assert "199,000đ" in parsed.content
        assert "599,000đ" in parsed.content

    def test_parses_xlsx_zip_xml_and_enforces_128kb_cap(self) -> None:
        xlsx_bytes = _make_minimal_xlsx(
            [
                ("Summary", [["Item", "Price"], ["Free", "0"]]),
                ("Pricing", [["Plan", "VND"], ["Pro", "299000"], ["Team", "799000"]]),
            ]
        )
        parsed = parse_xlsx_to_hot_data(xlsx_bytes, ParseOptions(sheet_name="Pricing"))
        assert parsed.detected_format == "xlsx"
        assert parsed.row_count == 2
        assert "| Plan | VND |" in parsed.content
        assert "299000" in parsed.content

        # Exceeds 128 KB upload cap
        oversized = b"PK\x03\x04" + b"A" * (130 * 1024)
        with pytest.raises(ValueError, match="128 KB"):
            parse_xlsx_to_hot_data(oversized)

    def test_parses_nested_jsonpath_to_markdown_table(self) -> None:
        raw_json = json.dumps(
            {
                "meta": {"updated": "2026-12-21"},
                "data": {
                    "promos": [
                        {"code": "TET2027", "discount": "25%", "status": "active"},
                        {"code": "EARLYBIRD", "discount": "15%", "status": "active"},
                    ]
                },
            }
        )
        parsed = parse_json_to_hot_data(raw_json, ParseOptions(json_path="data.promos"))
        assert parsed.detected_format == "json"
        assert parsed.row_count == 2
        assert "| code | discount | status |" in parsed.content
        assert "TET2027" in parsed.content

    @pytest.mark.asyncio
    async def test_reader_rejects_private_google_sheet_login_html(self) -> None:
        def _handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text="<!DOCTYPE html><html><head><title>Sign in - Google Accounts</title></head><body>accounts.google.com</body></html>",
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
            with pytest.raises(ValueError, match="private|login|HTML|Sign in|public"):
                await read_hot_data_from_url(
                    "https://docs.google.com/spreadsheets/d/1PrivateSheetId123456/edit",
                    http_client=client,
                )


class TestHotDataResolverAndTools:
    @pytest.mark.asyncio
    async def test_resolves_always_keyword_kb_ref_and_keeps_static_prefix_byte_identical(
        self,
        db: Database,
        fake_kv: FakeKVStore,
    ) -> None:
        clear_hot_data_isolate_cache()
        prefix_before = build_static_system_message().content
        assert prefix_before == STATIC_SYSTEM_PREFIX

        await upsert_hot_data_source(
            db=db,
            kv=fake_kv,
            source_id="flash-sale",
            data=UpsertHotDataSourceInput(
                name="Flash Sale Banner",
                inputMode="file",
                injectMode="always",
                tags=["promo"],
                priority=10,
                inlineContent="Giảm 20% gói Pro đến hết tháng 12.",
            ),
        )
        await upsert_hot_data_source(
            db=db,
            kv=fake_kv,
            source_id="pricing-sheet",
            data=UpsertHotDataSourceInput(
                name="Live Pricing Table",
                inputMode="file",
                injectMode="keyword",
                triggerKeywords=["bảng giá", "pricing"],
                tags=["pricing"],
                priority=20,
                inlineContent="| Plan | Price |\n| --- | --- |\n| Pro | 299k |",
            ),
        )
        await upsert_hot_data_source(
            db=db,
            kv=fake_kv,
            source_id="release-notes",
            data=UpsertHotDataSourceInput(
                name="Latest Release Notes",
                inputMode="file",
                injectMode="on-demand",
                tags=["release"],
                priority=30,
                inlineContent="### v2.4.0\nAdded Hot-Data v2 support.",
            ),
        )
        await upsert_hot_data_source(
            db=db,
            kv=fake_kv,
            source_id="extra-faq",
            data=UpsertHotDataSourceInput(
                name="Extra On-Demand FAQ",
                inputMode="file",
                injectMode="on-demand",
                tags=["faq"],
                priority=40,
                inlineContent="Support hours: 08:00-22:00 ICT.",
            ),
        )

        # Chunk with {{hot:release}} quick-attach marker
        rag_chunks = [
            make_retrieved_chunk(
                content="Xem chi tiết phiên bản mới tại {{hot:release}}.",
            )
        ]

        resolved = await resolve_hot_data_for_turn(
            db=db,
            query="Cho mình xem bảng giá gói Pro",
            lang="vi",
            rag_chunks=rag_chunks,
        )
        ids = [item.id for item in resolved.items]
        assert "flash-sale" in ids
        assert "release-notes" in ids
        assert "pricing-sheet" in ids
        assert "extra-faq" not in ids
        assert any(c.id == "extra-faq" for c in resolved.catalog)

        # Static prefix MUST remain byte-for-byte identical
        assert build_static_system_message().content == prefix_before

        # Dynamic user turn embeds hot_data_context + hot_data_catalog
        dyn = build_dynamic_user_turn(
            query="Cho mình xem bảng giá gói Pro",
            lang="vi",
            chunks=rag_chunks,
            hot_data=resolved,
        )
        assert "<hot_data_context>" in dyn
        assert "Flash Sale Banner" in dyn
        assert "<hot_data_catalog>" in dyn
        assert "extra-faq" in dyn

        # get_hot_data tool: list catalog & lookup by id/tag
        cat_res = await execute_get_hot_data(db, GetHotDataArgs())
        assert len(cat_res["items"]) >= 4
        assert "release" in cat_res["availableTags"]

        by_id = await execute_get_hot_data(db, GetHotDataArgs(id="extra-faq"))
        assert by_id["items"][0]["id"] == "extra-faq"
        assert "08:00-22:00" in by_id["items"][0]["content"]

        by_tag = await execute_get_hot_data(db, GetHotDataArgs(tag="release"))
        assert by_tag["items"][0]["id"] == "release-notes"


class TestHotDataAdminAndWebhookRoutes:
    @pytest.mark.asyncio
    async def test_admin_crud_preview_upload_and_webhook_adapters_with_hmac_and_idempotency(
        self,
        db: Database,
        fake_kv: FakeKVStore,
    ) -> None:
        clear_hot_data_isolate_cache()
        cfg = make_test_config(
            ADMIN_API_KEY="admin-hot-secret",
            HOT_DATA_WEBHOOK_SECRET="wh-secret-xyz",
        )
        vec = SQLiteNumpyVectorStore(db)
        app = create_app(
            config=cfg,
            db=db,
            kv=fake_kv,
            vector_store=vec,
            embeddings=FakeEmbeddingAdapter(),
            now=lambda: datetime(2026, 12, 21, 10, 0, 0, tzinfo=UTC),
            enable_scheduler=False,
        )
        admin_hdr = {"Authorization": "Bearer admin-hot-secret"}

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            # 1. Preview inline CSV
            r_prev = await client.post(
                "/api/admin/hot-data/preview",
                headers=admin_hdr,
                json={"inlineContent": "ColA,ColB\n1,2\n", "fileName": "test.csv"},
            )
            assert r_prev.status_code == 200
            assert r_prev.json()["detectedFormat"] == "csv"
            assert "| ColA | ColB |" in r_prev.json()["preview"]

            # 2. Create webhook source for Google Apps Script
            r_put = await client.put(
                "/api/admin/hot-data/live-stock",
                headers=admin_hdr,
                json={
                    "name": "Live Stock Sheet",
                    "inputMode": "webhook",
                    "injectMode": "always",
                    "tags": ["stock"],
                    "sourceConfig": {"webhookEnabled": True},
                },
            )
            assert r_put.status_code == 200
            v1 = r_put.json()["hotVersion"]

            # 3. Webhook unauthorized -> 401
            r_unauth = await client.post(
                "/api/hot-data/webhook/live-stock",
                json={"values": [["SKU", "Qty"], ["A1", 10]]},
            )
            assert r_unauth.status_code == 401

            # 4. Google Apps Script matrix push with HMAC-SHA256
            gas_body = json.dumps(
                {
                    "source": "google-sheets",
                    "headers": ["SKU", "Qty"],
                    "rows": [["MCP-PRO", 50], ["MCP-TEAM", 12]],
                }
            )
            sig = compute_hmac_sha256_hex("wh-secret-xyz", gas_body)
            r_gas = await client.post(
                "/api/hot-data/webhook/live-stock",
                headers={
                    "Content-Type": "application/json",
                    "X-HotData-Signature": f"sha256={sig}",
                },
                content=gas_body,
            )
            assert r_gas.status_code == 200
            gas_data = r_gas.json()
            assert gas_data["changed"] is True
            assert gas_data["adapter"] == "google-apps-script"
            assert gas_data["authMethod"] == "hmac"
            v2 = gas_data["hotVersion"]
            assert v2 != v1

            # 5. SHA-256 idempotency: identical push does not bump hotVersion
            r_gas_dup = await client.post(
                "/api/hot-data/webhook/live-stock",
                headers={
                    "Content-Type": "application/json",
                    "X-Webhook-Secret": "wh-secret-xyz",
                },
                content=gas_body,
            )
            assert r_gas_dup.status_code == 200
            assert r_gas_dup.json()["changed"] is False
            assert r_gas_dup.json()["hotVersion"] == v2

            # 6. GitHub Release prepend adapter with Bearer auth
            await client.put(
                "/api/admin/hot-data/changelog",
                headers=admin_hdr,
                json={
                    "name": "Changelog",
                    "inputMode": "webhook",
                    "injectMode": "on-demand",
                    "inlineContent": "### v2.0.0 (2026-11-01)\nInitial launch.",
                    "sourceConfig": {"webhookEnabled": True, "updateMode": "prepend"},
                },
            )
            r_gh = await client.post(
                "/api/hot-data/webhook/changelog",
                headers={
                    "Authorization": "Bearer wh-secret-xyz",
                    "X-GitHub-Event": "release",
                },
                json={
                    "release": {
                        "tag_name": "v2.5.0",
                        "name": "Docker Python Edition",
                        "published_at": "2026-12-21T08:00:00Z",
                        "body": "Full FastAPI + SQLite parity.",
                    }
                },
            )
            assert r_gh.status_code == 200
            assert r_gh.json()["adapter"] == "github-release"
            assert r_gh.json()["authMethod"] == "bearer"

            r_get = await client.get("/api/admin/hot-data/changelog", headers=admin_hdr)
            assert r_get.status_code == 200
            content = r_get.json()["cachedContent"]
            assert content.index("v2.5.0") < content.index("v2.0.0")

            # 7. Upload .xlsx via /upload
            xlsx_b64 = base64.b64encode(
                _make_minimal_xlsx([("Sheet1", [["Key", "Val"], ["Latency", "12ms"]])])
            ).decode("ascii")
            r_up = await client.post(
                "/api/admin/hot-data/live-stock/upload",
                headers=admin_hdr,
                json={"fileName": "metrics.xlsx", "contentBase64": xlsx_b64},
            )
            assert r_up.status_code == 200
            assert r_up.json()["detectedFormat"] == "xlsx"

            # 8. List & Delete
            r_list = await client.get("/api/admin/hot-data", headers=admin_hdr)
            assert r_list.status_code == 200
            assert len(r_list.json()["sources"]) == 2

            r_del = await client.delete("/api/admin/hot-data/live-stock", headers=admin_hdr)
            assert r_del.status_code == 200
            assert r_del.json()["deleted"] is True


class TestHotDataWritesAreDurable:
    async def test_every_write_commits_with_its_version_without_a_sqlite_kv(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """FakeKVStore stands in for Redis: no later KV write commits on SQLite's behalf."""
        path = tmp_path / "hot.db"
        kv = FakeKVStore()
        url_source = UpsertHotDataSourceInput.model_validate(
            {
                "name": "Giá",
                "inputMode": "url",
                "sourceConfig": {"url": "https://example.com/gia.csv"},
                "inlineContent": "cũ",
            }
        )

        async with Database(path) as db, Database(path) as reader:
            await db.migrate()

            async def _committed() -> tuple[dict[str, Any] | None, str | None]:
                assert db.conn.in_transaction is False
                row = await reader.fetchone("SELECT * FROM hot_data_sources WHERE id = 's'")
                meta = await reader.fetchone("SELECT value FROM kb_meta WHERE key = 'hot_version'")
                return row, meta["value"] if meta else None

            source, version = await upsert_hot_data_source(
                db=db, kv=kv, source_id="s", data=url_source
            )
            row, stored = await _committed()
            assert row is not None and row["cached_content"] == "cũ"
            assert stored == version

            async def _read(*_args: Any, **_kwargs: Any) -> Any:
                return SimpleNamespace(content="mới", detected_format="csv", row_count=1)

            monkeypatch.setattr(hot_store, "read_hot_data_from_url", _read)
            changed = await sync_hot_data_source_from_url(
                db=db, kv=kv, source=source, origin="manual"
            )
            row, stored = await _committed()
            assert changed.changed and row is not None and row["cached_content"] == "mới"
            assert stored == changed.hot_version != version

            async def _fail(*_args: Any, **_kwargs: Any) -> Any:
                raise RuntimeError("HTTP 503")

            monkeypatch.setattr(hot_store, "read_hot_data_from_url", _fail)
            await sync_hot_data_source_from_url(db=db, kv=kv, source=source, origin="cron")
            row, _ = await _committed()
            assert row is not None and row["last_error"] == "HTTP 503"

            await apply_uploaded_hot_data(
                db=db, kv=kv, source=source, data=b"tai len", file_name="a.txt"
            )
            row, _ = await _committed()
            assert row is not None and "tai len" in row["cached_content"]

            await delete_hot_data_source(db, kv, "s")
            row, stored = await _committed()
            assert row is None and stored == "h0"

    async def test_failed_version_bump_rolls_back_the_data_change(
        self, db: Database, fake_kv: FakeKVStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def _fail(*_args: Any) -> Any:
            raise RuntimeError("disk full")

        monkeypatch.setattr(hot_store, "_store_hot_version", _fail)
        data = UpsertHotDataSourceInput.model_validate(
            {"name": "Giá", "inputMode": "file", "inlineContent": "x"}
        )
        with pytest.raises(RuntimeError):
            await upsert_hot_data_source(db=db, kv=fake_kv, source_id="s", data=data)
        assert await db.fetchall("SELECT id FROM hot_data_sources") == []


class TestKbDocWritesAreAtomic:
    async def test_failed_chunk_insert_keeps_the_previous_document(
        self,
        db: Database,
        fake_kv: FakeKVStore,
        vector_store: SQLiteNumpyVectorStore,
        fake_embeddings: FakeEmbeddingAdapter,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        async def _upsert(content: str) -> Any:
            return await upsert_kb_doc(
                db,
                fake_kv,
                vector_store,
                fake_embeddings,
                source_id="d",
                name="d.md",
                lang="vi",
                category="pricing",
                content=content,
            )

        before = await _upsert("# A\n\nNội dung cũ")
        assert db.conn.in_transaction is False
        original = db.executemany

        async def _fail(sql: str, *args: Any, **kwargs: Any) -> Any:
            if "kb_chunks" in sql:
                raise RuntimeError("disk full")
            return await original(sql, *args, **kwargs)

        monkeypatch.setattr(db, "executemany", _fail)
        with pytest.raises(RuntimeError):
            await _upsert("# A\n\nNội dung mới")

        doc = await db.fetchone("SELECT raw_content FROM kb_documents WHERE source_id = 'd'")
        chunks = await db.fetchall("SELECT content FROM kb_chunks WHERE source_id = 'd'")
        meta = await db.fetchone("SELECT value FROM kb_meta WHERE key = 'kb_version'")
        assert doc is not None and "cũ" in doc["raw_content"]
        assert len(chunks) == 1 and "cũ" in chunks[0]["content"]
        assert meta == {"value": before.kb_version}
