"""Agent tool: build_handoff_card (Zalo VI / Telegram EN / Email + handoff_leads log)."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.agent.prompt import (
    OFFICIAL_SUPPORT_EMAIL,
    OFFICIAL_TELEGRAM_HANDLE,
    OFFICIAL_ZALO_PHONE,
)
from app.llm.types import HandoffCard, SupportLang
from app.storage.db import Database

logger = logging.getLogger(__name__)

HandoffIntent = Literal[
    "buy_pro",
    "setup_service",
    "troubleshooting_escalation",
    "general_contact",
]

HANDOFF_INTENT_VALUES: tuple[HandoffIntent, ...] = (
    "buy_pro",
    "setup_service",
    "troubleshooting_escalation",
    "general_contact",
)


class BuildHandoffCardArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intent: HandoffIntent
    os: str | None = Field(default=None, max_length=64)
    summary: str = Field(..., min_length=1, max_length=600)
    lang: SupportLang

    @field_validator("os", "summary", mode="before")
    @classmethod
    def _strip_strings(cls, v: Any) -> Any:
        return v.strip() if isinstance(v, str) else v


_TITLES_VI: dict[HandoffIntent, str] = {
    "buy_pro": "Đặt mua Local MCP Pro (20.000đ/tháng/máy — QR thủ công)",
    "setup_service": "Đặt dịch vụ cài hộ 100.000đ/máy (~10 phút)",
    "troubleshooting_escalation": "Hỗ trợ kỹ thuật trực tiếp qua Zalo",
    "general_contact": "Liên hệ hỗ trợ Local MCP qua Zalo",
}

_TITLES_EN: dict[HandoffIntent, str] = {
    "buy_pro": "Order Local MCP Pro (20,000 VND/mo/device — manual QR)",
    "setup_service": "Book 100,000 VND One-Time Setup Service (~10 min)",
    "troubleshooting_escalation": "Direct Technical Support via Telegram",
    "general_contact": "Contact Local MCP Support via Telegram",
}

_INTENT_LABELS_VI: dict[HandoffIntent, str] = {
    "buy_pro": "Mua gói Pro (20.000đ/tháng/máy)",
    "setup_service": "Dịch vụ cài hộ 100.000đ/máy",
    "troubleshooting_escalation": "Hỗ trợ xử lý lỗi",
    "general_contact": "Liên hệ chung",
}

_INTENT_LABELS_EN: dict[HandoffIntent, str] = {
    "buy_pro": "Pro plan (20,000 VND/month/device)",
    "setup_service": "One-time setup service (100,000 VND/device)",
    "troubleshooting_escalation": "Troubleshooting escalation",
    "general_contact": "General inquiry",
}


def handoff_card_to_api_dict(card: HandoffCard) -> dict[str, Any]:
    out: dict[str, Any] = {
        "channel": card.channel,
        "intent": card.intent,
        "lang": card.lang,
        "title": card.title,
        "contactValue": card.contact_value,
        "contactUrl": card.contact_url,
        "summary": card.summary,
        "copyText": card.copy_text,
    }
    if card.secondary_channel is not None:
        out["secondaryChannel"] = dict(card.secondary_channel)
    return out


def create_static_handoff_card(args: BuildHandoffCardArgs) -> HandoffCard:
    os_part = f" | OS: {args.os}" if args.os else ""
    secondary = {
        "channel": "email",
        "contactValue": OFFICIAL_SUPPORT_EMAIL,
        "contactUrl": f"mailto:{OFFICIAL_SUPPORT_EMAIL}",
    }

    if args.lang == "vi":
        return HandoffCard(
            channel="zalo",
            intent=args.intent,
            lang="vi",
            title=_TITLES_VI[args.intent],
            contact_value=f"Zalo {OFFICIAL_ZALO_PHONE}",
            contact_url=f"https://zalo.me/{OFFICIAL_ZALO_PHONE}",
            summary=args.summary,
            copy_text=(
                f"[Local MCP] {_INTENT_LABELS_VI[args.intent]}{os_part}\n"
                f"Nội dung: {args.summary}\nZalo: {OFFICIAL_ZALO_PHONE}"
            ),
            secondary_channel=secondary,
        )

    tg_handle = OFFICIAL_TELEGRAM_HANDLE.lstrip("@")
    return HandoffCard(
        channel="telegram",
        intent=args.intent,
        lang="en",
        title=_TITLES_EN[args.intent],
        contact_value=f"Telegram {OFFICIAL_TELEGRAM_HANDLE}",
        contact_url=f"https://t.me/{tg_handle}",
        summary=args.summary,
        copy_text=(
            f"[Local MCP] {_INTENT_LABELS_EN[args.intent]}{os_part}\n"
            f"Details: {args.summary}\nTelegram: {OFFICIAL_TELEGRAM_HANDLE} | Email: {OFFICIAL_SUPPORT_EMAIL}"
        ),
        secondary_channel=secondary,
    )


async def execute_build_handoff_card(
    args: BuildHandoffCardArgs,
    *,
    db: Database,
    now: Callable[[], datetime] | None = None,
    id_generator: Callable[[], str] | None = None,
) -> tuple[HandoffCard, dict[str, Any]]:
    card = create_static_handoff_card(args)
    lead_id = id_generator() if id_generator else f"lead_{uuid.uuid4()}"
    dt = now() if now else datetime.now(UTC)
    created_at = dt.astimezone(UTC).isoformat().replace("+00:00", "Z")

    logged = False
    try:
        await db.execute(
            """INSERT INTO handoff_leads (id, lang, intent, os, summary, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (lead_id, args.lang, args.intent, args.os, args.summary, created_at),
        )
        logged = True
    except Exception as exc:  # noqa: BLE001
        logger.warning("build_handoff_card: failed to persist lead in SQLite: %s", exc)

    return card, {
        "card": handoff_card_to_api_dict(card),
        "leadId": lead_id,
        "logged": logged,
    }
