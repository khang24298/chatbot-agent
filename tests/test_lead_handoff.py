"""Handoff guard & Owner Lead Alert tests (1-to-1 parity with test/lead-handoff.test.ts)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Coroutine
from typing import Any

import httpx
import pytest

from app.agent.handoff_guard import (
    contains_phone_number,
    promises_handoff,
    resolve_missing_handoff,
)
from app.agent.loop import (
    SupportAgentDeps,
    SupportAgentInput,
    run_support_agent,
    run_support_agent_stream,
)
from app.decision.turn_plan import TurnPlan
from app.llm.types import LLMRequest, LLMResponse, LLMUsage
from app.notify.email import LeadAlert, notify_lead_once
from app.rag.golden_qa import clear_golden_qa_count_cache
from app.storage.db import Database
from app.storage.vector_store import SQLiteNumpyVectorStore
from tests.conftest import FakeEmbeddingAdapter, FakeKVStore, make_test_config

WEBHOOK = "https://hooks.example.com/lead"
PROMISE = "Em gửi anh phiếu kết nối nhanh để bên em hỗ trợ anh chốt đơn nha."


class _StaticLLM:
    def __init__(self, answer: str) -> None:
        self._answer = answer

    @property
    def provider(self) -> str:
        return "openai-compatible"

    async def complete(self, _req: LLMRequest) -> LLMResponse:
        return LLMResponse(
            content=self._answer,
            usage=LLMUsage(input_tokens=10, cached_input_tokens=0, output_tokens=5),
            finish_reason="stop",
            provider="openai-compatible",
            model="test-model",
        )


class TestLeadHandoff:
    def test_promises_handoff_detects_promises_and_ignores_offers_and_negations(self) -> None:
        assert promises_handoff(PROMISE, "vi") is True
        assert promises_handoff("Em đã chuyển yêu cầu cho nhân viên hỗ trợ.", "vi") is True
        assert promises_handoff("Em có thể chuẩn bị thẻ liên hệ nếu anh cần.", "vi") is False
        assert promises_handoff("Em đã báo giá ở trên rồi ạ.", "vi") is False
        for claim in (
            "Em đã ghi nhận thông tin và chuyển cho kỹ thuật ạ.",
            "Em đã gửi thông tin cho đội ngũ hỗ trợ rồi ạ.",
            "Em đã báo cho bên em xử lý rồi ạ.",
            "Em đã báo shop rồi ạ.",
            "Em đã chuyển thông tin rồi nha.",
        ):
            assert promises_handoff(claim, "vi") is True, claim
        for plain in (
            "Dạ em đã ghi nhận thông tin ạ.",
            "Em đã ghi nhận yêu cầu của anh, cần gì anh cứ nhắn nhé.",
            "Em đã gửi thông tin bảng giá ở trên ạ.",
            "Anh đã chuyển khoản cho shop thì gửi em ảnh nhé.",
        ):
            assert promises_handoff(plain, "vi") is False, plain
        assert promises_handoff("I've forwarded this to our team.", "en") is True

    def test_polite_offers_are_not_treated_as_promises(self) -> None:
        offers = [
            "Anh có cần em gửi phiếu liên hệ không?",
            "Nếu anh muốn, em gửi phiếu liên hệ nhé.",
            "Nếu anh mua 2 máy giá 40.000đ/tháng, em gửi anh phiếu liên hệ nha.",
            "Em gửi anh phiếu liên hệ nhé?",
            "Em gửi phiếu liên hệ cho anh được không ạ?",
            "Em gửi anh phiếu liên hệ nếu anh đồng ý nha.",
            "Khi nào anh sẵn sàng thì em tạo phiếu liên hệ ạ.",
            "Anh muốn thì em gửi anh phiếu liên hệ ạ.",
        ]
        for offer in offers:
            assert promises_handoff(offer, "vi") is False, offer
        assert promises_handoff("Would you like me to send a contact card?", "en") is False

    def test_promises_with_trailing_question_or_condition_still_match(self) -> None:
        promises = [
            "Em gửi anh phiếu liên hệ bên dưới, nếu cần gì thêm anh cứ nhắn nhé.",
            "Em gửi anh phiếu liên hệ bên dưới, anh còn cần hỏi gì không ạ?",
            "Anh muốn mua 2 máy Pro nên em gửi anh phiếu liên hệ bên dưới ạ.",
            "Anh có cần cài hộ không? Em gửi anh phiếu liên hệ bên dưới ạ.",
            "Nếu anh cần gấp thì yên tâm, em đã chuyển yêu cầu cho kỹ thuật rồi ạ.",
        ]
        for promise in promises:
            assert promises_handoff(promise, "vi") is True, promise

    def test_contains_phone_number_excludes_official_zalo_and_prices(self) -> None:
        own = ("0988777666",)
        assert contains_phone_number("zalo mình 0901 234 567 nhé", own) is True
        assert contains_phone_number("0988777666 phải số shop không", own) is False
        assert contains_phone_number("zalo 0988 777 666 đúng không", own) is False
        assert (
            contains_phone_number("+84 988.777.666 đúng không, số mình 0901 234 567", own) is True
        )
        assert contains_phone_number("2 máy 40000 cộng cài 200000", own) is False

    def test_resolve_missing_handoff_picks_intent_and_skips_unneeded(self) -> None:
        assert (
            resolve_missing_handoff(
                query="Free có đọc ảnh không",
                answer="Dạ vâng ạ.",
                lang="vi",
                sales_pro=True,
            )
            is None
        )
        assert (
            resolve_missing_handoff(
                query="chốt nhé",
                answer="Dạ vâng ạ.",
                lang="vi",
                sales_pro=True,
                sales_stage="ready_to_buy",
            )
            == "buy_pro"
        )
        assert (
            resolve_missing_handoff(
                query="đặt cài hộ 1 máy",
                answer="Dạ vâng ạ.",
                lang="vi",
                sales_pro=True,
                sales_stage="ready_to_buy",
            )
            == "setup_service"
        )
        assert (
            resolve_missing_handoff(
                query="ok",
                answer="Dạ vâng ạ.",
                lang="vi",
                sales_pro=False,
                sales_stage="ready_to_buy",
            )
            is None
        )

    @pytest.mark.parametrize(
        ("query", "answer", "plan", "expected"),
        [
            (
                "ok",
                "Dạ vâng ạ.",
                TurnPlan(action="handoff", card_policy="required", handoff_intent="setup_service"),
                "setup_service",
            ),
            # The stage alone no longer forces a card.
            ("giá gói Pro bao nhiêu", "Dạ 20.000đ ạ.", TurnPlan(card_policy="blocked"), None),
            ("giá gói Pro bao nhiêu", "Dạ 20.000đ ạ.", TurnPlan(card_policy="allowed"), None),
            ("Pro nhé 0901 234 567", "Dạ vâng ạ.", TurnPlan(card_policy="blocked"), "buy_pro"),
            ("ok", PROMISE, TurnPlan(card_policy="blocked"), "general_contact"),
        ],
    )
    def test_resolve_missing_handoff_follows_plan(
        self, query: str, answer: str, plan: TurnPlan, expected: str | None
    ) -> None:
        got = resolve_missing_handoff(
            query=query,
            answer=answer,
            lang="vi",
            sales_pro=True,
            sales_stage="ready_to_buy",
            plan=plan,
        )
        assert got == expected

    @pytest.mark.asyncio
    @pytest.mark.parametrize("stream", [False, True])
    async def test_promised_handoff_creates_card_logs_lead_and_notifies_owner(
        self,
        db: Database,
        fake_kv: FakeKVStore,
        stream: bool,
    ) -> None:
        clear_golden_qa_count_cache(db)
        webhook_payloads: list[dict[str, Any]] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            if str(request.url) == WEBHOOK:
                webhook_payloads.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(200, json={})

        bg_tasks: list[Coroutine[Any, Any, Any]] = []
        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
            deps = SupportAgentDeps(
                db=db,
                kv=fake_kv,
                vector_store=SQLiteNumpyVectorStore(db),
                embeddings=FakeEmbeddingAdapter(dimensions=3),
                llm=_StaticLLM(PROMISE),
                primary_model="test-model",
                escalation_model="test-model",
                config=make_test_config(NOTIFY_WEBHOOK_URL=WEBHOOK),
                http_client=http_client,
                wait_until=lambda coro: bg_tasks.append(coro),
            )
            inp = SupportAgentInput(
                query="2 máy Pro hết bao nhiêu, nhờ shop liên hệ anh nhé",
                lang="vi",
                session_id="sess-lead-1",
                admin_base_url="https://example.com",
            )

            if stream:
                events = [ev async for ev in run_support_agent_stream(inp, deps)]
                done_events = [ev for ev in events if ev.type == "done"]
                assert len(done_events) == 1
                result = done_events[0].result
                assert result is not None
            else:
                result = await run_support_agent(inp, deps)

            if bg_tasks:
                await asyncio.gather(*bg_tasks)

        assert result.handoff_card is not None
        assert result.handoff_card.intent == "buy_pro"
        assert result.cache_written is False

        lead_row = await db.fetchone("SELECT COUNT(*) AS count FROM handoff_leads")
        assert lead_row is not None and int(lead_row["count"]) == 1

        assert len(webhook_payloads) == 1
        assert webhook_payloads[0]["event"] == "lead.created"
        assert "nhờ shop liên hệ" in webhook_payloads[0]["alert"]["userMessage"]

    @pytest.mark.asyncio
    async def test_normal_question_creates_no_handoff_or_webhook(
        self,
        db: Database,
        fake_kv: FakeKVStore,
    ) -> None:
        clear_golden_qa_count_cache(db)
        webhook_payloads: list[dict[str, Any]] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            if str(request.url) == WEBHOOK:
                webhook_payloads.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(200, json={})

        bg_tasks: list[Coroutine[Any, Any, Any]] = []
        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
            deps = SupportAgentDeps(
                db=db,
                kv=fake_kv,
                vector_store=SQLiteNumpyVectorStore(db),
                embeddings=FakeEmbeddingAdapter(dimensions=3),
                llm=_StaticLLM("Dạ bản Free không đọc được ảnh ạ."),
                primary_model="test-model",
                escalation_model="test-model",
                config=make_test_config(NOTIFY_WEBHOOK_URL=WEBHOOK),
                http_client=http_client,
                wait_until=lambda coro: bg_tasks.append(coro),
            )
            result = await run_support_agent(
                SupportAgentInput(
                    query="Free có đọc ảnh không",
                    lang="vi",
                    session_id="sess-normal-1",
                ),
                deps,
            )
            if bg_tasks:
                await asyncio.gather(*bg_tasks)

        assert result.handoff_card is None
        lead_row = await db.fetchone("SELECT COUNT(*) AS count FROM handoff_leads")
        assert lead_row is not None and int(lead_row["count"]) == 0
        assert len(webhook_payloads) == 0

    @pytest.mark.asyncio
    async def test_dedups_lead_alert_within_1h_but_forces_alert_when_phone_left(
        self,
        db: Database,
        fake_kv: FakeKVStore,
    ) -> None:
        clear_golden_qa_count_cache(db)
        webhook_payloads: list[dict[str, Any]] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            if str(request.url) == WEBHOOK:
                webhook_payloads.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(200, json={})

        bg_tasks: list[Coroutine[Any, Any, Any]] = []
        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
            deps = SupportAgentDeps(
                db=db,
                kv=fake_kv,
                vector_store=SQLiteNumpyVectorStore(db),
                embeddings=FakeEmbeddingAdapter(dimensions=3),
                llm=_StaticLLM(PROMISE),
                primary_model="test-model",
                escalation_model="test-model",
                config=make_test_config(NOTIFY_WEBHOOK_URL=WEBHOOK),
                http_client=http_client,
                wait_until=lambda coro: bg_tasks.append(coro),
            )

            for msg in (
                "Mình muốn mua Pro, shop liên hệ nhé",
                "Mua Pro thì shop liên hệ mình nha",
            ):
                await run_support_agent(
                    SupportAgentInput(
                        query=msg,
                        lang="vi",
                        session_id="sess-dedup-1",
                        admin_base_url="https://example.com",
                    ),
                    deps,
                )
                if bg_tasks:
                    await asyncio.gather(*bg_tasks)
                    bg_tasks.clear()

            assert len(webhook_payloads) == 1

            # User leaves a phone number -> force=True bypasses 1h dedup
            await run_support_agent(
                SupportAgentInput(
                    query="Mua Pro, zalo mình 0901234567",
                    lang="vi",
                    session_id="sess-dedup-1",
                    admin_base_url="https://example.com",
                ),
                deps,
            )
            if bg_tasks:
                await asyncio.gather(*bg_tasks)
                bg_tasks.clear()

            assert len(webhook_payloads) == 2

    @pytest.mark.asyncio
    async def test_notify_lead_once_retries_after_failure_and_dedups_after_success(
        self,
        fake_kv: FakeKVStore,
    ) -> None:
        config = make_test_config(NOTIFY_WEBHOOK_URL=WEBHOOK)
        alert = LeadAlert(
            session_id="s1",
            intent="buy_pro",
            title="Đặt mua",
            summary="x",
            user_message="x",
            admin_url="https://example.com/admin",
            timestamp="2026-12-22T00:00:00.000Z",
        )

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _req: httpx.Response(500, text="no"))
        ) as down_client:
            res_down = await notify_lead_once(config, fake_kv, alert, http_client=down_client)
            assert res_down is not None and res_down.sent is False

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _req: httpx.Response(200, json={}))
        ) as up_client:
            res_up = await notify_lead_once(config, fake_kv, alert, http_client=up_client)
            assert res_up is not None and res_up.sent is True
            res_dedup = await notify_lead_once(config, fake_kv, alert, http_client=up_client)
            assert res_dedup is None
