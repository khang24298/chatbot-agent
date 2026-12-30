"""Phase 3 tests: Proactive follow-up eligibility, widget endpoint, templates/LLM & channel sweep."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import httpx

from app.channels.store import session_id_for, set_contact_bot_pause
from app.conversations.store import (
    ConversationOrigin,
    record_admin_reply,
    record_conversation_turn,
    record_message_feedback,
)
from app.learning.config_store import clear_learning_config_cache, save_learning_config
from app.learning.proactive import (
    evaluate_proactive_eligibility,
    generate_proactive_message,
    is_within_active_hours,
    run_channel_proactive_sweep,
    select_proactive_intent,
)
from app.learning.types import ActiveLearningConfig
from app.main import create_app
from app.security.middleware import sign_session_token
from app.storage.db import Database
from app.storage.vector_store import SQLiteNumpyVectorStore
from tests.channel_harness import Harness
from tests.conftest import FakeEmbeddingAdapter, FakeKVStore, make_test_config

LONG_ANSWER = (
    "Để cài đặt Local MCP bản Free, anh/chị tải bộ cài từ trang chủ, "
    "chạy lệnh khởi tạo và dán token vào cấu hình client nhé."
)


async def _seed_turn(
    db: Database,
    *,
    session_id: str,
    user_msg_id: str = "u-1",
    assistant_msg_id: str = "a-1",
    assistant_content: str = LONG_ANSWER,
    layer: str = "llm",
    lang: str = "vi",
    decision_json: str | None = None,
    tools_used: list[str] | None = None,
    origin: ConversationOrigin | None = None,
    created_at: datetime,
) -> None:
    await record_conversation_turn(
        db,
        session_id=session_id,
        lang=lang,  # type: ignore[arg-type]
        user_message_id=user_msg_id,
        assistant_message_id=assistant_msg_id,
        user_content="Cách cài đặt Local MCP như thế nào?",
        image_count=0,
        assistant_content=assistant_content,
        layer=layer,
        provider="openai",
        model="gpt-test",
        tools_used=tools_used or [],
        decision_json=decision_json,
        origin=origin or ConversationOrigin(),
        now=created_at,
    )


class _StubLLMRouter:
    def __init__(self, text: str = "", error: Exception | None = None) -> None:
        self.text = text
        self.error = error
        self.calls = 0

    async def complete(self, req: Any, **kwargs: Any) -> Any:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return SimpleNamespace(content=self.text)


class TestEligibilityRules:
    async def test_widget_eligibility_and_anti_spam_guards(self, db: Database) -> None:
        clear_learning_config_cache(db)
        now = datetime(2026, 12, 29, 10, 0, 0, tzinfo=UTC)
        msg_time = now - timedelta(seconds=120)
        sid = "web-elig-1"
        await _seed_turn(db, session_id=sid, created_at=msg_time)

        # 0. Disabled by default until enabled in config
        default_res = await evaluate_proactive_eligibility(
            db, session_id=sid, surface="widget", expected_message_id="a-1", now=now
        )
        assert default_res.eligible is False
        assert default_res.reason == "disabled"

        enabled_cfg = ActiveLearningConfig.model_validate({"proactive": {"widgetEnabled": True}})

        # 1. Eligible when widgetEnabled=True after 120s (>= 90s)
        res = await evaluate_proactive_eligibility(
            db,
            session_id=sid,
            surface="widget",
            config=enabled_cfg,
            expected_message_id="a-1",
            now=now,
        )
        assert res.eligible is True
        assert res.reason == "ok"

        # 2. Idle not elapsed (only 30s < 90s)
        too_soon = await evaluate_proactive_eligibility(
            db,
            session_id=sid,
            surface="widget",
            config=enabled_cfg,
            expected_message_id="a-1",
            now=msg_time + timedelta(seconds=30),
        )
        assert too_soon.eligible is False
        assert too_soon.reason == "idle_not_elapsed"

        # 3. Disabled in config
        disabled_cfg = ActiveLearningConfig.model_validate({"proactive": {"widgetEnabled": False}})
        disabled = await evaluate_proactive_eligibility(
            db, session_id=sid, surface="widget", config=disabled_cfg, now=now
        )
        assert disabled.eligible is False
        assert disabled.reason == "disabled"

        # 4. Short assistant message (< 80 chars)
        await _seed_turn(
            db,
            session_id="web-short",
            user_msg_id="u-s",
            assistant_msg_id="a-s",
            assistant_content="Dạ vâng ạ.",
            created_at=msg_time,
        )
        short_res = await evaluate_proactive_eligibility(
            db, session_id="web-short", surface="widget", config=enabled_cfg, now=now
        )
        assert short_res.eligible is False
        assert short_res.reason == "too_short"

        # 5. Excluded layer (error / human_admin)
        await _seed_turn(
            db,
            session_id="web-err",
            user_msg_id="u-e",
            assistant_msg_id="a-e",
            layer="error",
            created_at=msg_time,
        )
        err_res = await evaluate_proactive_eligibility(
            db, session_id="web-err", surface="widget", config=enabled_cfg, now=now
        )
        assert err_res.eligible is False
        assert err_res.reason == "excluded_layer"

        # 6. Excluded turnAction (handoff / stop)
        await _seed_turn(
            db,
            session_id="web-handoff",
            user_msg_id="u-h",
            assistant_msg_id="a-h",
            decision_json=json.dumps({"turnAction": "handoff", "salesStage": "support_escalation"}),
            created_at=msg_time,
        )
        handoff_res = await evaluate_proactive_eligibility(
            db, session_id="web-handoff", surface="widget", config=enabled_cfg, now=now
        )
        assert handoff_res.eligible is False
        assert handoff_res.reason == "excluded_action"

        # 7. Already rated
        await record_message_feedback(db, session_id=sid, message_id="a-1", rating="up", now=now)
        rated_res = await evaluate_proactive_eligibility(
            db, session_id=sid, surface="widget", config=enabled_cfg, now=now
        )
        assert rated_res.eligible is False
        assert rated_res.reason == "already_rated"

    async def test_dedup_cap_and_human_admin_layer(self, db: Database) -> None:
        clear_learning_config_cache(db)
        enabled_cfg = ActiveLearningConfig.model_validate({"proactive": {"widgetEnabled": True}})
        now = datetime(2026, 12, 29, 10, 0, 0, tzinfo=UTC)
        msg_time = now - timedelta(seconds=120)
        sid = "web-cap-1"
        await _seed_turn(db, session_id=sid, created_at=msg_time)

        # Already sent for this message_id
        await db.execute(
            "UPDATE conversations SET last_proactive_for_msg_id = ? WHERE session_id = ?",
            ("a-1", sid),
            commit=True,
        )
        dedup = await evaluate_proactive_eligibility(
            db, session_id=sid, surface="widget", config=enabled_cfg, now=now
        )
        assert dedup.eligible is False
        assert dedup.reason == "already_sent_for_message"

        # New message arrives, but proactive_count >= widget_max_per_session (2)
        await _seed_turn(
            db,
            session_id=sid,
            user_msg_id="u-2",
            assistant_msg_id="a-2",
            created_at=msg_time,
        )
        await db.execute(
            "UPDATE conversations SET proactive_count = 2 WHERE session_id = ?",
            (sid,),
            commit=True,
        )
        capped = await evaluate_proactive_eligibility(
            db, session_id=sid, surface="widget", config=enabled_cfg, now=now
        )
        assert capped.eligible is False
        assert capped.reason == "max_per_session_reached"

        # Human admin reply as last message -> excluded_layer
        await record_admin_reply(
            db,
            session_id="web-admin-1",
            message_id="adm-1",
            content=LONG_ANSWER,
            now=msg_time,
        )
        # Ensure conversation row exists for web-admin-1
        await db.execute(
            """INSERT OR IGNORE INTO conversations (session_id, lang, created_at, updated_at)
               VALUES ('web-admin-1', 'vi', ?, ?)""",
            (msg_time.isoformat(), msg_time.isoformat()),
            commit=True,
        )
        admin_res = await evaluate_proactive_eligibility(
            db, session_id="web-admin-1", surface="widget", config=enabled_cfg, now=now
        )
        assert admin_res.eligible is False
        assert admin_res.reason == "excluded_layer"

    async def test_channel_quiet_hours_window_and_bot_pause(self, db: Database) -> None:
        clear_learning_config_cache(db)
        cfg = ActiveLearningConfig.model_validate(
            {
                "proactive": {
                    "channelsEnabled": True,
                    "channelIdleMinutes": 20,
                    "channelMaxWindowHours": 12,
                }
            }
        )
        # 2026-12-29 03:00 UTC = 10:00 Asia/Ho_Chi_Minh (within 08:00-21:30)
        day_utc = datetime(2026, 12, 29, 3, 0, 0, tzinfo=UTC)
        assert is_within_active_hours(day_utc, "08:00", "21:30", "Asia/Ho_Chi_Minh") is True
        # 2026-12-29 16:00 UTC = 23:00 Asia/Ho_Chi_Minh (quiet hours)
        night_utc = datetime(2026, 12, 29, 16, 0, 0, tzinfo=UTC)
        assert is_within_active_hours(night_utc, "08:00", "21:30", "Asia/Ho_Chi_Minh") is False

        h = Harness(db, now=day_utc)
        conn_id = await h.connect()
        sid = session_id_for(conn_id, "chat-99")
        await _seed_turn(
            db,
            session_id=sid,
            origin=ConversationOrigin(
                channel="pigeon", connection_id=conn_id, external_user_id="chat-99"
            ),
            created_at=day_utc - timedelta(minutes=25),
        )

        # Quiet hours check
        quiet = await evaluate_proactive_eligibility(
            db, session_id=sid, surface="channel", config=cfg, now=night_utc
        )
        assert quiet.eligible is False
        assert quiet.reason == "outside_active_hours"

        # Max window exceeded (13h > 12h)
        # Adjust to active hours (e.g. 09:00 UTC = 16:00 VN) with message 13h earlier
        active_now = datetime(2026, 12, 29, 9, 0, 0, tzinfo=UTC)
        await db.execute(
            "UPDATE conversation_messages SET created_at = ? WHERE id = 'u-1'",
            ((active_now - timedelta(hours=13, seconds=1)).isoformat().replace("+00:00", "Z"),),
            commit=True,
        )
        await db.execute(
            "UPDATE conversation_messages SET created_at = ? WHERE id = 'a-1'",
            ((active_now - timedelta(hours=13)).isoformat().replace("+00:00", "Z"),),
            commit=True,
        )
        window_res = await evaluate_proactive_eligibility(
            db, session_id=sid, surface="channel", config=cfg, now=active_now
        )
        assert window_res.eligible is False
        assert window_res.reason == "outside_max_window"

        # Restore created_at to 25m ago, set bot_paused_until in future -> bot_paused
        await db.execute(
            "UPDATE conversation_messages SET created_at = ? WHERE id = 'a-1'",
            ((day_utc - timedelta(minutes=25)).isoformat().replace("+00:00", "Z"),),
            commit=True,
        )
        await set_contact_bot_pause(
            db,
            conn_id,
            "chat-99",
            (day_utc + timedelta(minutes=30)).isoformat().replace("+00:00", "Z"),
        )
        paused = await evaluate_proactive_eligibility(
            db, session_id=sid, surface="channel", config=cfg, now=day_utc
        )
        assert paused.eligible is False
        assert paused.reason == "bot_paused"


class TestTemplatesAndLLM:
    async def test_intent_selection_and_llm_fallback(self, db: Database) -> None:
        assert select_proactive_intent(sales_stage="support_escalation") == "support_check"
        assert select_proactive_intent(turn_intent="troubleshooting") == "support_check"
        assert select_proactive_intent(tools_used=["diagnose_error"]) == "support_check"
        assert (
            select_proactive_intent(sales_stage="discovery", turn_intent="pricing")
            == "consult_feedback"
        )

        elig = await evaluate_proactive_eligibility(db, session_id="missing", surface="widget")
        elig.eligible = True
        elig.lang = "en"
        elig.sales_stage = "support_escalation"
        elig.user_question = "Tunnel returns 401"
        elig.assistant_answer = LONG_ANSWER

        rt = SimpleNamespace(db=db, config=make_test_config(), http_client=None, now=lambda: 0)

        # LLM mode success
        llm_cfg = ActiveLearningConfig.model_validate({"proactive": {"generationMode": "llm"}})
        ok_router = _StubLLMRouter(text="Did regenerating the tunnel token fix the 401 error?")
        msg, intent, source = await generate_proactive_message(
            rt,
            elig,
            llm_cfg,
            llm_router=ok_router,  # type: ignore[arg-type]
        )
        assert intent == "support_check"
        assert source == "llm"
        assert "401 error" in msg

        # LLM mode error -> safe fallback to template
        err_router = _StubLLMRouter(error=RuntimeError("timeout"))
        fb_msg, fb_intent, fb_source = await generate_proactive_message(
            rt,
            elig,
            llm_cfg,
            llm_router=err_router,  # type: ignore[arg-type]
        )
        assert fb_intent == "support_check"
        assert fb_source == "template_fallback"
        assert "snag" in fb_msg


class TestWidgetProactiveEndpoint:
    async def test_post_chat_proactive_auth_success_and_dedup(self, db: Database) -> None:
        clear_learning_config_cache(db)
        cfg = make_test_config()
        now_dt = datetime(2026, 12, 29, 10, 0, 0, tzinfo=UTC)
        now_ms = int(now_dt.timestamp() * 1000)

        app = create_app(
            config=cfg,
            db=db,
            kv=FakeKVStore(lambda: now_ms),
            vector_store=SQLiteNumpyVectorStore(db),
            embeddings=FakeEmbeddingAdapter(),
            now=lambda: now_dt,
            enable_scheduler=False,
        )

        signed = sign_session_token(secret=cfg.session_hmac_secret, lang="vi", now_ms=now_ms)
        sid = signed.payload.sid
        await _seed_turn(
            db,
            session_id=sid,
            assistant_msg_id="msg-pro-1",
            decision_json=json.dumps({"salesStage": "support_escalation"}),
            created_at=now_dt - timedelta(seconds=120),
        )

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Unauthenticated -> 401
            unauth = await client.post("/api/chat/proactive", json={"lastMessageId": "msg-pro-1"})
            assert unauth.status_code == 401

            # 1b. Disabled by default -> sent=False
            headers = {"Authorization": f"Bearer {signed.token}"}
            res_off = await client.post(
                "/api/chat/proactive",
                headers=headers,
                json={"lastMessageId": "msg-pro-1"},
            )
            assert res_off.status_code == 200
            assert res_off.json()["sent"] is False
            assert res_off.json()["reason"] == "disabled"

            # Enable widget proactive follow-up in config
            await save_learning_config(db, {"proactive": {"widgetEnabled": True}}, now=now_dt)

            # 2. Authenticated & eligible -> sent=True with support-only quick action (no quality rating chips)
            res = await client.post(
                "/api/chat/proactive",
                headers=headers,
                json={"lastMessageId": "msg-pro-1"},
            )
            assert res.status_code == 200
            body = res.json()
            assert body["sent"] is True
            assert body["targetMessageId"] == "msg-pro-1"
            assert body["intent"] == "support_check"
            assert len(body["quickActions"]) == 1
            assert body["quickActions"][0]["action"] == "prefill"
            assert all(
                qa["action"] not in ("feedback_up", "feedback_down") for qa in body["quickActions"]
            )

            # Verify DB persistence
            conv = await db.fetchone(
                "SELECT proactive_count, last_proactive_for_msg_id FROM conversations WHERE session_id = ?",
                (sid,),
            )
            assert conv is not None
            assert conv["proactive_count"] == 1
            assert conv["last_proactive_for_msg_id"] == "msg-pro-1"

            pro_msg = await db.fetchone(
                "SELECT layer, role FROM conversation_messages WHERE id = ?",
                (body["messageId"],),
            )
            assert pro_msg is not None
            assert pro_msg["layer"] == "proactive_followup"
            assert pro_msg["role"] == "assistant"

            # 3. Repeat call for same message -> not sent
            res2 = await client.post(
                "/api/chat/proactive",
                headers=headers,
                json={"lastMessageId": "msg-pro-1"},
            )
            assert res2.status_code == 200
            assert res2.json()["sent"] is False


class TestChannelProactiveSweep:
    async def test_channel_agnostic_sweep_via_pigeon_adapter(self, db: Database) -> None:
        clear_learning_config_cache(db)
        # 10:00 Asia/Ho_Chi_Minh = 03:00 UTC
        now_dt = datetime(2026, 12, 29, 3, 0, 0, tzinfo=UTC)
        h = Harness(db, now=now_dt)
        conn_id = await h.connect(ring="ring-proactive")
        await save_learning_config(
            db,
            {
                "proactive": {
                    "channelsEnabled": True,
                    "channelIdleMinutes": 20,
                    "channelMaxPerSession": 1,
                }
            },
            now=now_dt,
        )

        sid_ok = session_id_for(conn_id, "c-ok")
        sid_err = session_id_for(conn_id, "c-err")
        sid_paused = session_id_for(conn_id, "c-paused")

        origin_ok = ConversationOrigin(
            channel="pigeon", connection_id=conn_id, external_user_id="c-ok"
        )
        origin_err = ConversationOrigin(
            channel="pigeon", connection_id=conn_id, external_user_id="c-err"
        )
        origin_paused = ConversationOrigin(
            channel="pigeon", connection_id=conn_id, external_user_id="c-paused"
        )

        # Seed in order so c-err runs first (fails), c-ok runs second (succeeds), c-paused is skipped
        await _seed_turn(
            db,
            session_id=sid_paused,
            user_msg_id="u-p",
            assistant_msg_id="a-p",
            origin=origin_paused,
            created_at=now_dt - timedelta(minutes=30),
        )
        await set_contact_bot_pause(
            db,
            conn_id,
            "c-paused",
            (now_dt + timedelta(minutes=60)).isoformat().replace("+00:00", "Z"),
        )

        await _seed_turn(
            db,
            session_id=sid_ok,
            user_msg_id="u-ok",
            assistant_msg_id="a-ok",
            origin=origin_ok,
            created_at=now_dt - timedelta(minutes=25),
        )
        await _seed_turn(
            db,
            session_id=sid_err,
            user_msg_id="u-err",
            assistant_msg_id="a-err",
            origin=origin_err,
            created_at=now_dt - timedelta(minutes=22),
        )

        # First send_text (for c-err, newest updated_at) fails; second (for c-ok) succeeds
        h.pigeon.failures.append(RuntimeError("gateway down"))

        summary = await run_channel_proactive_sweep(
            h.app.state.runtime,
            worker=h.worker,
            now=now_dt,
        )
        assert summary["scanned"] == 3
        assert summary["sent"] == 1
        assert summary["skipped"] == 1
        assert summary["errors"] == 1

        assert len(h.pigeon.sent) == 1
        assert h.pigeon.sent[0][0] == "c-ok"

        conv_ok = await db.fetchone(
            "SELECT proactive_count, last_proactive_for_msg_id FROM conversations WHERE session_id = ?",
            (sid_ok,),
        )
        assert conv_ok is not None
        assert conv_ok["proactive_count"] == 1
        assert conv_ok["last_proactive_for_msg_id"] == "a-ok"
