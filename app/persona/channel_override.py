"""What one channel changes in the persona of its agent. Everything else is inherited.

Documents, tools, guardrails, prices and product facts belong to the agent alone: they are not
fields here, and unknown fields are refused.
"""

from __future__ import annotations

import json
import logging
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints

from app.agent.contacts import CONTACT_NAMES, ContactChannel, official_contacts
from app.agent.prompt import EMOJI_RULES, WARMTH_DESC
from app.persona.store import compute_persona_version
from app.persona.types import AgentPersonaConfig, EmojiPolicy, WarmthLevel

logger = logging.getLogger(__name__)


def _blank_is_inherited(value: Any) -> Any:
    return None if isinstance(value, str) and not value.strip() else value


_Blank = BeforeValidator(_blank_is_inherited)
_Pronoun = Annotated[str | None, _Blank, Field(max_length=32)]
_Phrase = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class ChannelPersonaOverride(BaseModel):
    """None, or an empty list, means: as the agent has it."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid", str_strip_whitespace=True)

    bot_pronoun: _Pronoun = Field(default=None, alias="botPronoun")
    user_pronoun: _Pronoun = Field(default=None, alias="userPronoun")
    warmth_level: Annotated[WarmthLevel | None, _Blank] = Field(default=None, alias="warmthLevel")
    use_emoji: Annotated[EmojiPolicy | None, _Blank] = Field(default=None, alias="useEmoji")
    max_paragraph_lines: Annotated[int | None, _Blank] = Field(
        default=None, ge=1, le=10, alias="maxParagraphLines"
    )
    closing_style: Annotated[str | None, _Blank] = Field(
        default=None, max_length=600, alias="closingStyle"
    )
    # Added to the agent's own list: a channel cannot allow what the agent forbids.
    extra_banned_phrases: list[_Phrase] = Field(
        default_factory=list, max_length=30, alias="extraBannedPhrases"
    )
    zalo_phone: Annotated[str | None, _Blank] = Field(
        default=None, max_length=40, alias="zaloPhone"
    )
    telegram_handle: Annotated[str | None, _Blank] = Field(
        default=None, max_length=64, alias="telegramHandle"
    )
    support_email: Annotated[str | None, _Blank] = Field(
        default=None, max_length=120, alias="supportEmail"
    )
    hotline: Annotated[str | None, _Blank] = Field(default=None, max_length=40)
    primary_contact: Annotated[ContactChannel | None, _Blank] = Field(
        default=None, alias="primaryContact"
    )
    notes: Annotated[str | None, _Blank] = Field(default=None, max_length=1000)

    def to_api_dict(self) -> dict[str, Any]:
        """Only the fields that are set."""
        return self.model_dump(by_alias=True, exclude_defaults=True)


def read_override(raw: str) -> ChannelPersonaOverride:
    """Checked when saved. If it still cannot be read, the channel answers as its agent does."""
    try:
        return ChannelPersonaOverride.model_validate(json.loads(raw))
    except ValueError as exc:
        logger.error("channels: stored persona override is unreadable: %s", exc)
        return ChannelPersonaOverride()


def _given(**values: Any) -> dict[str, Any]:
    return {name: value for name, value in values.items() if value is not None}


def apply_override(
    persona: AgentPersonaConfig, override: ChannelPersonaOverride
) -> AgentPersonaConfig:
    """The persona as this channel uses it, with a version of its own when it differs."""
    register = persona.vi_register.model_copy(
        update=_given(
            bot_pronoun=override.bot_pronoun,
            user_pronoun=override.user_pronoun,
            warmth_level=override.warmth_level,
            use_emoji=override.use_emoji,
        )
        | {
            "banned_phrases": list(
                dict.fromkeys([*persona.vi_register.banned_phrases, *override.extra_banned_phrases])
            )
        }
    )
    merged = persona.model_copy(
        update={
            "vi_register": register,
            "sales_playbook": persona.sales_playbook.model_copy(
                update=_given(
                    closing_style=override.closing_style,
                    max_paragraph_lines=override.max_paragraph_lines,
                )
            ),
            "contacts": persona.contacts.model_copy(
                update=_given(
                    zalo_phone=override.zalo_phone,
                    telegram_handle=override.telegram_handle,
                    support_email=override.support_email,
                    hotline=override.hotline,
                    primary_contact=override.primary_contact,
                )
            ),
        }
    )
    return merged.model_copy(update={"version": compute_persona_version(merged)})


def inherited_settings(persona: AgentPersonaConfig, *, custom_agent: bool) -> dict[str, Any]:
    """What a channel without settings of its own uses, under the names of the override.

    A custom agent describes its voice in its instructions, so there None means: see those.
    """
    register, playbook, contacts = persona.vi_register, persona.sales_playbook, persona.contacts
    voice: dict[str, Any] = {
        "botPronoun": register.bot_pronoun,
        "userPronoun": register.user_pronoun,
        "warmthLevel": register.warmth_level,
        "useEmoji": register.use_emoji,
        "maxParagraphLines": playbook.max_paragraph_lines,
        "closingStyle": playbook.closing_style,
    }
    if custom_agent:
        voice = dict.fromkeys(voice)
    official = official_contacts(persona)
    return {
        **voice,
        "zaloPhone": official.zalo,
        "telegramHandle": official.telegram,
        "supportEmail": official.email,
        "hotline": official.hotline,
        "primaryContact": contacts.primary_contact,
    }


def build_channel_notes(override: ChannelPersonaOverride, reply_notes: str = "") -> str:
    """The same settings in words, added to the prompt of every kind of agent.

    Custom agents and the cost-saver prompt do not show the persona at all, and sample dialogues
    or documents may use other pronouns and contacts than this channel. Empty: nothing to add.
    `reply_notes` is what the adapter says about writing on this channel.
    """
    lines = [reply_notes.strip()] if reply_notes.strip() else []
    address = []
    if override.bot_pronoun:
        address.append(f'tự xưng "{override.bot_pronoun}"')
    if override.user_pronoun:
        address.append(f'gọi khách là "{override.user_pronoun}"')
    if address:
        mirrored = (
            ' Khách tự xưng "anh" hoặc "chị" thì gọi đúng như vậy.'
            if override.user_pronoun == "anh/chị"
            else ""
        )
        lines.append(
            f"- Khi viết tiếng Việt: {', '.join(address)}, kể cả khi câu mẫu hoặc tài liệu xưng "
            f"hô khác.{mirrored}"
        )
    if override.warmth_level:
        lines.append(f"- Giọng điệu: {WARMTH_DESC[override.warmth_level]}")
    if override.use_emoji:
        lines.append(f"- Emoji: {EMOJI_RULES[override.use_emoji]}")
    if override.max_paragraph_lines:
        lines.append(f"- Mỗi đoạn tối đa {override.max_paragraph_lines} dòng.")
    if override.closing_style:
        lines.append(f"- Cách chốt: {override.closing_style}")
    if override.extra_banned_phrases:
        phrases = ", ".join(f'"{phrase}"' for phrase in override.extra_banned_phrases)
        lines.append(f"- Không dùng các cụm từ: {phrases}.")
    contacts = [
        f"{label} {value}"
        for label, value in (
            ("Zalo", override.zalo_phone),
            ("Telegram", override.telegram_handle),
            ("Email", override.support_email),
            ("Hotline", override.hotline),
        )
        if value
    ]
    if contacts:
        lines.append(
            f"- Liên hệ của kênh này: {' | '.join(contacts)}. Dùng thay cho thông tin cùng loại ở "
            "mọi chỗ khác, kể cả trong tài liệu."
        )
    if override.primary_contact:
        lines.append(f"- Ưu tiên mời khách liên hệ qua {CONTACT_NAMES[override.primary_contact]}.")
    if override.notes:
        lines.append(override.notes)
    if not lines:
        return ""
    body = "\n".join(lines)
    return f"""## Điều chỉnh cho kênh này
Ưu tiên hơn các phần trên về xưng hô, cách viết và thông tin liên hệ; dòng sau ưu tiên hơn dòng trước. Không thay đổi quy tắc bắt buộc, giá, sản phẩm hay chính sách.
{body}"""
