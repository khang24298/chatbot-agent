"""What a chat channel has to provide. Nothing outside an adapter knows one channel from another."""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, ClassVar, Literal

import httpx

from app.channels.text import to_plain_text
from app.llm.types import ImageAttachment, SupportLang


@dataclass(frozen=True, slots=True)
class CredentialField:
    """One input of the connection form in /admin. Values are stored encrypted."""

    name: str
    label: str
    help: str = ""
    required: bool = True


@dataclass(frozen=True, slots=True)
class ChannelContext:
    """The bot account an adapter call is for."""

    connection_id: str
    credentials: Mapping[str, str]
    # Random value made for this connection. Channels that let us choose a webhook secret send it
    # back with every event.
    webhook_secret: str
    http: httpx.AsyncClient


@dataclass(frozen=True, slots=True)
class WebhookRequest:
    method: str
    # Keys are lower case.
    headers: Mapping[str, str]
    query: Mapping[str, str]
    body: bytes

    def json(self) -> Any:
        """Raises WebhookRejected when the body is not JSON."""
        try:
            return json.loads(self.body)
        except ValueError as exc:
            raise WebhookRejected(400, "Invalid JSON body") from exc


@dataclass(frozen=True, slots=True)
class InboundMessage:
    """One customer message."""

    # Unique within the connection and the same when the channel delivers the event again.
    message_id: str
    # Where the reply goes; one conversation per chat.
    chat_id: str
    user_id: str
    # Name of the customer as the channel reports it.
    display_name: str | None = None
    # None for stickers, voice and other messages without words.
    text: str | None = None
    # Whatever `fetch_image` needs to load each picture: a URL, a file id.
    images: tuple[str, ...] = ()
    lang: SupportLang = "vi"


@dataclass(slots=True)
class WebhookResult:
    messages: list[InboundMessage] = field(default_factory=list)
    # What the channel expects back, e.g. a verification challenge. A str is sent as plain text.
    body: dict[str, Any] | str = field(default_factory=lambda: {"ok": True})


class WebhookRejected(Exception):
    """The request is not a genuine event of this channel."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class ChannelSendError(Exception):
    """The channel did not confirm a send. Never put credentials in the message: it is shown."""

    def __init__(
        self,
        message: str,
        *,
        # True when the channel said it did not send. A timeout or gateway error is unclear.
        refused: bool = False,
        # Refused for now: safe to send again, the customer cannot get the message twice.
        temporary: bool = False,
        # Refused because the bot used up its message quota.
        quota_exceeded: bool = False,
    ) -> None:
        super().__init__(message)
        self.refused = refused or temporary or quota_exceeded
        self.temporary = temporary
        self.quota_exceeded = quota_exceeded


class ChannelAdapter(ABC):
    """Translates one channel's API. Stateless: one instance serves all its connections."""

    # Stored with connections and conversations, so never change it once in use.
    type: ClassVar[str]
    label: ClassVar[str]
    credential_fields: ClassVar[tuple[CredentialField, ...]] = ()
    # Shown above the form: how to get the credentials.
    setup_help: ClassVar[str] = ""
    # Longest text one message may hold; longer replies are split.
    max_text_chars: ClassVar[int] = 2000
    # Formatting mode for the admin console composer ("plain", "markdown", or "zalo-markdown").
    rich_format: ClassVar[Literal["plain", "markdown", "zalo-markdown"]] = "plain"
    # Added to a custom agent's prompt: how replies should be written for this channel.
    reply_notes: ClassVar[str] = ""
    # True when `connect` registers the webhook; otherwise the admin copies the address by hand.
    can_connect: ClassVar[bool] = False

    @abstractmethod
    def receive(self, ctx: ChannelContext, request: WebhookRequest) -> WebhookResult:
        """Check that the request is genuine (raise WebhookRejected) and read its messages.

        Leave out what the bot must not answer: its own messages, other bots, group chats.
        """

    @abstractmethod
    async def send_text(self, ctx: ChannelContext, chat_id: str, text: str) -> None:
        """Send one message. Raises ChannelSendError unless the channel confirmed it."""

    async def send_typing(self, ctx: ChannelContext, chat_id: str) -> None:
        """Show that a reply is being written. Optional; failures are ignored."""
        return None

    async def fetch_image(self, ctx: ChannelContext, ref: str) -> ImageAttachment:
        """Load a picture named in `InboundMessage.images`. Raise when it cannot be read."""
        raise NotImplementedError(f"{self.type} does not load pictures")

    async def connect(self, ctx: ChannelContext, webhook_url: str) -> None:
        """Register the webhook with the channel. Raises ChannelSendError."""
        raise NotImplementedError(f"{self.type} has no webhook registration")

    def format_reply(self, markdown: str) -> str:
        return to_plain_text(markdown)
