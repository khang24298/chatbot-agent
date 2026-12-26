"""Whom customers are sent to: the persona's contacts, or the official ones where it has none."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from app.agent.prompt import (
    OFFICIAL_SUPPORT_EMAIL,
    OFFICIAL_TELEGRAM_HANDLE,
    OFFICIAL_ZALO_PHONE,
)
from app.llm.types import SupportLang

if TYPE_CHECKING:
    from app.persona.types import AgentPersonaConfig

ContactChannel = Literal["zalo", "telegram", "email"]

CONTACT_NAMES: dict[ContactChannel, str] = {
    "zalo": "Zalo",
    "telegram": "Telegram",
    "email": "Email",
}


@dataclass(frozen=True, slots=True)
class OfficialContacts:
    zalo: str
    telegram: str
    email: str
    hotline: str | None = None
    # None: Zalo for Vietnamese (if configured), otherwise Telegram.
    primary: ContactChannel | None = None

    def first(self, lang: SupportLang) -> ContactChannel:
        if self.primary and self.value(self.primary):
            return self.primary
        if lang == "vi" and self.zalo:
            return "zalo"
        if self.telegram:
            return "telegram"
        return "email"

    def second(self, lang: SupportLang) -> ContactChannel:
        primary = self.first(lang)
        if primary != "email" and self.email:
            return "email"
        if lang == "vi" and self.zalo and primary != "zalo":
            return "zalo"
        if self.telegram and primary != "telegram":
            return "telegram"
        return "email"

    def value(self, channel: ContactChannel) -> str:
        return {"zalo": self.zalo, "telegram": self.telegram, "email": self.email}[channel]

    def label(self, channel: ContactChannel) -> str:
        return f"{CONTACT_NAMES[channel]} {self.value(channel)}"

    def url(self, channel: ContactChannel) -> str:
        if channel == "zalo":
            digits = re.sub(r"\D", "", self.zalo)
            return f"https://zalo.me/{re.sub(r'^84(?=[0-9]{9}$)', '0', digits)}"
        if channel == "telegram":
            handle = re.sub(r"^(?:https?://)?(?:t|telegram)\.me/", "", self.telegram.strip())
            return f"https://t.me/{handle.lstrip('@')}"
        return f"mailto:{self.email}"

    def both(self, lang: SupportLang) -> str:
        joiner = "hoặc" if lang == "vi" else "or"
        return f"{self.label(self.first(lang))} {joiner} {self.label(self.second(lang))}"

    def all(self) -> list[str]:
        return [v for v in (self.zalo, self.telegram, self.email, self.hotline) if v]


def official_contacts(persona: AgentPersonaConfig | None) -> OfficialContacts:
    own = persona.contacts if persona is not None else None
    if own is None:
        return OfficialContacts(
            OFFICIAL_ZALO_PHONE, OFFICIAL_TELEGRAM_HANDLE, OFFICIAL_SUPPORT_EMAIL
        )
    return OfficialContacts(
        zalo=(own.zalo_phone or "").strip() or OFFICIAL_ZALO_PHONE,
        telegram=(own.telegram_handle or "").strip() or OFFICIAL_TELEGRAM_HANDLE,
        email=(own.support_email or "").strip() or OFFICIAL_SUPPORT_EMAIL,
        hotline=(own.hotline or "").strip() or None,
        primary=own.primary_contact,
    )
