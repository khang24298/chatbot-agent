"""Zalo Bot Platform (parity with src/channels/zalo-bot.ts). https://bot.zaloplatforms.com/docs/"""

from __future__ import annotations

from typing import Annotated, Any

import httpx
from pydantic import BaseModel, BeforeValidator, Field, ValidationError

from app.channels.base import (
    ChannelAdapter,
    ChannelContext,
    ChannelSendError,
    CredentialField,
    InboundMessage,
    WebhookRejected,
    WebhookRequest,
    WebhookResult,
)
from app.channels.media import download_image
from app.channels.text import to_zalo_markdown
from app.llm.types import ImageAttachment
from app.security.middleware import constant_time_equal

API_BASE = "https://bot-api.zaloplatforms.com"
TIMEOUT_SECONDS = 10.0

# https://bot.zaloplatforms.com/docs/error-code/
_QUOTA_EXCEEDED = 429
# 403 is documented as "system error, try again later", 503 as maintenance.
_TEMPORARY_CODES = frozenset({403, 500, 503})

_Id = Annotated[
    str,
    BeforeValidator(lambda v: str(v) if isinstance(v, int) else v),
    Field(min_length=1, max_length=128),
]


class _From(BaseModel):
    id: _Id
    display_name: str | None = None
    is_bot: bool | None = None


class _Chat(BaseModel):
    id: _Id
    chat_type: str | None = None


class _Message(BaseModel):
    message_id: _Id
    sender: _From = Field(alias="from")
    chat: _Chat
    text: str | None = None
    # Written under an image or a link.
    caption: str | None = None
    link_url: str | None = None
    photo_url: str | None = None


class _Update(BaseModel):
    event_name: str
    message: _Message


def _read_text(message: _Message) -> str | None:
    words = (message.text or "").strip() or (message.caption or "").strip()
    link = (message.link_url or "").strip()
    return "\n".join(part for part in (words, "" if link in words else link) if part) or None


def parse_update(body: Any) -> InboundMessage | None:
    """None for anything we do not answer: group chats, other bots, unknown payloads."""
    # The docs show the event at the top level; also accept it wrapped in `result`.
    if isinstance(body, dict) and body.get("result") is not None:
        body = body["result"]
    try:
        update = _Update.model_validate(body)
    except ValidationError:
        return None
    message = update.message
    if not update.event_name.startswith("message."):
        return None
    if message.sender.is_bot or message.chat.chat_type == "GROUP":
        return None
    photo = (message.photo_url or "").strip()
    return InboundMessage(
        message_id=message.message_id,
        chat_id=message.chat.id,
        user_id=message.sender.id,
        display_name=message.sender.display_name,
        text=_read_text(message),
        images=(photo,) if photo else (),
    )


async def _call(ctx: ChannelContext, method: str, body: dict[str, Any]) -> None:
    try:
        response = await ctx.http.post(
            f"{API_BASE}/bot{ctx.credentials['bot_token']}/{method}",
            json=body,
            timeout=TIMEOUT_SECONDS,
        )
    except (httpx.HTTPError, httpx.InvalidURL):
        # The URL holds the bot token, so the original error is not passed on.
        raise ChannelSendError(f"zalo {method}: network error") from None
    try:
        data = response.json()
    except ValueError:
        data = None
    if not isinstance(data, dict):
        data = {}
    status = response.status_code
    if status < 300 and data.get("ok") is True:
        return
    code = data.get("error_code") or status
    refused = data.get("ok") is False or status == 503 or 400 <= status < 500
    detail = f"zalo {method}: HTTP {status} {data.get('error_code') or ''} {data.get('description') or ''}"
    raise ChannelSendError(
        " ".join(detail.split()),
        refused=refused,
        temporary=refused and code in _TEMPORARY_CODES,
        quota_exceeded=refused and code == _QUOTA_EXCEEDED,
    )


class ZaloBotAdapter(ChannelAdapter):
    type = "zalo-bot"
    label = "Zalo Bot"
    credential_fields = (
        CredentialField("bot_token", "Bot Token", help="Zalo gửi token khi tạo bot."),
    )
    setup_help = (
        'Trong Zalo, mở "Zalo Bot Manager", chọn "Tạo bot" và sao chép token. '
        "Phần mô tả của bot nên ghi rõ đây là AI và tin nhắn được lưu lại."
    )
    max_text_chars = 2000
    rich_format = "zalo-markdown"
    reply_notes = (
        "- Zalo hỗ trợ Markdown cơ bản (**đậm**, *nghiêng*, `mã`, danh sách `- `), "
        "không dùng bảng hay khối code ```. Mỗi lệnh nằm riêng một dòng để khách dễ chép.\n"
        "- Ngắn gọn, thường dưới 900 ký tự."
    )
    can_connect = True

    def format_reply(self, markdown: str) -> str:
        return to_zalo_markdown(markdown)

    def receive(self, ctx: ChannelContext, request: WebhookRequest) -> WebhookResult:
        token = request.headers.get("x-bot-api-secret-token", "")
        if not constant_time_equal(token, ctx.webhook_secret):
            raise WebhookRejected(403, "Invalid secret token")
        message = parse_update(request.json())
        return WebhookResult(messages=[message] if message else [])

    async def send_text(self, ctx: ChannelContext, chat_id: str, text: str) -> None:
        await _call(
            ctx,
            "sendMessage",
            {"chat_id": chat_id, "text": text, "parse_mode": "markdown"},
        )

    async def send_typing(self, ctx: ChannelContext, chat_id: str) -> None:
        await _call(ctx, "sendChatAction", {"chat_id": chat_id, "action": "typing"})

    async def fetch_image(self, ctx: ChannelContext, ref: str) -> ImageAttachment:
        return await download_image(ctx.http, ref)

    async def connect(self, ctx: ChannelContext, webhook_url: str) -> None:
        await _call(ctx, "setWebhook", {"url": webhook_url, "secret_token": ctx.webhook_secret})
