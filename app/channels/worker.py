"""Answers the messages of all chat channels: claim, run the agent, send, record.

The queue is in SQLite, so messages survive a restart. A message runs again only while nothing of
the reply has been sent: a customer never gets an answer twice.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import logging
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx

from app.agent.contacts import official_contacts
from app.agent.loop import (
    MAX_HISTORY_MESSAGES,
    ChatHistoryMessage,
    SupportAgentInput,
    build_fallback_answer,
    run_support_agent,
)
from app.agent.profile import PROFILE_HISTORY_MESSAGES
from app.channels.base import ChannelAdapter, ChannelContext, ChannelSendError, InboundMessage
from app.channels.bot import ResolvedBot, resolve_bot
from app.channels.registry import ChannelRegistry
from app.channels.store import (
    Connection,
    InboxItem,
    claim_next,
    decrypt_credentials,
    enqueue_message,
    finish_message,
    get_connection,
    get_contact,
    mark_contact,
    mark_quota_alerted,
    mark_sending,
    pause_connection,
    prune_inbox,
    record_send_result,
    release_message,
    renew_lease,
    session_id_for,
    take_interrupted_sends,
)
from app.channels.text import render_handoff, split_message
from app.conversations.store import (
    ConversationOrigin,
    flag_conversation,
    get_recent_history,
    iso_utc,
    record_conversation_turn,
    record_unanswered_message,
)
from app.conversations.turns import (
    keep_unanswered,
    notify_lead_for_turn,
    record_agent_turn,
    to_chat_history,
)
from app.learning.signals import capture_implicit_turn_signal
from app.llm.types import ImageAttachment, SupportLang
from app.notify.email import send_channel_quota_alert
from app.routes import AppRuntime
from app.security.middleware import check_daily_token_budget, check_rate_limit
from app.security.redact import redact_secrets

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _Notices:
    """Texts the worker writes itself. {bot}, {user} and {contact} come from the persona."""

    # Shown before the first answer unless the connection has its own text.
    disclosure: str
    unreadable: str
    photo_failed: str
    shortened: str
    over_limit: str
    after_day: str
    after_minutes: str


_NOTICES: dict[SupportLang, _Notices] = {
    "vi": _Notices(
        disclosure=(
            "(Đây là trợ lý AI, trả lời tự động. Tin nhắn được lưu lại, tin nhắn và ảnh được gửi "
            "cho dịch vụ AI để xử lý. {User} đừng gửi mật khẩu, License Key, file .env hay link "
            "có ?key= nhé.)"
        ),
        unreadable=(
            "Dạ {bot} là trợ lý tự động, mới đọc được tin nhắn chữ và ảnh. {User} gõ nội dung cần "
            "hỏi hoặc gửi ảnh chụp màn hình giúp {bot} nhé."
        ),
        photo_failed=(
            "Dạ {bot} chưa mở được ảnh này. {User} gửi lại ảnh, hoặc chép nội dung trong ảnh vào tin "
            "nhắn giúp {bot} nhé."
        ),
        shortened=(
            "(Tin nhắn dài quá nên {bot} chỉ đọc được phần đầu, {user} gửi tiếp phần còn lại giúp {bot} "
            "nhé.)"
        ),
        over_limit=(
            "Dạ {user} nhắn nhiều quá nên {bot} chưa trả lời kịp. Tin nhắn đã được lưu lại, {user} "
            "nhắn lại sau {when} hoặc liên hệ {contact} giúp {bot} nhé."
        ),
        after_day="ngày mai",
        after_minutes="khoảng 10 phút nữa",
    ),
    "en": _Notices(
        disclosure=(
            "(This is an AI assistant that replies automatically. Messages are stored, and messages "
            "and pictures are sent to an AI service. Please do not send passwords, license keys, "
            ".env files or links with ?key=.)"
        ),
        unreadable=(
            "I am an automated assistant and can only read text and pictures. Please type your "
            "question or send a screenshot."
        ),
        photo_failed=("I could not open this picture. Please send it again, or type what it says."),
        shortened="(Your message is long, so I only read the first part. Please send the rest.)",
        over_limit=(
            "You have sent a lot of messages, so I could not answer this one. It is saved. Please "
            "write again {when}, or contact {contact}."
        ),
        after_day="tomorrow",
        after_minutes="in about 10 minutes",
    ),
}

# Tell the agent, and the owner reading the conversation, that there was more than the words.
PHOTO_NOTE = "[Khách gửi kèm ảnh]"
UNSEEN_PHOTO_NOTE = "[Khách gửi kèm ảnh, bot không mở được ảnh]"
UNREADABLE_NOTE = "[Khách gửi nội dung bot không đọc được]"

MAX_CONCURRENT_CHATS = 5
# As much as the conversation log keeps.
MAX_QUERY_CHARS = 4000
MAX_IMAGES = 3
# A chat never ends, but a question from last week is not context for today's.
HISTORY_WINDOW = timedelta(hours=24)

# Tries per message before the customer gets the fallback reply.
MAX_RUNS = 3
RETRY_DELAY_MS = 10_000
# A process that stopped is noticed after this long; running messages renew it.
LEASE_MS = 120_000
LEASE_RENEWAL_SECONDS = 30.0

# Waits between tries when the channel said it did not send.
RESEND_DELAYS = (2.0, 5.0)
# An adapter that hangs must not hold up the other channels.
SEND_TIMEOUT_SECONDS = 30.0
TYPING_TIMEOUT_SECONDS = 5.0
AGENT_TIMEOUT_SECONDS = 300.0

# Notices spend message quota, so at most one a day per chat.
LIMIT_NOTICE_INTERVAL = timedelta(hours=24)
# Channels do not say when a quota resets, so the bot tries again every few hours.
QUOTA_PAUSE = timedelta(hours=6)

# Retries and expired leases are found by looking; new messages wake the loop at once.
POLL_SECONDS = 5.0
PRUNE_INTERVAL = timedelta(hours=1)
# Together with the website's own drain this stays below Docker's 10 s stop grace period.
STOP_SECONDS = 1.5


@dataclass(slots=True)
class _Turn:
    """One message being answered."""

    item: InboxItem
    connection: Connection
    adapter: ChannelAdapter
    ctx: ChannelContext
    session_id: str
    # Whether the customer was already told that this is an AI.
    disclosed: bool
    origin: ConversationOrigin
    bot: ResolvedBot

    @property
    def message(self) -> InboundMessage:
        return self.item.message

    @property
    def own_contacts(self) -> list[str]:
        return official_contacts(self.bot.persona).all()

    @property
    def notices(self) -> _Notices:
        return _NOTICES[self.message.lang]

    def write(self, notice: str, **values: str) -> str:
        """A notice in the pronouns and with the contact of this channel."""
        register = self.bot.persona.vi_register
        contacts = official_contacts(self.bot.persona)
        return notice.format(
            bot=register.bot_pronoun,
            user=register.user_pronoun,
            User=register.user_pronoun[:1].upper() + register.user_pronoun[1:],
            contact=contacts.label(contacts.first(self.message.lang)),
            **values,
        )


@dataclass(frozen=True, slots=True)
class _SendOutcome:
    # False only when the channel said it did not send any of it.
    may_have_arrived: bool
    error: str | None = None


def _logged_text(text: str | None, note: str = "") -> str:
    return "\n".join(part for part in (text or "", note) if part)


def _message_text(message: InboundMessage) -> str:
    """For messages the agent did not get to read."""
    note = PHOTO_NOTE if message.images else "" if message.text else UNREADABLE_NOTE
    return _logged_text(message.text, note)


def _parse_iso(value: str | None) -> datetime:
    return datetime.fromisoformat(value) if value else datetime.min.replace(tzinfo=UTC)


class ChannelWorker:
    def __init__(
        self,
        rt: AppRuntime,
        registry: ChannelRegistry,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.rt = rt
        self.registry = registry
        self._sleep = sleep
        self._own_http: httpx.AsyncClient | None = None
        self._wake = asyncio.Event()
        self._stopping = False
        self._loop_task: asyncio.Task[None] | None = None
        self._active: set[asyncio.Task[None]] = set()
        # Inbox rows whose reply is going out: not to be cut short.
        self._sending: set[int] = set()
        self._next_prune = datetime.min.replace(tzinfo=UTC)

    # -- Used by the routes ----------------------------------------------------------------

    def context_for(self, connection: Connection) -> ChannelContext:
        """Raises when the stored credentials cannot be decrypted."""
        credentials, webhook_secret = decrypt_credentials(self.rt.config, connection)
        http = self.rt.http_client
        if http is None:
            if self._own_http is None:
                self._own_http = httpx.AsyncClient(timeout=15.0)
            http = self._own_http
        return ChannelContext(
            connection_id=connection.id,
            credentials=credentials,
            webhook_secret=webhook_secret,
            http=http,
        )

    async def receive(
        self, connection: Connection, messages: Sequence[InboundMessage], *, public_url: str
    ) -> None:
        """Store messages to be answered. Secrets are masked before anything is written."""
        for message in messages:
            clean = dataclasses.replace(
                message, text=redact_secrets(message.text) if message.text else None
            )
            await enqueue_message(
                self.rt.db, connection.id, clean, self.rt.now_dt(), public_url=public_url
            )
        self._wake.set()

    # -- Running ---------------------------------------------------------------------------

    def start(self) -> None:
        self._stopping = False
        self._loop_task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        """Let replies that are going out finish; everything else is answered after the restart."""
        self._stopping = True
        self._wake.set()
        if self._loop_task is not None:
            await self._loop_task
        for task in self._active:
            if task.get_name() not in {str(item_id) for item_id in self._sending}:
                task.cancel()
        if self._active:
            await asyncio.wait(set(self._active), timeout=STOP_SECONDS)
        for task in self._active:
            task.cancel()
        await asyncio.gather(*self._active, return_exceptions=True)
        if self._own_http is not None:
            await self._own_http.aclose()
            self._own_http = None

    async def drain(self) -> None:
        """Answer everything that is due now."""
        while await self._start_due() or self._active:
            await asyncio.wait(set(self._active), return_when=asyncio.FIRST_COMPLETED)

    async def _run(self) -> None:
        while not self._stopping:
            self._wake.clear()
            try:
                await self._start_due()
                await self._clean_up()
            except Exception:  # noqa: BLE001
                logger.exception("channels: reading the inbox failed")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), POLL_SECONDS)

    async def _start_due(self) -> bool:
        started = False
        while not self._stopping and len(self._active) < MAX_CONCURRENT_CHATS:
            item = await claim_next(self.rt.db, now_ms=self.rt.now_ms(), lease_ms=LEASE_MS)
            if item is None:
                break
            task = asyncio.create_task(self._process(item), name=str(item.id))
            self._active.add(task)
            task.add_done_callback(self._on_done)
            started = True
        return started

    def _on_done(self, task: asyncio.Task[None]) -> None:
        self._active.discard(task)
        self._wake.set()
        if not task.cancelled() and (error := task.exception()) is not None:
            # The lease runs out and the message is tried again.
            logger.error("channels: message %s failed", task.get_name(), exc_info=error)

    async def _clean_up(self) -> None:
        for item in await take_interrupted_sends(self.rt.db, now_ms=self.rt.now_ms()):
            await self._keep_interrupted(item)
        now = self.rt.now_dt()
        if now >= self._next_prune:
            self._next_prune = now + PRUNE_INTERVAL
            await prune_inbox(self.rt.db, now_ms=self.rt.now_ms())

    async def _process(self, item: InboxItem) -> None:
        lease = asyncio.create_task(self._keep_lease(item.id))
        try:
            if await self._handle(item):
                await finish_message(self.rt.db, item.id)
            else:
                await release_message(
                    self.rt.db, item.id, run_after=self.rt.now_ms() + RETRY_DELAY_MS
                )
        except asyncio.CancelledError:
            if item.id not in self._sending:
                await release_message(self.rt.db, item.id, run_after=0, count_run=False)
            raise
        finally:
            self._sending.discard(item.id)
            lease.cancel()

    async def _keep_lease(self, item_id: int) -> None:
        while True:
            await asyncio.sleep(LEASE_RENEWAL_SECONDS)
            try:
                await renew_lease(self.rt.db, item_id, self.rt.now_ms() + LEASE_MS)
            except Exception as exc:  # noqa: BLE001
                logger.warning("channels: renewing message %s failed: %s", item_id, exc)

    async def _handle(self, item: InboxItem) -> bool:
        """False: nothing was sent, try the message again."""
        connection = await get_connection(self.rt.db, item.connection_id)
        if connection is None:
            return True
        adapter = self.registry.get(connection.adapter)
        try:
            if not connection.enabled:
                raise RuntimeError("Kênh đang tắt")
            if adapter is None:
                raise RuntimeError(f'Không có adapter "{connection.adapter}"')
            ctx = self.context_for(connection)
        except Exception as exc:  # noqa: BLE001
            # Trying again would not help, only the owner can.
            logger.warning("channels: %s cannot answer: %s", connection.id, exc)
            reason = str(exc) if isinstance(exc, RuntimeError) else "Không giải mã được token"
            await self._keep_unanswered(item, connection, f"Bot chưa trả lời: {reason}.")
            return True

        session_id = session_id_for(connection.id, item.message.chat_id)
        contact = await get_contact(self.rt.db, connection.id, item.message.chat_id)
        # Read once, so one reply never mixes the settings from before and after a change.
        try:
            bot = await resolve_bot(
                self.rt.db,
                connection,
                session_id=session_id,
                external_user_id=item.message.user_id,
                reply_notes=adapter.reply_notes,
            )
        except Exception:  # noqa: BLE001
            logger.exception("channels: the bot of %s cannot be loaded", connection.id)
            if item.runs < MAX_RUNS:
                return False
            await self._keep_unanswered(
                item, connection, "Bot chưa trả lời: không đọc được cấu hình bot của kênh."
            )
            return True
        turn = _Turn(
            item=item,
            connection=connection,
            adapter=adapter,
            ctx=ctx,
            session_id=session_id,
            disclosed=contact.disclosed_at is not None,
            origin=self._origin(item, connection, role_id=bot.role.id),
            bot=bot,
        )
        # More runs than allowed: the process stopped during the last one.
        if item.runs > MAX_RUNS:
            await self._give_up(turn)
            return True
        try:
            await self._answer(turn, contact.limit_notice_at, contact.bot_paused_until)
        except Exception:  # noqa: BLE001
            logger.exception("channels: %s failed (try %d)", turn.session_id, item.runs)
            if item.id not in self._sending:
                if item.runs < MAX_RUNS:
                    return False
                await self._give_up(turn)
        return True

    @staticmethod
    def _origin(
        item: InboxItem, connection: Connection, *, role_id: str | None = None
    ) -> ConversationOrigin:
        return ConversationOrigin(
            channel=connection.adapter,
            connection_id=connection.id,
            customer_name=item.message.display_name,
            agent_id=connection.agent_id,
            external_user_id=item.message.user_id,
            role_id=role_id,
        )

    # -- Answering -------------------------------------------------------------------------

    async def _answer(
        self,
        turn: _Turn,
        limit_notice_at: str | None,
        bot_paused_until: str | None = None,
    ) -> None:
        rt, message, connection = self.rt, turn.message, turn.connection
        if bot_paused_until and rt.now_dt() < _parse_iso(bot_paused_until):
            words = (message.text or "")[:MAX_QUERY_CHARS]
            note = PHOTO_NOTE if message.images else (UNREADABLE_NOTE if not words else "")
            logged = _logged_text(words, note)
            if logged:
                await self._record_unanswered(
                    turn.item,
                    connection,
                    logged,
                    role_id=turn.bot.role.id,
                    policy_scope=turn.bot.principal.cache_scope,
                )
            return

        if rt.now_dt() < _parse_iso(connection.paused_until):
            await self._keep_unanswered(
                turn.item,
                connection,
                "Kênh hết hạn mức tin nhắn, bot chưa trả lời khách.",
                own_contacts=turn.own_contacts,
                role_id=turn.bot.role.id,
                policy_scope=turn.bot.principal.cache_scope,
            )
            return

        window = await self._exceeded_limit(turn)
        if window is not None:
            await self._handle_over_limit(turn, window, limit_notice_at)
            return
        if not message.text and not message.images:
            await self._send_notice(turn, turn.write(turn.notices.unreadable), UNREADABLE_NOTE)
            return

        try:
            async with asyncio.timeout(TYPING_TIMEOUT_SECONDS):
                await turn.adapter.send_typing(turn.ctx, message.chat_id)
        except Exception as exc:  # noqa: BLE001
            logger.info("channels: %s typing indicator failed: %r", connection.id, exc)

        images = await self._load_images(turn)
        if not message.text and not images:
            await self._send_notice(turn, turn.write(turn.notices.photo_failed), UNSEEN_PHOTO_NOTE)
            return

        words = (message.text or "")[:MAX_QUERY_CHARS]
        all_seen = len(images) == len(message.images)
        note = (PHOTO_NOTE if all_seen else UNSEEN_PHOTO_NOTE) if message.images else ""
        logged = _logged_text(words, note)
        bot = turn.bot
        budget = await check_daily_token_budget(
            db=rt.db, daily_token_budget=rt.config.daily_token_budget, now=rt.now_dt()
        )
        async with asyncio.timeout(AGENT_TIMEOUT_SECONDS):
            result = await run_support_agent(
                SupportAgentInput(
                    query=words if all_seen else logged,
                    lang=message.lang,
                    session_id=turn.session_id,
                    history=await self._history(
                        turn, PROFILE_HISTORY_MESSAGES if bot.profile else MAX_HISTORY_MESSAGES
                    ),
                    images=images or None,
                    budget_exceeded=budget.exceeded,
                    admin_base_url=connection.public_url or "",
                    defer_post_turn=True,
                    principal=bot.principal,
                    profile=bot.profile,
                    persona=bot.persona,
                    channel_notes=bot.channel_notes,
                    execution_policy=bot.execution_policy,
                ),
                rt.build_agent_deps(),
            )

        reply = [turn.adapter.format_reply(result.answer)]
        if result.handoff_card is not None:
            reply.append(render_handoff(result.handoff_card))
        if len(words) < len(message.text or ""):
            reply.append(turn.write(turn.notices.shortened))
        outcome = await self._send(turn, "\n\n".join(part for part in reply if part))

        if outcome.may_have_arrived:
            user_msg_id = self._user_message_id(turn.item)
            assistant_msg_id = str(uuid.uuid4())
            await record_agent_turn(
                rt,
                result,
                session_id=turn.session_id,
                origin=turn.origin,
                user_message_id=user_msg_id,
                assistant_message_id=assistant_msg_id,
                user_text=logged,
                image_count=len(images),
                own_contacts=turn.own_contacts,
            )
            await self._tag_message_policy_scope(
                (user_msg_id, assistant_msg_id),
                bot.principal.cache_scope,
            )
            await capture_implicit_turn_signal(
                rt.db,
                session_id=turn.session_id,
                user_text=logged,
                trigger_message_id=user_msg_id,
                current_assistant_message_id=assistant_msg_id,
                lang=result.lang,
                channel=turn.origin.channel,
                decision=result.decision,
                understanding=result.turn_plan.understanding if result.turn_plan else None,
                now=rt.now_dt(),
            )
        else:
            # An answer the customer never saw must not show up in the log or in later context.
            await self._record_unanswered(
                turn.item,
                connection,
                logged,
                role_id=bot.role.id,
                policy_scope=bot.principal.cache_scope,
            )
        if outcome.error is not None:
            what = (
                "Câu trả lời có thể chưa tới khách đầy đủ"
                if outcome.may_have_arrived
                else "Khách chưa nhận được câu trả lời"
            )
            await flag_conversation(
                rt.db,
                session_id=turn.session_id,
                reason=f"{what} ({outcome.error})",
                now=rt.now_dt(),
            )
        await notify_lead_for_turn(
            rt,
            result,
            session_id=turn.session_id,
            origin=turn.origin,
            user_text=logged,
            base_url=connection.public_url or "",
            own_contacts=turn.own_contacts,
        )

    async def _exceeded_limit(self, turn: _Turn) -> str | None:
        """The limit the customer is over. Losing the counter must not cost them an answer; the
        daily token budget still applies."""
        policy = turn.bot.execution_policy
        limit_10m = (
            policy.rate_limit_per_10_min
            if policy.rate_limit_per_10_min is not None
            else self.rt.config.rate_limit_per_10_min
        )
        limit_day = (
            policy.rate_limit_per_day
            if policy.rate_limit_per_day is not None
            else self.rt.config.rate_limit_per_day
        )
        try:
            rate = await check_rate_limit(
                kv=self.rt.kv,
                ip=f"{turn.connection.id}:{turn.message.user_id}",
                limit_per_10_min=limit_10m,
                limit_per_day=limit_day,
                now_ms=self.rt.now_ms(),
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("channels: rate limit check failed: %s", exc)
            return None
        return None if rate.allowed else rate.window

    async def _handle_over_limit(
        self, turn: _Turn, window: str, limit_notice_at: str | None
    ) -> None:
        now, notices = self.rt.now_dt(), turn.notices
        if now - _parse_iso(limit_notice_at) >= LIMIT_NOTICE_INTERVAL:
            when = notices.after_day if window == "day" else notices.after_minutes
            outcome = await self._send(turn, turn.write(notices.over_limit, when=when))
            if outcome.error is None:
                await mark_contact(
                    self.rt.db, turn.connection.id, turn.message.chat_id, "limit_notice_at", now
                )
        await self._keep_unanswered(
            turn.item,
            turn.connection,
            "Khách nhắn quá giới hạn, bot không trả lời tin này.",
            flag=False,
            own_contacts=turn.own_contacts,
            role_id=turn.bot.role.id,
            policy_scope=turn.bot.principal.cache_scope,
        )

    async def _load_images(self, turn: _Turn) -> list[ImageAttachment]:
        images: list[ImageAttachment] = []
        for ref in turn.message.images[:MAX_IMAGES]:
            try:
                async with asyncio.timeout(SEND_TIMEOUT_SECONDS):
                    images.append(await turn.adapter.fetch_image(turn.ctx, ref))
            except Exception as exc:  # noqa: BLE001
                logger.warning("channels: %s picture not loaded: %r", turn.connection.id, exc)
        return images

    async def _history(self, turn: _Turn, limit: int) -> list[ChatHistoryMessage]:
        rows = await get_recent_history(
            self.rt.db,
            turn.session_id,
            limit,
            since=self.rt.now_dt() - HISTORY_WINDOW,
            agent_id=turn.connection.agent_id,
            policy_scope=turn.bot.principal.cache_scope,
        )
        return to_chat_history(rows)

    async def _send_notice(self, turn: _Turn, text: str, logged: str) -> None:
        """A fixed reply to something the agent cannot read."""
        outcome = await self._send(turn, text)
        if not outcome.may_have_arrived:
            await self._record_unanswered(
                turn.item,
                turn.connection,
                logged,
                role_id=turn.bot.role.id,
                policy_scope=turn.bot.principal.cache_scope,
            )
            return
        await record_conversation_turn(
            self.rt.db,
            session_id=turn.session_id,
            lang=turn.message.lang,
            user_message_id=self._user_message_id(turn.item),
            assistant_message_id=str(uuid.uuid4()),
            user_content=logged,
            image_count=0,
            assistant_content=text,
            layer="notice",
            origin=turn.origin,
            role_id=turn.bot.role.id,
            policy_scope=turn.bot.principal.cache_scope,
            now=self.rt.now_dt(),
        )

    async def _give_up(self, turn: _Turn) -> None:
        """The agent failed too often: a short reply is better than silence."""
        await self._send(turn, build_fallback_answer(turn.message.lang, turn.bot.persona))
        await self._keep_unanswered(
            turn.item,
            turn.connection,
            "Bot gặp lỗi, chưa trả lời được tin này.",
            own_contacts=turn.own_contacts,
            role_id=turn.bot.role.id,
            policy_scope=turn.bot.principal.cache_scope,
        )

    # -- Sending ---------------------------------------------------------------------------

    async def _send(self, turn: _Turn, text: str) -> _SendOutcome:
        """Raises only before the message is marked as sending, when it may still run again."""
        await mark_sending(self.rt.db, turn.item.id)
        self._sending.add(turn.item.id)
        connection = turn.connection
        if not turn.disclosed:
            text = f"{connection.disclosure or turn.write(turn.notices.disclosure)}\n\n{text}"
        sent = 0
        error: str | None = None
        refused = False
        for chunk in split_message(text, turn.adapter.max_text_chars):
            try:
                await self._send_chunk(turn, chunk)
            except Exception as exc:  # noqa: BLE001
                logger.error("channels: sending to %s failed: %r", turn.session_id, exc)
                if isinstance(exc, ChannelSendError):
                    error, refused = str(exc), exc.refused
                    if exc.quota_exceeded:
                        await self._pause_for_quota(connection)
                else:
                    # Other errors may hold a URL with the token, so only their kind is shown.
                    error = type(exc).__name__
                break
            sent += 1
            if not turn.disclosed:
                turn.disclosed = True
                await self._ignore_errors(
                    mark_contact(
                        self.rt.db,
                        connection.id,
                        turn.message.chat_id,
                        "disclosed_at",
                        self.rt.now_dt(),
                    )
                )
        await self._ignore_errors(
            record_send_result(self.rt.db, connection.id, error, self.rt.now_dt())
        )
        return _SendOutcome(may_have_arrived=sent > 0 or not refused, error=error)

    async def _send_chunk(self, turn: _Turn, chunk: str) -> None:
        for delay in (*RESEND_DELAYS, None):
            try:
                async with asyncio.timeout(SEND_TIMEOUT_SECONDS):
                    await turn.adapter.send_text(turn.ctx, turn.message.chat_id, chunk)
                return
            except ChannelSendError as exc:
                if delay is None or not exc.temporary:
                    raise
                await self._sleep(delay)

    async def _pause_for_quota(self, connection: Connection) -> None:
        now = self.rt.now_dt()
        month = now.astimezone(UTC).strftime("%Y-%m")
        try:
            await pause_connection(self.rt.db, connection.id, now + QUOTA_PAUSE)
            if connection.quota_alerted_month == month:
                return
            delivery = await send_channel_quota_alert(
                self.rt.config,
                connection_name=connection.name,
                admin_url=f"{connection.public_url or ''}/admin",
                timestamp=iso_utc(now),
                http_client=self.rt.http_client,
            )
            if delivery.sent:
                await mark_quota_alerted(self.rt.db, connection.id, month)
        except Exception as exc:  # noqa: BLE001
            logger.warning("channels: quota pause of %s failed: %s", connection.id, exc)

    # -- Messages without an answer --------------------------------------------------------

    @staticmethod
    def _user_message_id(item: InboxItem) -> str:
        # The same on every try, so a message is logged once.
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"{item.connection_id}:{item.id}"))

    async def _tag_message_policy_scope(
        self, message_ids: Sequence[str], policy_scope: str
    ) -> None:
        if not message_ids:
            return
        placeholders = ",".join("?" for _ in message_ids)
        with contextlib.suppress(Exception):
            await self.rt.db.execute(
                f"UPDATE conversation_messages SET policy_scope = ? "
                f"WHERE id IN ({placeholders}) AND policy_scope IS NULL",
                (policy_scope, *message_ids),
                commit=True,
            )

    async def _record_unanswered(
        self,
        item: InboxItem,
        connection: Connection,
        logged: str,
        *,
        role_id: str | None = None,
        policy_scope: str | None = None,
    ) -> None:
        await record_unanswered_message(
            self.rt.db,
            session_id=session_id_for(connection.id, item.message.chat_id),
            message_id=self._user_message_id(item),
            lang=item.message.lang,
            content=logged,
            origin=self._origin(item, connection, role_id=role_id),
            role_id=role_id,
            policy_scope=policy_scope,
            now=self.rt.now_dt(),
        )

    async def _keep_unanswered(
        self,
        item: InboxItem,
        connection: Connection,
        reason: str,
        *,
        flag: bool = True,
        own_contacts: Sequence[str] = (),
        role_id: str | None = None,
        policy_scope: str | None = None,
    ) -> None:
        user_msg_id = self._user_message_id(item)
        await keep_unanswered(
            self.rt,
            session_id=session_id_for(connection.id, item.message.chat_id),
            origin=self._origin(item, connection, role_id=role_id),
            lang=item.message.lang,
            user_message_id=user_msg_id,
            user_text=_message_text(item.message),
            reason=reason,
            base_url=connection.public_url or "",
            flag=flag,
            own_contacts=own_contacts,
        )
        if policy_scope is not None:
            await self._tag_message_policy_scope((user_msg_id,), policy_scope)

    async def _keep_interrupted(self, item: InboxItem) -> None:
        connection = await get_connection(self.rt.db, item.connection_id)
        if connection is not None:
            await self._keep_unanswered(
                item,
                connection,
                "Hệ thống dừng khi đang gửi trả lời, có thể khách chưa nhận được.",
            )

    @staticmethod
    async def _ignore_errors(work: Awaitable[None]) -> None:
        try:
            await work
        except Exception as exc:  # noqa: BLE001
            logger.warning("channels: %s", exc)
