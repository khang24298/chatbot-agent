"""Tests for Google Drive RS256 Service Account auth and incremental delta KB sync."""

from __future__ import annotations

import base64
import json
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import httpx
import pytest
import respx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from app.cache.exact_cache import EXACT_CACHE_KV_NAMESPACE, KV_KB_VERSION_KEY
from app.rag.gdrive_auth import (
    GOOGLE_TOKEN_URL,
    clear_gdrive_token_cache,
    create_service_account_jwt,
    resolve_gdrive_auth,
)
from app.rag.gdrive_sync import (
    GOOGLE_DOC_MIME,
    GDriveFile,
    compute_kb_version,
    is_supported_drive_file,
    sync_google_drive_kb,
)
from app.storage.db import Database
from app.storage.vector_store import SQLiteNumpyVectorStore
from tests.conftest import FakeKVStore


def _b64url_decode(segment: str) -> bytes:
    pad = "=" * ((4 - len(segment) % 4) % 4)
    return base64.urlsafe_b64decode(segment + pad)


class SpyEmbeddingAdapter:
    def __init__(self) -> None:
        self.provider = "local"
        self.model = "fake-e5"
        self.dimensions = 2
        self.embed_calls: list[list[str]] = []

    async def embed(self, texts: list[str]) -> list[list[float]]:
        self.embed_calls.append(list(texts))
        return [[idx + 0.1, 0.5] for idx, _ in enumerate(texts)]

    async def embed_one(self, text: str) -> list[float]:
        return (await self.embed([text]))[0]


class TestGoogleDriveAuth:
    def setup_method(self) -> None:
        clear_gdrive_token_cache()

    @respx.mock
    async def test_mints_verifiable_rs256_jwt_and_caches_access_token(self) -> None:
        private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ).decode("utf-8")
        escaped_pem = pem.replace("\n", "\\n")

        jwt_token = create_service_account_jwt(
            service_account_email="kb-sync@project.iam.gserviceaccount.com",
            private_key_pem=escaped_pem,
            now_seconds=1700000000,
        )

        parts = jwt_token.split(".")
        assert len(parts) == 3
        payload = json.loads(_b64url_decode(parts[1]).decode("utf-8"))
        assert payload["iss"] == "kb-sync@project.iam.gserviceaccount.com"
        assert payload["scope"] == "https://www.googleapis.com/auth/drive.readonly"
        assert payload["exp"] - payload["iat"] == 3600

        # Cryptographically verify signature with public key
        private_key.public_key().verify(
            _b64url_decode(parts[2]),
            f"{parts[0]}.{parts[1]}".encode("ascii"),
            padding.PKCS1v15(),
            hashes.SHA256(),
        )

        token_route = respx.post(GOOGLE_TOKEN_URL).mock(
            return_value=httpx.Response(
                200,
                json={"access_token": "ya29.test-token", "expires_in": 3600},
            )
        )

        async with httpx.AsyncClient() as client:
            auth1 = await resolve_gdrive_auth(
                service_account_email="kb-sync@project.iam.gserviceaccount.com",
                private_key_pem=escaped_pem,
                http_client=client,
                now_ms=lambda: 1700000000000,
            )
            auth2 = await resolve_gdrive_auth(
                service_account_email="kb-sync@project.iam.gserviceaccount.com",
                private_key_pem=escaped_pem,
                http_client=client,
                now_ms=lambda: 1700000500000,
            )

        assert auth1.mode == "service-account"
        assert auth1.headers["Authorization"] == "Bearer ya29.test-token"
        assert auth2.headers["Authorization"] == "Bearer ya29.test-token"
        assert token_route.call_count == 1  # served from in-process cache

    async def test_falls_back_to_api_key_and_rejects_missing_credentials(self) -> None:
        auth = await resolve_gdrive_auth(api_key="AIza-test-key")
        assert auth.mode == "api-key"
        assert auth.query_params["key"] == "AIza-test-key"
        assert auth.headers == {}

        with pytest.raises(ValueError, match=r"(?i)not configured"):
            await resolve_gdrive_auth()


class TestGoogleDriveDeltaSync:
    def test_computes_order_independent_kb_version_and_filters_supported_files(self) -> None:
        v1 = compute_kb_version(["bbb", "aaa"])
        v2 = compute_kb_version(["aaa", "bbb"])
        assert len(v1) == 12
        assert v1 == v2

        assert is_supported_drive_file(GDriveFile(id="1", name="FAQ", mime_type=GOOGLE_DOC_MIME))
        assert is_supported_drive_file(
            GDriveFile(id="2", name="pricing.md", mime_type="application/octet-stream")
        )
        assert is_supported_drive_file(GDriveFile(id="3", name="notes.txt", mime_type="text/plain"))
        assert not is_supported_drive_file(
            GDriveFile(id="4", name="photo.png", mime_type="image/png")
        )
        assert not is_supported_drive_file(
            GDriveFile(id="5", name="old.md", mime_type="text/markdown", trashed=True)
        )

    @respx.mock
    async def test_incremental_add_skip_modify_delete_fallback_and_force_sync(
        self,
        db: Database,
        fake_kv: FakeKVStore,
        vector_store: SQLiteNumpyVectorStore,
    ) -> None:
        embeddings = SpyEmbeddingAdapter()

        # Mutable mock Drive state
        drive_pages: list[dict[str, Any]] = []
        file_contents: dict[str, str] = {}
        fail_markdown_export: set[str] = set()
        fetched_urls: list[str] = []

        def handle_drive_request(request: httpx.Request) -> httpx.Response:
            url = str(request.url)
            fetched_urls.append(url)
            parsed = urlparse(url)
            qs = parse_qs(parsed.query)

            if parsed.path == "/drive/v3/files":
                page_token = qs.get("pageToken", [None])[0]
                page = drive_pages[1] if page_token else drive_pages[0]
                return httpx.Response(200, json=page)

            if parsed.path.startswith("/drive/v3/files/") and parsed.path.endswith("/export"):
                file_id = unquote(parsed.path.split("/")[4])
                mime = qs.get("mimeType", [""])[0]
                if mime == "text/markdown" and file_id in fail_markdown_export:
                    return httpx.Response(400, text="Export format unsupported")
                return httpx.Response(200, text=file_contents.get(file_id, ""))

            if parsed.path.startswith("/drive/v3/files/") and qs.get("alt", [None])[0] == "media":
                file_id = unquote(parsed.path.split("/")[4])
                return httpx.Response(200, text=file_contents.get(file_id, ""))

            return httpx.Response(404, text="Not found")

        respx.route(host="www.googleapis.com").mock(side_effect=handle_drive_request)

        async with httpx.AsyncClient() as client:
            # 1) Initial sync across 2 paginated pages: 1 Google Doc + 1 .md file
            drive_pages = [
                {
                    "files": [
                        {
                            "id": "doc-1",
                            "name": "Pricing Doc",
                            "mimeType": GOOGLE_DOC_MIME,
                            "modifiedTime": "2026-12-20T01:00:00Z",
                        },
                        {
                            "id": "img-skip",
                            "name": "logo.png",
                            "mimeType": "image/png",
                            "modifiedTime": "2026-12-20T01:00:00Z",
                        },
                    ],
                    "nextPageToken": "page-2",
                },
                {
                    "files": [
                        {
                            "id": "md-1",
                            "name": "04-faq-vi.md",
                            "mimeType": "text/markdown",
                            "modifiedTime": "2026-12-20T01:00:00Z",
                        }
                    ]
                },
            ]
            file_contents["doc-1"] = (
                "lang: bilingual\ncategory: pricing\n\n# Pricing\nPro is 20,000đ/month/device."
            )
            file_contents["md-1"] = "# FAQ\nLocal MCP runs on Windows, macOS, Linux, and WSL."

            sync1 = await sync_google_drive_kb(
                db,
                fake_kv,
                vector_store,
                embeddings,
                folder_id="folder-123",
                api_key="test-api-key",
                http_client=client,
            )
            assert sync1.auth_mode == "api-key"
            assert sync1.total_drive_files == 2
            assert sorted(sync1.added) == ["doc-1", "md-1"]
            assert sync1.modified == []
            assert sync1.deleted == []
            assert sync1.version_changed is True
            assert sync1.errors == []
            assert await vector_store.count("kb") == 2
            assert (
                await fake_kv.get(EXACT_CACHE_KV_NAMESPACE, KV_KB_VERSION_KEY) == sync1.kb_version
            )
            meta_row = await db.fetchone("SELECT value FROM kb_meta WHERE key = 'kb_version'")
            assert meta_row is not None and meta_row["value"] == sync1.kb_version

            # 2) Second sync with identical modifiedTime -> skips everything ($0)
            fetched_urls.clear()
            embeddings.embed_calls.clear()

            sync2 = await sync_google_drive_kb(
                db,
                fake_kv,
                vector_store,
                embeddings,
                folder_id="folder-123",
                api_key="test-api-key",
                http_client=client,
            )
            assert sorted(sync2.skipped) == ["doc-1", "md-1"]
            assert sync2.added == []
            assert sync2.modified == []
            assert sync2.deleted == []
            assert sync2.version_changed is False
            assert sync2.kb_version == sync1.kb_version
            assert embeddings.embed_calls == []
            assert not any("/export" in u or "alt=media" in u for u in fetched_urls)

            # 3) Third sync: modify doc-1, delete md-1, add doc-2 with text/plain fallback
            drive_pages = [
                {
                    "files": [
                        {
                            "id": "doc-1",
                            "name": "Pricing Doc",
                            "mimeType": GOOGLE_DOC_MIME,
                            "modifiedTime": "2026-12-20T02:00:00Z",
                        },
                        {
                            "id": "doc-2",
                            "name": "05-faq-en.txt",
                            "mimeType": GOOGLE_DOC_MIME,
                            "modifiedTime": "2026-12-20T02:00:00Z",
                        },
                    ]
                }
            ]
            file_contents["doc-1"] = (
                "lang: bilingual\ncategory: pricing\n\n# Pricing\nPro is 20,000đ/month. Setup is 100,000đ."
            )
            file_contents["doc-2"] = "English FAQ content about Gemini Connected Apps."
            fail_markdown_export.add("doc-2")
            embeddings.embed_calls.clear()
            fetched_urls.clear()

            sync3 = await sync_google_drive_kb(
                db,
                fake_kv,
                vector_store,
                embeddings,
                folder_id="folder-123",
                api_key="test-api-key",
                http_client=client,
            )
            assert sync3.added == ["doc-2"]
            assert sync3.modified == ["doc-1"]
            assert sync3.deleted == ["md-1"]
            assert sync3.vectors_deleted == 1
            assert sync3.version_changed is True
            assert sync3.kb_version != sync1.kb_version
            assert (
                await fake_kv.get(EXACT_CACHE_KV_NAMESPACE, KV_KB_VERSION_KEY) == sync3.kb_version
            )
            assert await vector_store.count("kb") == 2
            assert any("doc-2/export" in u and "text%2Fplain" in u for u in fetched_urls)

            # 4) Timestamp touched on doc-1 without changing content -> skips re-embed & keeps kb_version
            drive_pages = [
                {
                    "files": [
                        {
                            "id": "doc-1",
                            "name": "Pricing Doc",
                            "mimeType": GOOGLE_DOC_MIME,
                            "modifiedTime": "2026-12-20T03:00:00Z",
                        },
                        {
                            "id": "doc-2",
                            "name": "05-faq-en.txt",
                            "mimeType": GOOGLE_DOC_MIME,
                            "modifiedTime": "2026-12-20T02:00:00Z",
                        },
                    ]
                }
            ]
            embeddings.embed_calls.clear()

            sync4 = await sync_google_drive_kb(
                db,
                fake_kv,
                vector_store,
                embeddings,
                folder_id="folder-123",
                api_key="test-api-key",
                http_client=client,
            )
            assert sorted(sync4.skipped) == ["doc-1", "doc-2"]
            assert sync4.version_changed is False
            assert sync4.kb_version == sync3.kb_version
            assert embeddings.embed_calls == []

            # 5) Force sync re-embeds even when modifiedTime/content are unchanged
            sync5 = await sync_google_drive_kb(
                db,
                fake_kv,
                vector_store,
                embeddings,
                folder_id="folder-123",
                api_key="test-api-key",
                force=True,
                http_client=client,
            )
            assert sorted(sync5.modified) == ["doc-1", "doc-2"]
            assert sync5.version_changed is False
            assert len(embeddings.embed_calls) == 2
