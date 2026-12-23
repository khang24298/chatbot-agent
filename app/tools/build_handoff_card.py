"""Agent tool: build_handoff_card (Zalo VI / Telegram EN / Email + handoff_leads log)."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.agent.prompt import (
    OFFICIAL_SUPPORT_EMAIL,
    OFFICIAL_TELEGRAM_HANDLE,
    OFFICIAL_ZALO_PHONE,
)
from app.llm.types import HandoffCard, SupportLang
from app.storage.db import Database

if TYPE_CHECKING:
    from app.persona.types import AgentPersonaConfig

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


def create_static_handoff_card(
    args: BuildHandoffCardArgs,
    persona: AgentPersonaConfig | None = None,
) -> HandoffCard:
    os_part = f" | OS: {args.os}" if args.os else ""
    brand_name = (
        persona.brand_name.strip() if persona and persona.brand_name.strip() else "Local MCP"
    )
    zalo_phone = (
        persona.contacts.zalo_phone.strip()
        if persona and persona.contacts.zalo_phone and persona.contacts.zalo_phone.strip()
        else OFFICIAL_ZALO_PHONE
    )
    telegram_handle = (
        persona.contacts.telegram_handle.strip()
        if persona and persona.contacts.telegram_handle and persona.contacts.telegram_handle.strip()
        else OFFICIAL_TELEGRAM_HANDLE
    )
    support_email = (
        persona.contacts.support_email.strip()
        if persona and persona.contacts.support_email and persona.contacts.support_email.strip()
        else OFFICIAL_SUPPORT_EMAIL
    )

    secondary = {
        "channel": "email",
        "contactValue": support_email,
        "contactUrl": f"mailto:{support_email}",
    }

    if args.lang == "vi":
        templates_vi = persona.contacts.handoff_templates_vi if persona else None
        raw_title_vi = templates_vi.get(args.intent) if templates_vi else None
        custom_title_vi = raw_title_vi.strip() if raw_title_vi else None
        return HandoffCard(
            channel="zalo",
            intent=args.intent,
            lang="vi",
            title=custom_title_vi or _TITLES_VI[args.intent],
            contact_value=f"Zalo {zalo_phone}",
            contact_url=f"https://zalo.me/{zalo_phone}",
            summary=args.summary,
            copy_text=(
                f"[{brand_name}] {_INTENT_LABELS_VI[args.intent]}{os_part}\n"
                f"Nội dung: {args.summary}\nZalo: {zalo_phone}"
            ),
            secondary_channel=secondary,
        )

    templates_en = persona.contacts.handoff_templates_en if persona else None
    raw_title_en = templates_en.get(args.intent) if templates_en else None
    custom_title_en = raw_title_en.strip() if raw_title_en else None
    tg_handle = telegram_handle.lstrip("@")
    return HandoffCard(
        channel="telegram",
        intent=args.intent,
        lang="en",
        title=custom_title_en or _TITLES_EN[args.intent],
        contact_value=f"Telegram {telegram_handle}",
        contact_url=f"https://t.me/{tg_handle}",
        summary=args.summary,
        copy_text=(
            f"[{brand_name}] {_INTENT_LABELS_EN[args.intent]}{os_part}\n"
            f"Details: {args.summary}\nTelegram: {telegram_handle} | Email: {support_email}"
        ),
        secondary_channel=secondary,
    )


async def execute_build_handoff_card(
    args: BuildHandoffCardArgs,
    *,
    db: Database,
    persona: AgentPersonaConfig | None = None,
    now: Callable[[], datetime] | None = None,
    id_generator: Callable[[], str] | None = None,
) -> tuple[HandoffCard, dict[str, Any]]:
    card = create_static_handoff_card(args, persona)
    lead_id = id_generator() if id_generator else f"lead_{uuid.uuid4()}"
    dt = now() if now else datetime.now(UTC)
    created_at = dt.astimezone(UTC).isoformat().replace("+00:00", "Z")

    logged = False
    try:
        await db.execute(
            """INSERT INTO handoff_leads (id, lang, intent, os, summary, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (lead_id, args.lang, args.intent, args.os, args.summary, created_at),
            commit=True,
        )
        logged = True
    except Exception as exc:  # noqa: BLE001
        logger.warning("build_handoff_card: failed to persist lead in SQLite: %s", exc)

    return card, {
        "card": handoff_card_to_api_dict(card),
        "leadId": lead_id,
        "logged": logged,
    }
