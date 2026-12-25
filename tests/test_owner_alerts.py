"""The owner is told what needs a person, and nobody else gets the customers' messages."""

from __future__ import annotations

import json
from typing import Any

import pytest

import app.routes.public as public
from app.config import parse_config
from app.notify.email import AdminMessage, deliver_to_admin, get_email_notification_status
from app.storage.db import Database
from tests.channel_harness import NOTIFY_URL, Harness
from tests.conftest import make_test_config

RESEND = {"RESEND_API_KEY": "re_x"}
QUESTION = "Bản Free có gì? Số mình 0912345678"


async def _token(h: Harness) -> dict[str, str]:
    session = await h.client.post("/api/chat/session", json={"lang": "vi"})
    return {"Authorization": f"Bearer {session.json()['token']}"}


class TestRecipient:
    def test_there_is_no_default(self) -> None:
        assert parse_config({}).admin_notify_email is None

    @pytest.mark.parametrize("sender", [RESEND, {"SMTP_HOST": "smtp.example"}])
    async def test_without_an_address_no_email_is_sent(
        self, db: Database, sender: dict[str, str]
    ) -> None:
        h = Harness(db, config={**sender, "NOTIFY_WEBHOOK_URL": ""})
        config = h.app.state.runtime.config
        message = AdminMessage(
            event="lead.created", subject="s", html="h", text="t", payload={"a": 1}
        )
        result = await deliver_to_admin(
            config, message, http_client=h.app.state.runtime.http_client
        )
        assert not result.sent and "ADMIN_NOTIFY_EMAIL" in str(result.error)
        assert h.http_requests == []
        status = (await h.admin("GET", "conversations"))["emailNotification"]
        assert (status["configured"], status["missing"]) == (False, "recipient")

    @pytest.mark.parametrize(
        ("settings", "channel", "missing"),
        [
            ({}, "none", "channel"),
            ({**RESEND, "ADMIN_NOTIFY_EMAIL": "a@shop.vn"}, "resend", None),
            # The webhook is the owner's own address, so it needs no email.
            ({"NOTIFY_WEBHOOK_URL": NOTIFY_URL}, "webhook", None),
            ({**RESEND, "NOTIFY_WEBHOOK_URL": NOTIFY_URL}, "webhook", None),
        ],
    )
    def test_status(self, settings: dict[str, str], channel: str, missing: str | None) -> None:
        status = get_email_notification_status(make_test_config(**settings))
        assert (status["channel"], status["missing"]) == (channel, missing)


class TestRatings:
    async def _rate(self, h: Harness, *ratings: str) -> list[dict[str, Any]]:
        auth = await _token(h)
        chat = await h.client.post("/api/chat", headers=auth, json={"message": "Bản Free có gì?"})
        answers = []
        for rating in ratings:
            res = await h.client.post(
                "/api/chat/feedback",
                headers=auth,
                json={"messageId": chat.json()["messageId"], "rating": rating},
            )
            answers.append(res.json())
        return answers

    async def test_good_ratings_are_reported_only_when_asked(self, db: Database) -> None:
        h = Harness(db)
        await self._rate(h, "up")
        assert h.alerts == []

        h = Harness(db, config={"ADMIN_NOTIFY_ON_RATING": "all"})
        first, again, down = await self._rate(h, "up", "up", "down")
        # Good news is not something a person has to look at.
        assert (first["notified"], first["flagged"]) == (True, False)
        assert again["notified"] is False
        assert (down["notified"], down["flagged"]) == (True, True)
        good, bad = (json.loads(alert) for alert in h.alerts)
        assert (good["event"], bad["event"]) == ("conversation.rated", "conversation.flagged")
        assert "Good rating" in good["subject"] and "Flagged" not in good["text"]


class TestFailuresOnTheWebsite:
    @pytest.mark.parametrize("path", ["/api/chat", "/api/chat?stream=1"])
    async def test_a_failing_model_flags_the_chat(self, db: Database, path: str) -> None:
        h = Harness(db)

        async def down() -> None:
            raise ConnectionError("model is down")

        h.llm.before = down
        res = await h.client.post(path, headers=await _token(h), json={"message": QUESTION})
        assert res.status_code == 200
        [conversation] = await h.conversations(status="flagged")
        assert "model gặp lỗi" in conversation["flagReason"]

    @pytest.mark.parametrize("path", ["/api/chat", "/api/chat?stream=1"])
    async def test_a_crash_keeps_the_message_and_reports_the_phone_number(
        self, db: Database, path: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        h = Harness(db)

        def crash(*_: Any) -> Any:
            raise RuntimeError("agent crashed")

        monkeypatch.setattr(public, "run_support_agent", crash)
        monkeypatch.setattr(public, "run_support_agent_stream", crash)
        auth = await _token(h)
        request = h.client.post(path, headers=auth, json={"message": QUESTION})
        if "stream" in path:
            assert "event: error" in (await request).text
            while tasks := h.app.state.runtime._bg_tasks:
                await next(iter(tasks))
        else:
            with pytest.raises(RuntimeError):
                await request
        [conversation] = await h.conversations(status="flagged")
        assert conversation["lastUserMessage"] == QUESTION
        [alert] = h.alerts
        assert "0912345678" in alert

        # The next question still gives the model strict turns.
        monkeypatch.undo()
        await h.client.post("/api/chat", headers=auth, json={"message": "Alo?"})
        roles = [m.role for m in h.llm.requests[-1].messages if m.role != "system"]
        assert QUESTION in h.llm.prompt()
        assert all(a != b for a, b in zip(roles, roles[1:], strict=False))
