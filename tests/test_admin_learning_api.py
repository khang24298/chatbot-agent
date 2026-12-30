"""HTTP API & RBAC tests for Active Learning admin routes and UI."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from httpx import ASGITransport, AsyncClient, MockTransport, Response

from app.identity import admin as admin_identity
from app.main import create_app
from app.storage.db import Database
from tests.conftest import FakeEmbeddingAdapter, FakeKVStore, make_test_config

ENV_HEADERS = {"Authorization": "Bearer super-secret-admin-key"}
NOW = datetime(2026, 12, 29, 10, 0, 0, tzinfo=UTC)


@pytest.fixture
async def app_env(db: Database) -> AsyncIterator[tuple[AsyncClient, Database, FakeKVStore]]:
    kv = FakeKVStore()
    app = create_app(
        config=make_test_config(),
        db=db,
        kv=kv,
        embeddings=FakeEmbeddingAdapter(8),
        http_client=AsyncClient(transport=MockTransport(lambda _: Response(500))),
        enable_scheduler=False,
        now=lambda: NOW,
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


async def _seed_proposal(
    db: Database,
    *,
    proposal_id: str | None = None,
    kind: str = "reinforce",
    target_type: str = "golden_qa",
    target_id: str = "",
    status: str = "pending",
    priority: str = "medium",
    payload: dict | None = None,
    reviewed_at: str | None = None,
) -> str:
    pid = proposal_id or f"prop_{uuid.uuid4().hex[:8]}"
    iso = NOW.isoformat().replace("+00:00", "Z")
    default_payload = payload or {
        "lang": "vi",
        "tag": "general",
        "questionText": "Cài đặt thế nào?",
        "answerText": "Bạn chạy lệnh docker compose up -d.",
    }
    await db.execute(
        """INSERT INTO learning_proposals (
             id, run_id, kind, target_type, target_id, topic_key,
             title, diagnosis, root_cause, confidence, priority, signal_count,
             evidence_json, proposed_payload_json, status, created_at, updated_at, reviewed_at
           ) VALUES (?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            pid,
            kind,
            target_type,
            target_id,
            f"topic-{pid}",
            f"Title {pid}",
            "Diagnosis text",
            "positive_exemplar" if kind == "reinforce" else "missing_kb_fact",
            0.85,
            priority,
            2,
            json.dumps([{"sessionId": "sess-1", "signalType": "rating_up", "snippet": "Good"}]),
            json.dumps(default_payload, ensure_ascii=False),
            status,
            iso,
            iso,
            reviewed_at,
        ),
        commit=True,
    )
    return pid


async def _seed_signal(
    db: Database,
    *,
    signal_id: str | None = None,
    session_id: str = "sess-1",
    signal_type: str = "rating_up",
    polarity: str = "positive",
    status: str = "processed",
    proposal_id: str | None = None,
) -> str:
    sid = signal_id or f"sig_{uuid.uuid4().hex[:8]}"
    iso = NOW.isoformat().replace("+00:00", "Z")
    await db.execute(
        """INSERT INTO learning_signals (
             id, session_id, message_id, lang, channel, signal_type, polarity,
             priority, confidence, reason, user_question, assistant_answer,
             status, proposal_id, created_at
           ) VALUES (?, ?, ?, 'vi', 'website', ?, ?, 2, 1.0, 'helpful', 'Q?', 'A.', ?, ?, ?)""",
        (sid, session_id, f"msg_{sid}", signal_type, polarity, status, proposal_id, iso),
        commit=True,
    )
    return sid


class TestLearningRBAC:
    async def test_unauthenticated_rejected(
        self, app_env: tuple[AsyncClient, Database, FakeKVStore]
    ) -> None:
        client, _, _ = app_env
        assert (await client.get("/api/admin/learning/overview")).status_code == 401
        assert (await client.post("/api/admin/learning/run", json={})).status_code == 401

    async def test_role_permissions_for_all_four_admin_roles(
        self, app_env: tuple[AsyncClient, Database, FakeKVStore]
    ) -> None:
        client, db, _ = app_env
        owner_h = await _make_key(client, "owner")
        editor_h = await _make_key(client, "editor")
        agent_h = await _make_key(client, "agent")
        auditor_h = await _make_key(client, "auditor")

        pid = await _seed_proposal(db, kind="fix", target_type="golden_qa")

        # All 4 roles have learning:read -> 200 on all GETs.
        for headers in (owner_h, editor_h, agent_h, auditor_h):
            assert (
                await client.get("/api/admin/learning/overview", headers=headers)
            ).status_code == 200
            assert (
                await client.get("/api/admin/learning/proposals", headers=headers)
            ).status_code == 200
            assert (
                await client.get(f"/api/admin/learning/proposals/{pid}", headers=headers)
            ).status_code == 200
            assert (
                await client.get("/api/admin/learning/signals", headers=headers)
            ).status_code == 200
            assert (
                await client.get("/api/admin/learning/config", headers=headers)
            ).status_code == 200

        # agent & auditor lack learning:write -> 403 on all writes.
        for headers in (agent_h, auditor_h):
            assert (
                await client.post(f"/api/admin/learning/proposals/{pid}/approve", headers=headers)
            ).status_code == 403
            assert (
                await client.post(f"/api/admin/learning/proposals/{pid}/reject", headers=headers)
            ).status_code == 403
            assert (
                await client.post(f"/api/admin/learning/proposals/{pid}/rollback", headers=headers)
            ).status_code == 403
            assert (
                await client.post("/api/admin/learning/run", headers=headers, json={"dryRun": True})
            ).status_code == 403
            assert (
                await client.put(
                    "/api/admin/learning/config", headers=headers, json={"enabled": False}
                )
            ).status_code == 403

        # editor has learning:write + golden:write -> approve succeeds.
        res = await client.post(
            f"/api/admin/learning/proposals/{pid}/approve",
            headers=editor_h,
            json={"reviewNote": "Looks good"},
        )
        assert res.status_code == 200, res.text
        assert res.json()["proposal"]["status"] == "applied"

        # owner can rollback.
        rb = await client.post(
            f"/api/admin/learning/proposals/{pid}/rollback",
            headers=owner_h,
            json={"reason": "Test rollback"},
        )
        assert rb.status_code == 200, rb.text
        assert rb.json()["proposal"]["status"] == "rolled_back"

    async def test_approve_and_rollback_enforce_target_write_permission(
        self,
        app_env: tuple[AsyncClient, Database, FakeKVStore],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        client, db, _ = app_env
        editor_h = await _make_key(client, "editor")

        kb_pid = await _seed_proposal(
            db,
            kind="fix",
            target_type="kb",
            target_id="guide.md",
            payload={
                "mode": "create_doc",
                "sourceId": "guide.md",
                "docName": "guide.md",
                "lang": "vi",
                "category": "general",
                "accessPolicy": "public",
                "proposedMarkdown": "# Guide\nHello",
            },
        )

        # Strip kb:write from editor while keeping learning:write -> must be 403.
        original_editor_perms = admin_identity.ROLE_PERMISSIONS["editor"]
        monkeypatch.setitem(
            admin_identity.ROLE_PERMISSIONS,
            "editor",
            original_editor_perms - {"kb:write"},
        )

        deny_approve = await client.post(
            f"/api/admin/learning/proposals/{kb_pid}/approve",
            headers=editor_h,
        )
        assert deny_approve.status_code == 403

        # Restore kb:write -> owner applies, then strip kb:write from editor -> rollback must be 403.
        monkeypatch.setitem(admin_identity.ROLE_PERMISSIONS, "editor", original_editor_perms)
        ok_approve = await client.post(
            f"/api/admin/learning/proposals/{kb_pid}/approve",
            headers=ENV_HEADERS,
        )
        assert ok_approve.status_code == 200

        monkeypatch.setitem(
            admin_identity.ROLE_PERMISSIONS,
            "editor",
            original_editor_perms - {"kb:write"},
        )
        deny_rb = await client.post(
            f"/api/admin/learning/proposals/{kb_pid}/rollback",
            headers=editor_h,
        )
        assert deny_rb.status_code == 403


class TestLearningEndpoints:
    async def test_overview_filters_detail_reject_signals_config_and_run(
        self, app_env: tuple[AsyncClient, Database, FakeKVStore]
    ) -> None:
        client, db, _ = app_env

        p_fix = await _seed_proposal(
            db, kind="fix", target_type="kb", target_id="a.md", priority="high"
        )
        p_win = await _seed_proposal(db, kind="reinforce", target_type="golden_qa")
        recent_iso = (NOW - timedelta(days=2)).isoformat().replace("+00:00", "Z")
        await _seed_proposal(
            db, kind="fix", target_type="persona", status="applied", reviewed_at=recent_iso
        )
        await _seed_signal(db, proposal_id=p_fix, signal_type="flagged", polarity="negative")
        await _seed_signal(db, proposal_id=p_win, signal_type="rating_up", polarity="positive")

        # Overview
        ov = await client.get("/api/admin/learning/overview", headers=ENV_HEADERS)
        assert ov.status_code == 200
        ov_data = ov.json()
        assert ov_data["pending"] == {"fixes": 1, "wins": 1, "total": 2}
        assert ov_data["applied7d"] == 1
        assert ov_data["config"]["enabled"] is True

        # Proposals filtering
        res_fix = await client.get(
            "/api/admin/learning/proposals?status=pending&kind=fix&targetType=kb",
            headers=ENV_HEADERS,
        )
        assert res_fix.status_code == 200
        assert [p["id"] for p in res_fix.json()["proposals"]] == [p_fix]

        # Proposal detail + 404
        det = await client.get(f"/api/admin/learning/proposals/{p_fix}", headers=ENV_HEADERS)
        assert det.status_code == 200
        assert det.json()["proposal"]["id"] == p_fix
        assert len(det.json()["signals"]) == 1
        assert (
            await client.get("/api/admin/learning/proposals/missing", headers=ENV_HEADERS)
        ).status_code == 404

        # Reject + conflict on second reject
        rej = await client.post(
            f"/api/admin/learning/proposals/{p_fix}/reject",
            headers=ENV_HEADERS,
            json={"reviewNote": "Not needed"},
        )
        assert rej.status_code == 200
        assert rej.json()["proposal"]["status"] == "rejected"
        rej2 = await client.post(
            f"/api/admin/learning/proposals/{p_fix}/reject",
            headers=ENV_HEADERS,
        )
        assert rej2.status_code == 409

        # Approve with editedPayload + invalid payload 400 + conflict 409
        bad_app = await client.post(
            f"/api/admin/learning/proposals/{p_win}/approve",
            headers=ENV_HEADERS,
            json={"editedPayload": {"lang": "fr"}},
        )
        assert bad_app.status_code == 400

        ok_app = await client.post(
            f"/api/admin/learning/proposals/{p_win}/approve",
            headers=ENV_HEADERS,
            json={
                "editedPayload": {
                    "lang": "vi",
                    "tag": "product",
                    "questionText": "Hỏi đã chỉnh?",
                    "answerText": "Trả lời đã chỉnh.",
                },
                "reviewNote": "Edited & approved",
            },
        )
        assert ok_app.status_code == 200
        assert ok_app.json()["appliedResult"]["createdGoldenQaId"]

        conflict_app = await client.post(
            f"/api/admin/learning/proposals/{p_win}/approve",
            headers=ENV_HEADERS,
        )
        assert conflict_app.status_code == 409

        # Signals list
        sigs = await client.get(
            "/api/admin/learning/signals?signalType=flagged&polarity=negative",
            headers=ENV_HEADERS,
        )
        assert sigs.status_code == 200
        assert len(sigs.json()["signals"]) == 1

        # Manual run (dryRun=True, no new signals)
        run_res = await client.post(
            "/api/admin/learning/run",
            headers=ENV_HEADERS,
            json={"dryRun": True, "sinceHours": 24},
        )
        assert run_res.status_code == 200
        assert run_res.json()["run"]["status"] == "completed"
        assert run_res.json()["run"]["dryRun"] is True

        # Config GET/PUT + validation
        cfg_put = await client.put(
            "/api/admin/learning/config",
            headers=ENV_HEADERS,
            json={
                "enabled": False,
                "dailyRunHourLocal": 4,
                "proactive": {"widgetEnabled": False, "channelsEnabled": True},
            },
        )
        assert cfg_put.status_code == 200
        assert cfg_put.json()["config"]["enabled"] is False
        assert cfg_put.json()["config"]["dailyRunHourLocal"] == 4
        assert cfg_put.json()["config"]["proactive"]["channelsEnabled"] is True

        bad_cfg = await client.put(
            "/api/admin/learning/config",
            headers=ENV_HEADERS,
            json={"dailyRunHourLocal": 99},
        )
        assert bad_cfg.status_code == 400

    async def test_admin_ui_renders_learning_tab(
        self, app_env: tuple[AsyncClient, Database, FakeKVStore]
    ) -> None:
        client, _, _ = app_env
        res = await client.get("/admin")
        assert res.status_code == 200
        html = res.text
        assert 'id="tab-learning"' in html
        assert 'id="learningBadge"' in html
        assert 'id="learnProposalList"' in html
        assert 'id="learnSettingsPanel"' in html
        assert 'id="learnRunStatusBanner"' in html
        assert 'data-perm="learning:read"' in html

    async def test_manual_run_background_202_conflict_and_stale_recovery(
        self, app_env: tuple[AsyncClient, Database, FakeKVStore]
    ) -> None:
        client, db, _ = app_env

        # Seed a stale running row (>15 min old) -> should be marked failed and allow a new run
        stale_started = (NOW - timedelta(minutes=20)).isoformat().replace("+00:00", "Z")
        await db.execute(
            """INSERT INTO learning_runs (id, trigger_source, status, started_at)
               VALUES ('stale-run-1', 'manual', 'running', ?)""",
            (stale_started,),
            commit=True,
        )

        # Trigger background run (dryRun=False) -> 202 Accepted immediately
        run_res = await client.post(
            "/api/admin/learning/run",
            headers=ENV_HEADERS,
            json={},
        )
        assert run_res.status_code == 202, run_res.text
        payload = run_res.json()
        assert payload["accepted"] is True
        assert payload["background"] is True
        assert payload["run"]["status"] == "running"
        new_run_id = payload["run"]["id"]

        # Stale run should have been cleaned up to 'failed'
        stale_row = await db.fetchone("SELECT status FROM learning_runs WHERE id = 'stale-run-1'")
        assert stale_row is not None and stale_row["status"] == "failed"

        # Wait a tick for the scheduled background task? First test 409 by inserting a fresh running row
        fresh_started = NOW.isoformat().replace("+00:00", "Z")
        # Wait for the real background task spawned above to finish cleanly
        await asyncio.sleep(0.05)
        done_row = await db.fetchone(
            "SELECT status FROM learning_runs WHERE id = ?",
            (new_run_id,),
        )
        assert done_row is not None and done_row["status"] == "completed"

        # Now seed an active non-stale running row -> concurrent run must return 409 Conflict
        await db.execute(
            """INSERT INTO learning_runs (id, trigger_source, status, started_at)
               VALUES ('active-run-1', 'manual', 'running', ?)""",
            (fresh_started,),
            commit=True,
        )
        dup_res = await client.post(
            "/api/admin/learning/run",
            headers=ENV_HEADERS,
            json={},
        )
        assert dup_res.status_code == 409
        assert dup_res.json()["run"]["id"] == "active-run-1"
