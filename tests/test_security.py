"""1-to-1 port of Security Middleware Helpers from local-mcp-support-agent/test/security.test.ts."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
from datetime import UTC, datetime

import httpx
import pytest
import respx
from fastapi import Depends, FastAPI, Request

from app.security import middleware
from app.security.middleware import (
    TURNSTILE_VERIFY_URL,
    StrictCORSMiddleware,
    check_daily_token_budget,
    check_rate_limit,
    constant_time_equal,
    extract_client_ip,
    require_admin_auth,
    resolve_allowed_origin,
    sign_session_token,
    verify_admin_auth,
    verify_session_token,
    verify_turnstile_token,
)
from app.storage.db import Database
from app.storage.kv_store import SQLiteKVStore
from tests.conftest import FakeKVStore, make_test_config


class TestSecurityMiddlewareHelpers:
    def test_validates_cors_allowlist_strictly_and_allows_same_origin(self) -> None:
        allowed = ["https://local-mcp.vietclans.org", "http://localhost:3000"]
        assert (
            resolve_allowed_origin("https://local-mcp.vietclans.org", allowed)
            == "https://local-mcp.vietclans.org"
        )
        assert resolve_allowed_origin("http://localhost:3000/", allowed) == "http://localhost:3000"
        assert resolve_allowed_origin("http://evil.localhost:9999", allowed) is None

        # Same-origin matches request_url origin even if not in ALLOWED_ORIGINS
        service_origin = "https://support.localhost:8443"
        service_url = f"{service_origin}/api/admin/routing"
        assert resolve_allowed_origin(service_origin, allowed, service_url) == service_origin

        # Different scheme, port, or subdomain must still be rejected
        assert resolve_allowed_origin("http://support.localhost:8443", allowed, service_url) is None
        assert (
            resolve_allowed_origin("https://support.localhost:9443", allowed, service_url) is None
        )
        assert resolve_allowed_origin("https://evil.localhost:8443", allowed, service_url) is None
        assert resolve_allowed_origin("null", allowed, service_url) is None
        assert resolve_allowed_origin("http://evil.localhost", allowed, "not-a-valid-url") is None

    def test_performs_constant_time_comparison_and_fail_closed_admin_key_check(self) -> None:
        assert constant_time_equal("abc123", "abc123") is True
        assert constant_time_equal("abc123", "abc124") is False
        assert constant_time_equal("abc", "abc123") is False

        assert verify_admin_auth("Bearer my-key", "my-key") is True
        assert verify_admin_auth("Bearer wrong-key", "my-key") is False
        assert verify_admin_auth("Bearer my-key", None) is False
        assert verify_admin_auth("Basic my-key", "my-key") is False

    def test_signs_verifies_rejects_tampered_and_expires_hmac_1h_session_tokens(self) -> None:
        now_ms = int(datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC).timestamp() * 1000)
        signed = sign_session_token(
            secret="hmac-secret",
            lang="vi",
            ttl_seconds=3600,
            now_ms=now_ms,
        )
        assert signed.expires_in == 3600

        valid = verify_session_token(
            token=signed.token,
            secret="hmac-secret",
            now_ms=now_ms + 1000,
        )
        assert valid is not None
        assert valid.lang == "vi"

        # Tampered payload
        _, sig = signed.token.split(".")
        tampered_payload = (
            base64.urlsafe_b64encode(
                json.dumps({"sid": "hack", "lang": "en", "iat": 1, "exp": 9999999999}).encode(
                    "utf-8"
                )
            )
            .rstrip(b"=")
            .decode("ascii")
        )
        tampered = f"{tampered_payload}.{sig}"
        assert verify_session_token(token=tampered, secret="hmac-secret", now_ms=now_ms) is None

        # Expired (nowSec == exp -> expired)
        assert (
            verify_session_token(
                token=signed.token,
                secret="hmac-secret",
                now_ms=now_ms + 3600 * 1000 + 1,
            )
            is None
        )

    @respx.mock
    async def test_verifies_turnstile_tokens_and_skips_cleanly_when_secret_unset(self) -> None:
        skipped = await verify_turnstile_token(secret_key=None, token=None)
        assert skipped.ok is True
        assert skipped.skipped is True

        missing = await verify_turnstile_token(secret_key="ts-secret", token="")
        assert missing.ok is False
        assert missing.reason == "missing_turnstile_token"

        route_ok = respx.post(TURNSTILE_VERIFY_URL).mock(
            return_value=httpx.Response(200, json={"success": True})
        )
        pass_res = await verify_turnstile_token(
            secret_key="ts-secret",
            token="valid-token",
            remote_ip="1.2.3.4",
        )
        assert pass_res.ok is True
        assert route_ok.called

        respx.post(TURNSTILE_VERIFY_URL).mock(
            return_value=httpx.Response(
                200,
                json={"success": False, "error-codes": ["invalid-input-response"]},
            )
        )
        fail_res = await verify_turnstile_token(
            secret_key="ts-secret",
            token="bad-token",
        )
        assert fail_res.ok is False
        assert fail_res.error_codes is not None
        assert "invalid-input-response" in fail_res.error_codes

    async def test_enforces_per_ip_15_per_10m_and_40_per_day_kv_rate_limits(
        self, fake_kv: FakeKVStore
    ) -> None:
        base_ms = int(datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC).timestamp() * 1000)

        # Exhaust 10-minute window (15 allowed)
        for _ in range(15):
            r = await check_rate_limit(
                kv=fake_kv,
                ip="203.0.113.10",
                limit_per_10_min=15,
                limit_per_day=40,
                now_ms=base_ms,
            )
            assert r.allowed is True

        blocked_10m = await check_rate_limit(
            kv=fake_kv,
            ip="203.0.113.10",
            limit_per_10_min=15,
            limit_per_day=40,
            now_ms=base_ms,
        )
        assert blocked_10m.allowed is False
        assert blocked_10m.window == "10m"
        assert blocked_10m.retry_after_seconds > 0

        # Advance 11 minutes -> 15 more allowed (total 30/40)
        for _ in range(15):
            r = await check_rate_limit(
                kv=fake_kv,
                ip="203.0.113.10",
                limit_per_10_min=15,
                limit_per_day=40,
                now_ms=base_ms + 11 * 60_000,
            )
            assert r.allowed is True

        # Advance another 11 minutes -> 10 more allowed (total 40/40), 41st blocked by day limit
        for _ in range(10):
            r = await check_rate_limit(
                kv=fake_kv,
                ip="203.0.113.10",
                limit_per_10_min=15,
                limit_per_day=40,
                now_ms=base_ms + 22 * 60_000,
            )
            assert r.allowed is True

        blocked_day = await check_rate_limit(
            kv=fake_kv,
            ip="203.0.113.10",
            limit_per_10_min=15,
            limit_per_day=40,
            now_ms=base_ms + 22 * 60_000,
        )
        assert blocked_day.allowed is False
        assert blocked_day.window == "day"
        assert blocked_day.retry_after_seconds > 0

    async def test_trips_daily_token_budget_circuit_breaker_when_used_ge_budget(
        self, db: Database
    ) -> None:
        now = datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)
        await db.execute(
            """
            INSERT INTO daily_usage_metrics (day, input_tokens, output_tokens)
            VALUES (?, ?, ?)
            """,
            ("2026-12-20", 450_000, 60_000),
            commit=True,
        )

        status = await check_daily_token_budget(
            db=db,
            daily_token_budget=500_000,
            now=now,
        )
        assert status.exceeded is True
        assert status.used_tokens == 510_000

    async def test_fastapi_cors_middleware_and_admin_guard_status_codes(self) -> None:
        cfg_ok = make_test_config(ADMIN_API_KEY="my-secret-admin")
        cfg_unset = make_test_config(ADMIN_API_KEY=None)

        app = FastAPI()
        app.add_middleware(StrictCORSMiddleware, allowed_origins=cfg_ok.allowed_origins)

        @app.get("/ping")
        async def ping() -> dict[str, str]:
            return {"status": "ok"}

        def _guard_ok(request: Request) -> None:
            require_admin_auth(request, cfg_ok)

        def _guard_unset(request: Request) -> None:
            require_admin_auth(request, cfg_unset)

        @app.get("/admin-ok", dependencies=[Depends(_guard_ok)])
        async def admin_ok() -> dict[str, bool]:
            return {"ok": True}

        @app.get("/admin-unset", dependencies=[Depends(_guard_unset)])
        async def admin_unset() -> dict[str, bool]:
            return {"ok": True}

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # Allowed origin
            r_ok = await client.get("/ping", headers={"Origin": "https://local-mcp.vietclans.org"})
            assert r_ok.status_code == 200
            assert r_ok.headers["access-control-allow-origin"] == "https://local-mcp.vietclans.org"

            # Disallowed origin -> 403
            r_bad = await client.get("/ping", headers={"Origin": "http://evil.localhost:9999"})
            assert r_bad.status_code == 403

            # Admin guard: unset -> 503, wrong -> 401, valid -> 200
            assert (await client.get("/admin-unset")).status_code == 503
            assert (await client.get("/admin-ok")).status_code == 401
            assert (
                await client.get("/admin-ok", headers={"Authorization": "Bearer wrong"})
            ).status_code == 401
            assert (
                await client.get("/admin-ok", headers={"Authorization": "Bearer my-secret-admin"})
            ).status_code == 200


TRUSTED = ["172.18.0.0/16", "10.0.0.5", "fd00::/8"]


class TestExtractClientIp:
    @pytest.mark.parametrize(
        ("headers", "peer", "expected"),
        [
            # Untrusted peer: every forwarded header is ignored.
            ({"X-Forwarded-For": "1.1.1.1"}, "203.0.113.9", "203.0.113.9"),
            ({"CF-Connecting-IP": "1.1.1.1"}, "203.0.113.9", "203.0.113.9"),
            ({"X-Real-IP": "1.1.1.1"}, "203.0.113.9", "203.0.113.9"),
            # Trusted peer: rightmost untrusted hop wins, forged left entries lose.
            ({"X-Forwarded-For": "6.6.6.6, 198.51.100.7"}, "172.18.0.1", "198.51.100.7"),
            ({"X-Forwarded-For": "6.6.6.6, 198.51.100.7, 10.0.0.5"}, "172.18.0.1", "198.51.100.7"),
            ({"X-Forwarded-For": "172.18.0.9, 10.0.0.5"}, "172.18.0.1", "172.18.0.9"),
            ({"CF-Connecting-IP": "198.51.100.7"}, "172.18.0.1", "198.51.100.7"),
            # A non-Cloudflare proxy forwards a forged CF header untouched.
            (
                {"CF-Connecting-IP": "6.6.6.6", "X-Forwarded-For": "198.51.100.7"},
                "172.18.0.1",
                "198.51.100.7",
            ),
            # Invalid values are never used, nor is anything left of them.
            ({"X-Forwarded-For": "6.6.6.6, garbage"}, "172.18.0.1", "172.18.0.1"),
            ({"CF-Connecting-IP": "garbage"}, "172.18.0.1", "172.18.0.1"),
            # IPv6, IPv4-mapped IPv6 and ports.
            ({"X-Forwarded-For": "2001:db8::7"}, "fd00::1", "2001:db8::7"),
            ({"X-Forwarded-For": "[2001:db8::7]:4711"}, "fd00::1", "2001:db8::7"),
            ({"X-Forwarded-For": "198.51.100.7:4711"}, "172.18.0.1", "198.51.100.7"),
            ({"X-Forwarded-For": "::ffff:198.51.100.7"}, "::ffff:172.18.0.1", "198.51.100.7"),
            ({}, "::ffff:203.0.113.9", "203.0.113.9"),
            ({}, None, "unknown"),
            ({"X-Forwarded-For": "1.1.1.1"}, "not-an-ip", "unknown"),
        ],
    )
    def test_resolves_client_ip(
        self, headers: dict[str, str], peer: str | None, expected: str
    ) -> None:
        assert extract_client_ip(headers, peer, TRUSTED) == expected

    def test_joins_repeated_xff_header_lines(self) -> None:
        headers = httpx.Headers(
            [("X-Forwarded-For", "6.6.6.6"), ("X-Forwarded-For", "198.51.100.7")]
        )
        assert extract_client_ip(headers, "10.0.0.5", TRUSTED) == "198.51.100.7"

    def test_warns_once_about_headers_from_untrusted_peer(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setattr(middleware, "_untrusted_proxy_warned", False)
        with caplog.at_level(logging.WARNING, logger=middleware.__name__):
            extract_client_ip({}, "172.17.0.1")
            # uvicorn already swapped the loopback proxy for the client: nothing to warn about.
            extract_client_ip({"X-Forwarded-For": "198.51.100.7"}, "198.51.100.7")
            assert caplog.records == []
            for _ in range(3):
                extract_client_ip({"X-Forwarded-For": "198.51.100.7"}, "172.17.0.1")
        assert len(caplog.records) == 1
        assert "TRUSTED_PROXIES" in caplog.text


class TestRateLimitConcurrency:
    @pytest.mark.parametrize(("per_10m", "per_day"), [(5, 100), (100, 5)])
    async def test_concurrent_requests_cannot_exceed_limit(
        self, db: Database, per_10m: int, per_day: int
    ) -> None:
        kv = SQLiteKVStore(db)
        now_ms = int(datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC).timestamp() * 1000)

        results = await asyncio.gather(
            *(
                check_rate_limit(
                    kv=kv,
                    ip="203.0.113.10",
                    limit_per_10_min=per_10m,
                    limit_per_day=per_day,
                    now_ms=now_ms,
                )
                for _ in range(30)
            )
        )
        assert sum(r.allowed for r in results) == 5

    async def test_blocked_requests_do_not_consume_daily_quota(self, fake_kv: FakeKVStore) -> None:
        now_ms = int(datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC).timestamp() * 1000)
        results = [
            await check_rate_limit(
                kv=fake_kv, ip="1.2.3.4", limit_per_10_min=2, limit_per_day=10, now_ms=now_ms
            )
            for _ in range(6)
        ]
        assert [r.allowed for r in results] == [True, True, False, False, False, False]
        assert {r.remaining_day for r in results[2:]} == {8}


class TestHttpRoutesImageValidationAndQuota:
    """HTTP route security, multimodal image validation (7 cases) & /api/admin/quota."""

    @pytest.mark.asyncio
    async def test_public_routes_cors_session_chat_auth_and_admin_quota(
        self,
        db: Database,
        fake_kv: FakeKVStore,
    ) -> None:
        from app.main import create_app
        from app.storage.vector_store import SQLiteNumpyVectorStore
        from tests.conftest import FakeEmbeddingAdapter

        cfg = make_test_config(
            ADMIN_API_KEY="quota-admin-secret",
            SESSION_HMAC_SECRET="route-hmac-secret",
            DAILY_TOKEN_BUDGET="1000",
        )
        vec = SQLiteNumpyVectorStore(db)
        app = create_app(
            config=cfg,
            db=db,
            kv=fake_kv,
            vector_store=vec,
            embeddings=FakeEmbeddingAdapter(),
            now=lambda: datetime(2026, 12, 21, 9, 0, 0, tzinfo=UTC),
            enable_scheduler=False,
        )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            # /api/health
            r_health = await client.get("/api/health")
            assert r_health.status_code == 200
            assert r_health.json()["status"] == "ok"

            # /widget.js
            r_widget = await client.get("/widget.js")
            assert r_widget.status_code == 200
            assert "javascript" in r_widget.headers["content-type"]

            # CORS disallowed origin -> 403
            r_cors = await client.get(
                "/api/health",
                headers={"Origin": "https://evil.example.com"},
            )
            assert r_cors.status_code == 403

            # /api/chat without bearer -> 401
            r_no_auth = await client.post("/api/chat", json={"message": "hello"})
            assert r_no_auth.status_code == 401

            # /api/admin/quota without key -> 401
            r_q_unauth = await client.get("/api/admin/quota")
            assert r_q_unauth.status_code == 401

            # Seed usage to trigger daily token budget warning/critical
            await db.execute(
                """INSERT INTO daily_usage_metrics
                     (day, total_requests, input_tokens, output_tokens)
                   VALUES (?, ?, ?, ?)""",
                ("2026-12-21", 12, 800, 150),
            )

            r_quota = await client.get(
                "/api/admin/quota",
                headers={"Authorization": "Bearer quota-admin-secret"},
            )
            assert r_quota.status_code == 200
            q_data = r_quota.json()
            assert q_data["runtime"] == "self-hosted-docker-sqlite"
            assert q_data["llmTokenBudgetDaily"]["used"] == 950
            assert q_data["llmTokenBudgetDaily"]["status"] == "critical"
            assert "sqliteDbBytes" in q_data["storage"]
            assert "diskFreeBytes" in q_data["storage"]
            assert "vectorCount" in q_data["storage"]
            assert "kvEntries" in q_data["storage"]
            assert len(q_data["alerts"]) >= 1

    @pytest.mark.asyncio
    async def test_multimodal_image_validation_all_7_cases(
        self,
        db: Database,
        fake_kv: FakeKVStore,
    ) -> None:
        from app.main import create_app
        from app.storage.vector_store import SQLiteNumpyVectorStore
        from tests.conftest import FakeEmbeddingAdapter

        cfg = make_test_config(SESSION_HMAC_SECRET="img-hmac-secret")
        app = create_app(
            config=cfg,
            db=db,
            kv=fake_kv,
            vector_store=SQLiteNumpyVectorStore(db),
            embeddings=FakeEmbeddingAdapter(),
            enable_scheduler=False,
        )
        valid_b64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            tok = (await client.post("/api/chat/session", json={"lang": "vi"})).json()["token"]
            hdr = {"Authorization": f"Bearer {tok}"}

            # 1. Empty message AND no images -> 400
            r1 = await client.post("/api/chat", headers=hdr, json={"message": "   "})
            assert r1.status_code == 400

            # 2. >3 images -> 400
            r2 = await client.post(
                "/api/chat",
                headers=hdr,
                json={"images": [{"mimeType": "image/png", "data": valid_b64}] * 4},
            )
            assert r2.status_code == 400

            # 3. Unsupported MIME type (image/svg+xml) -> 400
            r3 = await client.post(
                "/api/chat",
                headers=hdr,
                json={"images": [{"mimeType": "image/svg+xml", "data": valid_b64}]},
            )
            assert r3.status_code == 400

            # 4. Invalid base64 characters -> 400
            r4 = await client.post(
                "/api/chat",
                headers=hdr,
                json={"images": [{"mimeType": "image/png", "data": "not!valid@base64"}]},
            )
            assert r4.status_code == 400

            # 5. Empty base64 string -> 400
            r5 = await client.post(
                "/api/chat",
                headers=hdr,
                json={"images": [{"mimeType": "image/png", "data": ""}]},
            )
            assert r5.status_code == 400

            # 6. Single image exceeds 2_000_000 base64 chars -> 400
            oversized_one = "A" * 2_000_004
            r6 = await client.post(
                "/api/chat",
                headers=hdr,
                json={"images": [{"mimeType": "image/jpeg", "data": oversized_one}]},
            )
            assert r6.status_code == 400

            # 7. Total images exceed 4_000_000 base64 chars -> 400
            big_chunk = "A" * 1_500_000
            r7 = await client.post(
                "/api/chat",
                headers=hdr,
                json={
                    "images": [
                        {"mimeType": "image/webp", "data": big_chunk},
                        {"mimeType": "image/webp", "data": big_chunk},
                        {"mimeType": "image/webp", "data": big_chunk},
                    ]
                },
            )
            assert r7.status_code == 400
