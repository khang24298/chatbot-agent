"""Phase 1 tests: Active Learning schema, config store, signal detection & capture hooks."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from app.conversations.store import (
    ConversationOrigin,
    flag_conversation,
    record_conversation_turn,
    record_message_feedback,
)
from app.decision.turn_plan import TurnUnderstanding
from app.decision.types import DecisionOutcome
from app.learning.config_store import (
    clear_learning_config_cache,
    load_learning_config,
    save_learning_config,
)
from app.learning.signals import (
    capture_implicit_turn_signal,
    detect_implicit_turn_signal,
    record_learning_signal,
)
from app.learning.types import ActiveLearningConfig
from app.storage.db import Database


def _make_decision(
    *,
    sales_stage: str = "discovery",
    needs_human: bool = False,
    needs_human_prob: float = 0.1,
    tone: str | None = None,
    turn_intent: str | None = None,
) -> DecisionOutcome:
    return DecisionOutcome(
        provider="heuristic",
        model="heuristic-v1",
        tier="faq_simple",
        tierProbs={"faq_simple": 0.9, "standard_consult": 0.1, "high_stakes_closer": 0.0},
        tierConfidence=0.9,
        salesStage=sales_stage,  # type: ignore[arg-type]
        salesStageProbs={
            "browsing": 0.0,
            "discovery": 0.8 if sales_stage == "discovery" else 0.1,
            "objection": 0.0,
            "ready_to_buy": 0.0,
            "support_escalation": 0.8 if sales_stage == "support_escalation" else 0.1,
        },
        cacheSafe=True,
        cacheSafeProb=0.9,
        needsHuman=needs_human,
        needsHumanProb=needs_human_prob,
        tone=tone,  # type: ignore[arg-type]
        latencyMs=1,
        turnIntent=turn_intent,
    )


class TestMigration0011:
    async def test_tables_and_proactive_columns_exist(self, db: Database) -> None:
        tables = await db.fetchall(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        )
        names = {str(r["name"]) for r in tables}
        assert {"learning_signals", "learning_proposals", "learning_runs"}.issubset(names)

        cols = await db.fetchall("PRAGMA table_info(conversations)")
        col_names = {str(r["name"]) for r in cols}
        assert {"proactive_count", "last_proactive_at", "last_proactive_for_msg_id"}.issubset(
            col_names
        )


class TestLearningConfigStore:
    async def test_load_defaults_and_save_roundtrip(self, db: Database) -> None:
        clear_learning_config_cache(db)
        default_cfg = await load_learning_config(db)
        assert default_cfg.enabled is True
        assert default_cfg.daily_run_hour_local == 2
        assert default_cfg.max_signals_per_run == 60
        assert default_cfg.proactive.widget_enabled is False
        assert default_cfg.proactive.channels_enabled is False
        assert default_cfg.proactive.widget_idle_seconds == 90

        updated = await save_learning_config(
            db,
            {
                "enabled": True,
                "dailyRunHourLocal": 4,
                "maxSignalsPerRun": 80,
                "implicitSignalsEnabled": False,
                "proactive": {
                    "widgetEnabled": True,
                    "channelsEnabled": True,
                    "widgetIdleSeconds": 120,
                    "channelIdleMinutes": 30,
                },
            },
        )
        assert updated.daily_run_hour_local == 4
        assert updated.max_signals_per_run == 80
        assert updated.implicit_signals_enabled is False
        assert updated.proactive.channels_enabled is True
        assert updated.proactive.widget_idle_seconds == 120

        reloaded = await load_learning_config(db, bypass_cache=True)
        assert reloaded == updated

    def test_config_validation_rejects_out_of_bounds(self) -> None:
        with pytest.raises(ValidationError):
            ActiveLearningConfig.model_validate({"dailyRunHourLocal": 25})
        with pytest.raises(ValidationError):
            ActiveLearningConfig.model_validate({"proactive": {"widgetIdleSeconds": 5}})


class TestImplicitSignalDetection:
    def test_requires_prior_assistant_turn(self) -> None:
        assert (
            detect_implicit_turn_signal(
                user_text="Bot trả lời sai rồi",
                has_prior_assistant_turn=False,
            )
            is None
        )

    @pytest.mark.parametrize(
        "text",
        [
            "Trả lời chung chung quá, không đúng ý mình",
            "tra loi vong vo qua, van bi loi",
            "Làm theo vẫn không được bạn ơi",
            "Still not working, you didn't answer my question",
            "That was a wrong answer and completely useless",
        ],
    )
    def test_detects_dissatisfaction_phrases_vi_and_en(self, text: str) -> None:
        det = detect_implicit_turn_signal(user_text=text, has_prior_assistant_turn=True)
        assert det is not None
        assert det.signal_type == "implicit_dissatisfied"
        assert det.polarity == "negative"
        assert det.confidence >= 0.8

    def test_detects_decision_and_understanding_dissatisfaction(self) -> None:
        det_esc = detect_implicit_turn_signal(
            user_text="Mình thử lại rồi nhưng chưa được",
            decision=_make_decision(sales_stage="support_escalation"),
            has_prior_assistant_turn=True,
        )
        assert det_esc is not None
        assert det_esc.signal_type == "implicit_dissatisfied"
        assert "support_escalation" in det_esc.reason

        det_human = detect_implicit_turn_signal(
            user_text="Cho mình gặp kỹ thuật viên",
            decision=_make_decision(needs_human=True, needs_human_prob=0.8),
            has_prior_assistant_turn=True,
        )
        assert det_human is not None
        assert det_human.signal_type == "implicit_dissatisfied"

        det_complaint = detect_implicit_turn_signal(
            user_text="Dịch vụ chán quá",
            understanding=TurnUnderstanding(intent="complaint"),
            has_prior_assistant_turn=True,
        )
        assert det_complaint is not None
        assert det_complaint.signal_type == "implicit_dissatisfied"

    @pytest.mark.parametrize(
        "text",
        [
            "Chuẩn quá, mình chạy được rồi cảm ơn nhé",
            "Thanh cong roi, cam on rat nhieu!",
            "That worked! Thank you so much",
            "Worked! Problem solved.",
        ],
    )
    def test_detects_implicit_positive_phrases(self, text: str) -> None:
        det = detect_implicit_turn_signal(user_text=text, has_prior_assistant_turn=True)
        assert det is not None
        assert det.signal_type == "implicit_positive"
        assert det.polarity == "positive"

    def test_neutral_followup_returns_none(self) -> None:
        det = detect_implicit_turn_signal(
            user_text="Gói Pro có hỗ trợ xuất hóa đơn VAT không?",
            decision=_make_decision(sales_stage="discovery"),
            understanding=TurnUnderstanding(intent="ask_info"),
            has_prior_assistant_turn=True,
        )
        assert det is None


class TestSignalPersistenceAndHooks:
    async def test_record_learning_signal_deduplicates_per_session_message_type(
        self, db: Database
    ) -> None:
        sig1 = await record_learning_signal(
            db,
            session_id="sess_dedup",
            signal_type="rating_down",
            message_id="msg_1",
            reason="Too vague",
        )
        assert sig1 is not None

        # Duplicate of same (session_id, message_id, signal_type) -> None
        sig2 = await record_learning_signal(
            db,
            session_id="sess_dedup",
            signal_type="rating_down",
            message_id="msg_1",
            reason="Duplicate click",
        )
        assert sig2 is None

        # Different signal_type on same message_id -> allowed
        sig3 = await record_learning_signal(
            db,
            session_id="sess_dedup",
            signal_type="flagged",
            message_id="msg_1",
            reason="Flagged too",
        )
        assert sig3 is not None

        rows = await db.fetchall(
            "SELECT signal_type, polarity, priority FROM learning_signals WHERE session_id = ? "
            "ORDER BY priority DESC, signal_type ASC",
            ("sess_dedup",),
        )
        assert len(rows) == 2
        assert all(r["priority"] == 3 and r["polarity"] == "negative" for r in rows)

    async def test_feedback_and_flag_hooks_record_signals(self, db: Database) -> None:
        now = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)
        await record_conversation_turn(
            db,
            session_id="sess_fb",
            lang="vi",
            user_message_id="u_1",
            assistant_message_id="a_1",
            user_content="Cài đặt thế nào?",
            image_count=0,
            assistant_content="Bạn chạy lệnh xyz nhé.",
            layer="rag",
            provider="openai",
            model="gpt-5-mini",
            fallback_used=False,
            sources=["03-install.md"],
            tools_used=[],
            decision_json=None,
            tier_used="standard_consult",
            est_cost_usd=0.001,
            sales_stage="discovery",
            origin=ConversationOrigin(),
            now=now,
        )

        res_down = await record_message_feedback(
            db,
            session_id="sess_fb",
            message_id="a_1",
            rating="down",
            note="Lệnh xyz bị lỗi",
            now=now + timedelta(seconds=10),
        )
        assert res_down.ok is True

        res_up = await record_message_feedback(
            db,
            session_id="sess_fb",
            message_id="a_1",
            rating="up",
            now=now + timedelta(seconds=20),
        )
        assert res_up.ok is True

        await flag_conversation(
            db,
            session_id="sess_fb",
            reason="Manual escalation",
            now=now + timedelta(seconds=30),
        )

        signals = await db.fetchall(
            "SELECT signal_type, polarity, priority, reason, user_question, assistant_answer "
            "FROM learning_signals WHERE session_id = ? ORDER BY created_at ASC",
            ("sess_fb",),
        )
        by_type = {s["signal_type"]: s for s in signals}
        assert set(by_type.keys()) == {"rating_down", "rating_up", "flagged"}
        assert by_type["rating_down"]["priority"] == 3
        assert by_type["rating_down"]["reason"] == "Lệnh xyz bị lỗi"
        assert by_type["rating_down"]["user_question"] == "Cài đặt thế nào?"
        assert by_type["rating_down"]["assistant_answer"] == "Bạn chạy lệnh xyz nhé."
        assert by_type["rating_up"]["priority"] == 2
        assert by_type["rating_up"]["polarity"] == "positive"
        assert by_type["flagged"]["priority"] == 3

    async def test_capture_implicit_turn_signal_targets_prior_assistant_reply(
        self, db: Database
    ) -> None:
        clear_learning_config_cache(db)
        now = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)

        # Turn 1
        await record_conversation_turn(
            db,
            session_id="sess_imp",
            lang="vi",
            user_message_id="u_1",
            assistant_message_id="a_1",
            user_content="Kết nối tunnel bị lỗi 502",
            image_count=0,
            assistant_content="Bạn thử restart lại máy nhé.",
            layer="rag",
            provider="openai",
            model="gpt-5-mini",
            fallback_used=False,
            sources=[],
            tools_used=[],
            decision_json=None,
            tier_used="standard_consult",
            est_cost_usd=0.001,
            sales_stage="discovery",
            origin=ConversationOrigin(channel="zalo", connection_id="conn_1"),
            now=now,
        )

        # Turn 1 has no prior assistant reply -> should not capture
        first = await capture_implicit_turn_signal(
            db,
            session_id="sess_imp",
            user_text="Bot trả lời sai rồi",
            trigger_message_id="u_1",
            current_assistant_message_id="a_1",
            lang="vi",
            channel="zalo",
            now=now,
        )
        assert first is None

        # Turn 2 (even with identical timestamp `now`)
        await record_conversation_turn(
            db,
            session_id="sess_imp",
            lang="vi",
            user_message_id="u_2",
            assistant_message_id="a_2",
            user_content="Trả lời chung chung quá, vẫn bị lỗi",
            image_count=0,
            assistant_content="Xin lỗi bạn, bạn gửi mình log nhé.",
            layer="rag",
            provider="openai",
            model="gpt-5-mini",
            fallback_used=False,
            sources=[],
            tools_used=[],
            decision_json=None,
            tier_used="standard_consult",
            est_cost_usd=0.001,
            sales_stage="support_escalation",
            origin=ConversationOrigin(channel="zalo", connection_id="conn_1"),
            now=now,
        )

        sig_id = await capture_implicit_turn_signal(
            db,
            session_id="sess_imp",
            user_text="Trả lời chung chung quá, vẫn bị lỗi",
            trigger_message_id="u_2",
            current_assistant_message_id="a_2",
            lang="vi",
            channel="zalo",
            decision=_make_decision(sales_stage="support_escalation"),
            understanding=TurnUnderstanding(intent="complaint"),
            now=now,
        )
        assert sig_id is not None

        row = await db.fetchone(
            "SELECT * FROM learning_signals WHERE id = ?",
            (sig_id,),
        )
        assert row is not None
        assert row["signal_type"] == "implicit_dissatisfied"
        assert row["message_id"] == "a_1"  # Targets prior assistant reply!
        assert row["trigger_message_id"] == "u_2"
        assert row["channel"] == "zalo"
        assert row["user_question"] == "Kết nối tunnel bị lỗi 502"
        assert row["assistant_answer"] == "Bạn thử restart lại máy nhé."
        assert row["followup_text"] == "Trả lời chung chung quá, vẫn bị lỗi"

    async def test_capture_implicit_turn_signal_respects_config_toggle(self, db: Database) -> None:
        clear_learning_config_cache(db)
        await save_learning_config(db, {"enabled": True, "implicitSignalsEnabled": False})
        now = datetime(2026, 12, 29, 13, 0, tzinfo=UTC)

        await record_conversation_turn(
            db,
            session_id="sess_off",
            lang="en",
            user_message_id="u_1",
            assistant_message_id="a_1",
            user_content="How do I install?",
            image_count=0,
            assistant_content="Run pip install.",
            layer="rag",
            provider="openai",
            model="gpt-5-mini",
            fallback_used=False,
            sources=[],
            tools_used=[],
            decision_json=None,
            tier_used="faq_simple",
            est_cost_usd=0.0,
            sales_stage="discovery",
            origin=ConversationOrigin(),
            now=now,
        )
        await record_conversation_turn(
            db,
            session_id="sess_off",
            lang="en",
            user_message_id="u_2",
            assistant_message_id="a_2",
            user_content="Still not working",
            image_count=0,
            assistant_content="Let me check.",
            layer="rag",
            provider="openai",
            model="gpt-5-mini",
            fallback_used=False,
            sources=[],
            tools_used=[],
            decision_json=None,
            tier_used="faq_simple",
            est_cost_usd=0.0,
            sales_stage="support_escalation",
            origin=ConversationOrigin(),
            now=now + timedelta(seconds=5),
        )

        sig = await capture_implicit_turn_signal(
            db,
            session_id="sess_off",
            user_text="Still not working",
            trigger_message_id="u_2",
            current_assistant_message_id="a_2",
            lang="en",
            channel="website",
            now=now + timedelta(seconds=5),
        )
        assert sig is None
