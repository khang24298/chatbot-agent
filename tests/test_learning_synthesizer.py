"""Phase 2 tests: Daily Active Learning synthesis engine, judge, dedup & daily gate."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, patch

from app.learning.config_store import clear_learning_config_cache, save_learning_config
from app.learning.signals import record_learning_signal
from app.learning.synthesizer import (
    LEARNING_LAST_RUN_DATE_META_KEY,
    check_and_run_daily_learning,
    run_daily_learning_synthesis,
)
from app.llm.types import LLMRequest, LLMResponse, LLMUsage
from app.notify.email import NotifyDeliveryResult
from app.routes import AppRuntime
from app.storage.db import Database
from app.storage.vector_store import SQLiteNumpyVectorStore
from tests.conftest import FakeEmbeddingAdapter, FakeKVStore, make_test_config


class _MockLLMRouter:
    """Mock FallbackLLMRouter returning scripted JSON responses and recording requests."""

    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self._responses = list(responses)
        self.requests: list[LLMRequest] = []

    async def complete(
        self,
        req: LLMRequest,
        *,
        preferred_tier: str | None = None,
        allowed_route_ids: Any = None,
    ) -> LLMResponse:
        self.requests.append(req)
        payload = self._responses.pop(0) if self._responses else {"decisions": [], "proposals": []}
        return LLMResponse(
            content=json.dumps(payload, ensure_ascii=False),
            provider="openai",
            model="mock-gpt",
            usage=LLMUsage(input_tokens=100, output_tokens=80),
        )


def _make_runtime(
    db: Database,
    *,
    now_dt: datetime | None = None,
    daily_token_budget: int = 500_000,
    admin_notify_email: str | None = "admin@example.com",
) -> AppRuntime:
    dt = now_dt or datetime(2026, 12, 29, 2, 15, tzinfo=UTC)
    cfg = make_test_config(
        DAILY_TOKEN_BUDGET=str(daily_token_budget),
        ADMIN_NOTIFY_EMAIL=admin_notify_email,
    )
    kv = FakeKVStore()
    vs = SQLiteNumpyVectorStore(db)
    emb = FakeEmbeddingAdapter()
    return AppRuntime(
        config=cfg,
        db=db,
        kv=kv,
        vector_store=vs,
        embeddings=emb,
        now=lambda: dt,
    )


class TestDailyLearningSynthesizer:
    async def test_dismisses_implicit_false_positive_but_never_dismisses_explicit(
        self, db: Database
    ) -> None:
        clear_learning_config_cache()
        rt = _make_runtime(db)

        sig_implicit = await record_learning_signal(
            db,
            session_id="sess-1",
            message_id="msg-1",
            signal_type="implicit_dissatisfied",
            user_question="Cách cài đặt?",
            assistant_answer="Bạn chạy lệnh npx local-mcp.",
            followup_text="ok thanks",
        )
        sig_flagged = await record_learning_signal(
            db,
            session_id="sess-2",
            message_id="msg-2",
            signal_type="flagged",
            reason="Sai thông tin cổng",
            user_question="Port mặc định là gì?",
            assistant_answer="Port 8080",
        )
        sig_down = await record_learning_signal(
            db,
            session_id="sess-3",
            message_id="msg-3",
            signal_type="rating_down",
            reason="Thiếu bước cấu hình",
            user_question="Cấu hình tunnel thế nào?",
            assistant_answer="Mở app lên.",
        )
        sig_up = await record_learning_signal(
            db,
            session_id="sess-4",
            message_id="msg-4",
            signal_type="rating_up",
            user_question="Lỗi EADDRINUSE xử lý sao?",
            assistant_answer="Bạn kiểm tra process đang chiếm port rồi tắt đi.",
        )
        assert sig_implicit and sig_flagged and sig_down and sig_up

        # Mock LLM tries to dismiss ALL 4 signals (adversarial/buggy LLM output).
        # Synthesizer must dismiss ONLY sig_implicit, and force-create proposals for flagged/down/up.
        mock_router = _MockLLMRouter(
            [
                {
                    "decisions": [
                        {
                            "signalId": sig_implicit,
                            "action": "dismiss",
                            "judgeReason": "User actually said ok thanks; false positive.",
                        },
                        {
                            "signalId": sig_flagged,
                            "action": "dismiss",
                            "judgeReason": "Attempted dismiss of flagged",
                        },
                        {
                            "signalId": sig_down,
                            "action": "dismiss",
                            "judgeReason": "Attempted dismiss of rating_down",
                        },
                        {
                            "signalId": sig_up,
                            "action": "dismiss",
                            "judgeReason": "Attempted dismiss of rating_up",
                        },
                    ],
                    "proposals": [],
                }
            ]
        )

        with patch(
            "app.learning.synthesizer.send_learning_digest_email",
            new=AsyncMock(
                return_value=NotifyDeliveryResult(
                    sent=True, channel="resend", recipient="admin@example.com"
                )
            ),
        ) as mock_email:
            res = await run_daily_learning_synthesis(
                rt,
                trigger_source="manual",
                llm_router=mock_router,  # type: ignore[arg-type]
            )

        assert res.status == "completed"
        assert res.signals_scanned == 4
        assert res.signals_dismissed == 1
        assert res.signals_confirmed == 3
        assert res.proposals_created == 3
        mock_email.assert_awaited_once()

        # Verify untrusted_transcript framing in prompt
        assert len(mock_router.requests) == 1
        user_msg = mock_router.requests[0].messages[1].content
        assert "<untrusted_transcript>" in user_msg
        assert "</untrusted_transcript>" in user_msg

        # Verify DB states
        s_imp = await db.fetchone("SELECT * FROM learning_signals WHERE id = ?", (sig_implicit,))
        assert s_imp is not None and s_imp["status"] == "dismissed"
        assert "false positive" in str(s_imp["judge_reason"])

        for sid in (sig_flagged, sig_down, sig_up):
            row = await db.fetchone("SELECT * FROM learning_signals WHERE id = ?", (sid,))
            assert row is not None
            assert row["status"] == "processed"
            assert row["proposal_id"] is not None

        run_row = await db.fetchone("SELECT * FROM learning_runs WHERE id = ?", (res.run_id,))
        assert run_row is not None
        assert run_row["status"] == "completed"
        assert run_row["proposals_created"] == 3

    async def test_dedup_merges_into_existing_pending_proposal(self, db: Database) -> None:
        clear_learning_config_cache()
        rt = _make_runtime(db)

        sig1 = await record_learning_signal(
            db,
            session_id="sess-a",
            message_id="msg-a",
            signal_type="rating_down",
            user_question="Lỗi kết nối tunnel?",
            assistant_answer="Thử lại sau.",
        )
        assert sig1

        proposal_payload = {
            "mode": "append_section",
            "sourceId": "03-troubleshooting.md",
            "docName": "03-troubleshooting.md",
            "lang": "vi",
            "category": "troubleshooting",
            "accessPolicy": "public",
            "sectionHeading": "## Lỗi kết nối Tunnel",
            "originalSnippet": "",
            "proposedMarkdown": "Kiểm tra firewall và port 443.",
        }

        router1 = _MockLLMRouter(
            [
                {
                    "decisions": [
                        {
                            "signalId": sig1,
                            "action": "propose",
                            "judgeReason": "Missing tunnel troubleshooting step",
                            "proposalRef": "p1",
                        }
                    ],
                    "proposals": [
                        {
                            "proposalRef": "p1",
                            "kind": "fix",
                            "targetType": "kb",
                            "targetId": "03-troubleshooting.md",
                            "topicKey": "tunnel-connect-error",
                            "title": "Bổ sung hướng dẫn lỗi kết nối Tunnel",
                            "diagnosis": "KB thiếu bước kiểm tra firewall.",
                            "rootCause": "missing_kb_fact",
                            "confidence": 0.85,
                            "priority": "medium",
                            "payload": proposal_payload,
                        }
                    ],
                }
            ]
        )

        res1 = await run_daily_learning_synthesis(
            rt,
            trigger_source="manual",
            llm_router=router1,  # type: ignore[arg-type]
        )
        assert res1.proposals_created == 1
        assert res1.proposals_merged == 0

        # Second signal on same (target_type, target_id, topic_key) should merge
        sig2 = await record_learning_signal(
            db,
            session_id="sess-b",
            message_id="msg-b",
            signal_type="flagged",
            user_question="Tunnel không kết nối được?",
            assistant_answer="Chưa rõ.",
        )
        assert sig2

        router2 = _MockLLMRouter(
            [
                {
                    "decisions": [
                        {
                            "signalId": sig2,
                            "action": "propose",
                            "judgeReason": "Same tunnel issue",
                            "proposalRef": "p1",
                        }
                    ],
                    "proposals": [
                        {
                            "proposalRef": "p1",
                            "kind": "fix",
                            "targetType": "kb",
                            "targetId": "03-troubleshooting.md",
                            "topicKey": "tunnel-connect-error",
                            "title": "Bổ sung hướng dẫn lỗi kết nối Tunnel",
                            "diagnosis": "KB thiếu bước kiểm tra firewall.",
                            "rootCause": "missing_kb_fact",
                            "confidence": 0.9,
                            "priority": "high",
                            "payload": proposal_payload,
                        }
                    ],
                }
            ]
        )

        res2 = await run_daily_learning_synthesis(
            rt,
            trigger_source="manual",
            llm_router=router2,  # type: ignore[arg-type]
        )
        assert res2.proposals_created == 0
        assert res2.proposals_merged == 1

        props = await db.fetchall("SELECT * FROM learning_proposals")
        assert len(props) == 1
        assert props[0]["signal_count"] == 2
        assert props[0]["priority"] == "high"
        ev = json.loads(props[0]["evidence_json"])
        assert len(ev) == 2

    async def test_daily_run_gate_prevents_double_run_and_respects_hour(self, db: Database) -> None:
        clear_learning_config_cache()
        await save_learning_config(
            db,
            {"enabled": True, "dailyRunHourLocal": 2, "timezone": "Asia/Ho_Chi_Minh"},
        )

        # 01:30 local (18:30 UTC previous day) -> before configured hour 02:00 -> skipped
        rt_early = _make_runtime(db, now_dt=datetime(2026, 12, 28, 18, 30, tzinfo=UTC))
        assert await check_and_run_daily_learning(rt_early) is None

        # 02:15 local (19:15 UTC previous day) -> runs once
        rt_due = _make_runtime(db, now_dt=datetime(2026, 12, 28, 19, 15, tzinfo=UTC))
        res = await check_and_run_daily_learning(rt_due)
        assert res is not None
        assert res.status == "completed"

        meta = await db.fetchone(
            "SELECT value FROM kb_meta WHERE key = ?",
            (LEARNING_LAST_RUN_DATE_META_KEY,),
        )
        assert meta is not None and meta["value"] == "2026-12-29"

        # Restart at 03:15 local same day -> must NOT double-run
        rt_later = _make_runtime(db, now_dt=datetime(2026, 12, 28, 20, 15, tzinfo=UTC))
        assert await check_and_run_daily_learning(rt_later) is None

    async def test_token_budget_exceeded_stops_llm_batches(self, db: Database) -> None:
        clear_learning_config_cache()
        now_dt = datetime(2026, 12, 29, 2, 15, tzinfo=UTC)
        rt = _make_runtime(db, now_dt=now_dt, daily_token_budget=100)

        # Seed usage exceeding daily_token_budget=100
        await db.execute(
            """INSERT INTO daily_usage_metrics (day, input_tokens, output_tokens)
               VALUES ('2026-12-29', 80, 50)
               ON CONFLICT(day) DO UPDATE SET
                 input_tokens = excluded.input_tokens,
                 output_tokens = excluded.output_tokens""",
            commit=True,
        )

        await record_learning_signal(
            db,
            session_id="sess-budget",
            message_id="m-b",
            signal_type="flagged",
            user_question="Test",
            assistant_answer="Ans",
        )

        mock_router = _MockLLMRouter([])
        res = await run_daily_learning_synthesis(
            rt,
            trigger_source="manual",
            llm_router=mock_router,  # type: ignore[arg-type]
        )
        assert res.status == "completed"
        assert res.signals_scanned == 1
        assert res.proposals_created == 0
        assert len(mock_router.requests) == 0
        assert res.error_message and "budget" in res.error_message.lower()

    async def test_handles_think_blocks_and_batch_llm_failure_fallback(self, db: Database) -> None:
        clear_learning_config_cache()
        rt = _make_runtime(db)

        sig_down = await record_learning_signal(
            db,
            session_id="sess-fb-1",
            message_id="m-fb-1",
            signal_type="rating_down",
            reason="Thiếu bước mở cổng",
            user_question="Lỗi kết nối tunnel?",
            assistant_answer="Thử lại.",
        )
        sig_imp = await record_learning_signal(
            db,
            session_id="sess-fb-2",
            message_id="m-fb-2",
            signal_type="implicit_dissatisfied",
            user_question="Chưa rõ",
            assistant_answer="OK",
        )
        assert sig_down and sig_imp

        class _BrokenRouter:
            async def complete(self, *args: Any, **kwargs: Any) -> LLMResponse:
                return LLMResponse(
                    content="<think>analyzing...</think> {broken json",
                    provider="openai",
                    model="mock-reasoning",
                    usage=LLMUsage(input_tokens=50, output_tokens=50),
                )

        res = await run_daily_learning_synthesis(
            rt,
            trigger_source="manual",
            llm_router=_BrokenRouter(),  # type: ignore[arg-type]
        )
        assert res.status == "completed"
        assert res.error_message and "fallback" in res.error_message.lower()
        # Mandatory rating_down still creates a fallback proposal; implicit remains 'new' for retry
        assert res.proposals_created == 1
        down_row = await db.fetchone(
            "SELECT status, proposal_id FROM learning_signals WHERE id = ?", (sig_down,)
        )
        imp_row = await db.fetchone("SELECT status FROM learning_signals WHERE id = ?", (sig_imp,))
        assert (
            down_row is not None and down_row["status"] == "processed" and down_row["proposal_id"]
        )
        assert imp_row is not None and imp_row["status"] == "new"
