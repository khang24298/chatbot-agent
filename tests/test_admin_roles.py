"""Admin roles: every /api/admin route has a declared permission; named keys and audit log."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.routing import iter_route_contexts
from httpx import ASGITransport, AsyncClient, MockTransport, Response

from app.identity.admin import AdminActor, list_audit_entries, write_audit_entry
from app.main import create_app
from app.storage.db import Database
from tests.conftest import FakeEmbeddingAdapter, FakeKVStore, make_test_config

ENV = {"Authorization": "Bearer super-secret-admin-key"}
ROLES = ("owner", "editor", "agent", "auditor")

OWNER = {"owner"}
EDITING = {"owner", "editor"}
SUPPORT = {"owner", "agent"}
OVERSIGHT = {"owner", "auditor"}
ALL = set(ROLES)

# (method, route) -> roles allowed.
EXPECTED: dict[tuple[str, str], set[str]] = {
    ("GET", "/api/admin/me"): ALL,
    ("GET", "/api/admin/access/keys"): OWNER,
    ("POST", "/api/admin/access/keys"): OWNER,
    ("DELETE", "/api/admin/access/keys/{key_id}"): OWNER,
    ("GET", "/api/admin/access/audit"): OVERSIGHT,
    ("GET", "/api/admin/metrics"): OVERSIGHT,
    ("GET", "/api/admin/quota"): OVERSIGHT,
    ("GET", "/api/admin/keys"): OWNER,
    ("PUT", "/api/admin/keys/{name}"): OWNER,
    ("DELETE", "/api/admin/keys/{name}"): OWNER,
    ("GET", "/api/admin/models"): EDITING,
    ("PUT", "/api/admin/models"): OWNER,
    ("DELETE", "/api/admin/models"): OWNER,
    ("POST", "/api/admin/models/reset-cooldown"): OWNER,
    ("POST", "/api/admin/models/test"): OWNER,
    ("GET", "/api/admin/openai-codex/status"): EDITING,
    ("POST", "/api/admin/openai-codex/device/start"): OWNER,
    ("POST", "/api/admin/openai-codex/device/poll"): OWNER,
    ("POST", "/api/admin/openai-codex/disconnect"): OWNER,
    ("GET", "/api/admin/openai-codex/models"): OWNER,
    ("POST", "/api/admin/kb/sync"): EDITING,
    ("POST", "/api/admin/kb/reindex"): EDITING,
    ("GET", "/api/admin/kb/status"): EDITING,
    ("GET", "/api/admin/kb/docs"): EDITING,
    ("GET", "/api/admin/kb/docs/{source_id}"): EDITING,
    ("PUT", "/api/admin/kb/docs/{source_id}"): EDITING,
    ("DELETE", "/api/admin/kb/docs/{source_id}"): EDITING,
    ("GET", "/api/admin/conversations"): SUPPORT,
    ("GET", "/api/admin/conversations/{session_id}"): SUPPORT,
    ("PATCH", "/api/admin/conversations/{session_id}"): SUPPORT,
    ("POST", "/api/admin/conversations/{session_id}/reply"): SUPPORT,
    ("POST", "/api/admin/conversations/{session_id}/bot-pause"): SUPPORT,
    ("GET", "/api/admin/persona"): EDITING,
    ("PUT", "/api/admin/persona"): EDITING,
    ("GET", "/api/admin/decision-router"): EDITING,
    ("PUT", "/api/admin/decision-router"): EDITING,
    ("POST", "/api/admin/decision-router/test"): EDITING,
    ("GET", "/api/admin/golden-qa"): {"owner", "editor", "agent"},
    ("POST", "/api/admin/golden-qa"): EDITING,
    ("PUT", "/api/admin/golden-qa/{qa_id}"): EDITING,
    ("DELETE", "/api/admin/golden-qa/{qa_id}"): EDITING,
    ("GET", "/api/admin/hot-data"): EDITING,
    ("POST", "/api/admin/hot-data/preview"): EDITING,
    ("POST", "/api/admin/hot-data/sync-all"): EDITING,
    ("GET", "/api/admin/hot-data/{source_id}"): EDITING,
    ("PUT", "/api/admin/hot-data/{source_id}"): EDITING,
    ("DELETE", "/api/admin/hot-data/{source_id}"): EDITING,
    ("POST", "/api/admin/hot-data/{source_id}/sync"): EDITING,
    ("POST", "/api/admin/hot-data/{source_id}/upload"): EDITING,
    ("GET", "/api/admin/channels"): EDITING,
    ("POST", "/api/admin/channels"): OWNER,
    ("PUT", "/api/admin/channels/{connection_id}"): OWNER,
    ("DELETE", "/api/admin/channels/{connection_id}"): OWNER,
    ("POST", "/api/admin/channels/{connection_id}/connect"): OWNER,
    ("GET", "/api/admin/channels/{connection_id}/persona"): EDITING,
    ("PUT", "/api/admin/channels/{connection_id}/persona"): EDITING,
    ("GET", "/api/admin/agents"): EDITING,
    ("POST", "/api/admin/agents"): EDITING,
    ("PUT", "/api/admin/agents/{agent_id}"): EDITING,
    ("DELETE", "/api/admin/agents/{agent_id}"): EDITING,
    ("GET", "/api/admin/kb/bases"): EDITING,
    ("POST", "/api/admin/kb/bases"): EDITING,
    ("PUT", "/api/admin/kb/bases/{base_id}"): EDITING,
    ("DELETE", "/api/admin/kb/bases/{base_id}"): EDITING,
    ("POST", "/api/admin/kb/bases/{base_id}/copy"): EDITING,
    ("GET", "/api/admin/roles"): ALL,
    ("POST", "/api/admin/roles"): EDITING,
    ("PUT", "/api/admin/roles/{role_id}"): EDITING,
    ("DELETE", "/api/admin/roles/{role_id}"): EDITING,
    ("GET", "/api/admin/channels/{connection_id}/user-roles"): ALL,
    ("PUT", "/api/admin/channels/{connection_id}/user-roles/{user_id}"): EDITING,
    ("DELETE", "/api/admin/channels/{connection_id}/user-roles/{user_id}"): EDITING,
    ("POST", "/api/admin/roles/preview"): ALL,
    ("GET", "/api/admin/learning/overview"): ALL,
    ("GET", "/api/admin/learning/proposals"): ALL,
    ("GET", "/api/admin/learning/proposals/{proposal_id}"): ALL,
    ("POST", "/api/admin/learning/proposals/{proposal_id}/approve"): EDITING,
    ("POST", "/api/admin/learning/proposals/{proposal_id}/reject"): EDITING,
    ("POST", "/api/admin/learning/proposals/{proposal_id}/rollback"): EDITING,
    ("GET", "/api/admin/learning/signals"): ALL,
    ("POST", "/api/admin/learning/run"): EDITING,
    ("GET", "/api/admin/learning/config"): ALL,
    ("PUT", "/api/admin/learning/config"): EDITING,
}


def _app(db: Database, **config: str):
    return create_app(
        config=make_test_config(**config),
        db=db,
        kv=FakeKVStore(),
        embeddings=FakeEmbeddingAdapter(8),
        # The matrix calls every route; none of them may reach a real service.
        http_client=AsyncClient(transport=MockTransport(lambda _: Response(500))),
        enable_scheduler=False,
    )


@pytest.fixture
async def client(db: Database) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=_app(db)), base_url="http://t") as c:
        yield c


async def _new_key(client: AsyncClient, role: str) -> tuple[dict[str, str], str]:
    res = await client.post(
        "/api/admin/access/keys", headers=ENV, json={"name": f"{role}-1", "role": role}
    )
    assert res.status_code == 201
    body = res.json()
    return {"Authorization": f"Bearer {body['token']}"}, body["key"]["id"]


def _url(path: str) -> str:
    return re.sub(r"\{\w+\}", "missing", path)


def test_every_admin_route_is_in_the_table(db: Database) -> None:
    found = {
        (method, ctx.path)
        for ctx in iter_route_contexts(_app(db).routes)
        if ctx.path and ctx.path.startswith("/api/admin")
        for method in ctx.methods or set()
        if method != "HEAD"
    }
    assert found == set(EXPECTED)


async def test_role_matrix(client: AsyncClient) -> None:
    headers = {role: (await _new_key(client, role))[0] for role in ROLES}
    for (method, path), allowed in EXPECTED.items():
        url = _url(path)
        anonymous = await client.request(method, url)
        assert anonymous.status_code == 401, (method, path)
        wrong = await client.request(method, url, headers={"Authorization": "Bearer adm_nope"})
        assert wrong.status_code == 401, (method, path)
        for role in ROLES:
            res = await client.request(method, url, headers=headers[role])
            if role in allowed:
                assert res.status_code not in (401, 403, 503), (role, method, path)
            else:
                assert res.status_code == 403, (role, method, path)
                assert res.json() == {"error": "Forbidden"}


async def test_unset_env_key_disables_admin_even_for_named_keys(db: Database) -> None:
    async with AsyncClient(transport=ASGITransport(app=_app(db)), base_url="http://t") as c:
        owner, _ = await _new_key(c, "owner")
    app = _app(db, ADMIN_API_KEY="")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        for headers in (ENV, owner):
            assert (await c.get("/api/admin/me", headers=headers)).status_code == 503


async def test_me_and_key_lifecycle(client: AsyncClient, db: Database) -> None:
    me = (await client.get("/api/admin/me", headers=ENV)).json()
    assert me["role"] == "owner" and "access:manage" in me["permissions"]

    headers, key_id = await _new_key(client, "agent")
    token = headers["Authorization"].removeprefix("Bearer ")
    me = (await client.get("/api/admin/me", headers=headers)).json()
    assert (me["role"], me["name"]) == ("agent", "agent-1")

    listing = await client.get("/api/admin/access/keys", headers=ENV)
    assert token not in listing.text and "key_hash" not in listing.text
    assert listing.json()["keys"][0]["lastUsedAt"]
    stored = await db.fetchone("SELECT * FROM admin_keys WHERE id = ?", (key_id,))
    assert stored is not None and token not in str(stored)

    revoked = await client.delete(f"/api/admin/access/keys/{key_id}", headers=ENV)
    assert revoked.json()["key"]["revokedAt"]
    assert (await client.get("/api/admin/me", headers=headers)).status_code == 401


@pytest.mark.parametrize(
    "body", [{}, {"name": "  ", "role": "agent"}, {"name": "x", "role": "root"}]
)
async def test_invalid_key_payload(client: AsyncClient, body: dict[str, str]) -> None:
    res = await client.post("/api/admin/access/keys", headers=ENV, json=body)
    assert res.status_code == 400


async def test_editor_does_not_receive_vault_previews(client: AsyncClient) -> None:
    editor, _ = await _new_key(client, "editor")
    owner_view = (await client.get("/api/admin/models", headers=ENV)).json()
    editor_view = (await client.get("/api/admin/models", headers=editor)).json()
    assert owner_view["availableKeyEnvs"] and editor_view["availableKeyEnvs"] == []


async def test_audit_records_writes_denials_and_conversation_reads(
    client: AsyncClient, db: Database
) -> None:
    agent, _ = await _new_key(client, "agent")
    await client.get("/api/admin/conversations", headers=agent)
    await client.get("/api/admin/conversations/s-123", headers=agent)
    await client.patch("/api/admin/conversations/s-123", headers=agent, json={"adminNotes": "0912"})
    await client.put("/api/admin/persona", headers=agent, json={})
    await client.put(
        "/api/admin/keys/OPENAI_API_KEY", headers=ENV, json={"value": "sk-secret-value-123"}
    )
    await client.get("/api/admin/me", headers=agent)
    await client.put("/api/admin/persona", json={})

    entries = (await client.get("/api/admin/access/audit", headers=ENV)).json()["entries"]
    seen = [(e["actorName"], e["action"], e["status"]) for e in reversed(entries)]
    assert seen == [
        ("ADMIN_API_KEY", "POST /api/admin/access/keys", 201),
        ("agent-1", "GET /api/admin/conversations/{session_id}", 404),
        ("agent-1", "PATCH /api/admin/conversations/{session_id}", 404),
        ("agent-1", "PUT /api/admin/persona", 403),
        ("ADMIN_API_KEY", "PUT /api/admin/keys/{name}", 200),
    ]
    dump = str(await db.fetchall("SELECT * FROM admin_audit_log"))
    for secret in ("0912", "sk-secret-value-123", "adm_", "super-secret-admin-key"):
        assert secret not in dump

    page = (await client.get("/api/admin/access/audit?limit=2", headers=ENV)).json()
    rest = await client.get(
        f"/api/admin/access/audit?limit=50&before={page['nextBefore']}", headers=ENV
    )
    assert [e["id"] for e in page["entries"] + rest.json()["entries"]] == [e["id"] for e in entries]
    assert rest.json()["nextBefore"] is None


async def test_audit_failure_does_not_break_the_request(
    client: AsyncClient, db: Database, caplog: pytest.LogCaptureFixture
) -> None:
    await db.execute("DROP TABLE admin_audit_log", commit=True)
    res = await client.post(
        "/api/admin/access/keys", headers=ENV, json={"name": "a", "role": "agent"}
    )
    assert res.status_code == 201
    assert "admin audit write failed" in caplog.text


async def test_old_audit_entries_are_pruned(db: Database) -> None:
    actor = AdminActor(id="env", name="ADMIN_API_KEY", role="owner")
    now = datetime(2026, 12, 23, tzinfo=UTC)
    for _ in range(100):
        await write_audit_entry(
            db, actor, action="x", target="old", status=200, now=now - timedelta(days=200)
        )
    await write_audit_entry(db, actor, action="x", target="new", status=200, now=now)
    assert [e["target"] for e in await list_audit_entries(db, limit=500)] == ["new"]


def test_unknown_role_has_no_permissions() -> None:
    assert not AdminActor(id="k", name="k", role="intern").can("self:read")


async def test_editor_cannot_send_another_vault_key_to_the_router(client: AsyncClient) -> None:
    editor, _ = await _new_key(client, "editor")
    url = "/api/admin/decision-router"
    body = {"provider": "typesafe-jev", "apiKeyEnv": "GEMINI_API_KEY"}
    assert (await client.put(url, headers=editor, json=body)).status_code == 403
    # Once the owner picked it, the editor can still save the rest of the form.
    assert (await client.put(url, headers=ENV, json=body)).status_code == 200
    assert (await client.put(url, headers=editor, json=body)).status_code == 200
