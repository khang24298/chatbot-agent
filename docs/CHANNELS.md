# Channels, custom agents and knowledge bases

How to go live on Zalo is in [SELF-HOST-GUIDE-VI.md](SELF-HOST-GUIDE-VI.md), section 2.8. This page is for developers.

```
POST /api/channels/{connection}/webhook
  adapter.receive()        the only channel-specific part, with send_text() below
  channel_inbox            SQLite queue; survives a restart
  ChannelWorker            claim -> agent -> send -> record, the same for every channel
  adapter.send_text()
```

- A **connection** is one bot account on a channel, made in `/admin` -> **Bots & Channels**. One channel type can have several.
- An **agent** has its own instructions, tools, hand-off rule and knowledge bases. A connection without an agent uses the default bot (**Persona & Sales**). The website is a built-in connection.
- A **persona override** is what one connection changes in the voice and contacts of its agent (`app/persona/channel_override.py`). Only the fields that differ are stored, and fields that belong to the agent (documents, tools, prices, guardrails) are refused. `resolve_bot` in `app/channels/bot.py` is the one place that combines them, for the website too. Its `persona` and `channel_notes` are part of the answer cache key: pass both wherever that key is made.
- A **knowledge base** is the document policy that retrieval already enforces in SQL and in vector search, so an agent cannot read another base through any path.

## Adding a channel

Add one file to `app/channels/adapters/`. Nothing else changes: the module is found at start-up, `/admin` builds its form from `credential_fields`, and conversations get the channel filter. A module that does not load is logged and skipped; the other channels keep working.

```python
class TelegramAdapter(ChannelAdapter):
    type = "telegram"            # stored with conversations, never change it
    label = "Telegram"
    credential_fields = (CredentialField("bot_token", "Bot Token"),)
    max_text_chars = 4096
    reply_notes = "- Keep it short."   # added to the prompt
    can_connect = True                 # shows the "Kết nối webhook" button

    def receive(self, ctx, request):
        if not constant_time_equal(
            request.headers.get("x-telegram-bot-api-secret-token", ""), ctx.webhook_secret
        ):
            raise WebhookRejected(403, "Invalid secret token")
        ...
        return WebhookResult(messages=[InboundMessage(...)])

    async def send_text(self, ctx, chat_id, text): ...
    async def connect(self, ctx, webhook_url): ...
```

Optional: `send_typing`, `fetch_image`, `format_reply` (default: Markdown to plain text). `app/channels/adapters/zalo_bot.py` is a complete example and `tests/channel_harness.py` a minimal one.

What the worker relies on:

- `receive` checks that the request is genuine, and leaves out group chats, other bots and the bot's own messages. It is not async: read the event, do not call the channel.
- `message_id` is the same when the channel delivers an event twice. This is what prevents double answers.
- `display_name` is the customer name shown in Conversations.
- `send_text` raises `ChannelSendError`. Set `refused` only when the channel said it did not send, `temporary` when it is safe to send again, and `quota_exceeded` when the message quota is used up. When it is unclear, set nothing: the message is not repeated.
- Never put a token in an error text: `/admin` shows it.

## What the worker does for every channel

- Masks keys (`?key=`, `MCP_*_KEY`, Bearer tokens) before anything is stored.
- Answers 5 chats at a time, and the messages of one chat in order.
- Tries 3 times while nothing was sent, then sends the fallback reply and flags the conversation (only the flag when the channel's bot cannot be loaded). A reply that may have arrived is never sent again.
- Tells the customer once that this is an AI and that messages are stored. This and its other notices use the pronouns and contact of the channel.
- Gives the agent only its own part of the chat: after a switch, the new agent does not see the answers of the one before.
- Applies the website's rate limits per customer and the daily token budget.
- Pauses for 6 hours when the quota is used up, and emails the owner once a month. Messages are kept and flagged.

Two limits: staff cannot reply from `/admin`, and conversations are not deleted automatically.

## Not on `main` yet

- **One real account in two connections** is not refused yet (`identify` in [CHANNEL-PERSONA-PLAN.md](CHANNEL-PERSONA-PLAN.md)).
- **Telegram, Messenger, Zalo OA, and staff taking over a chat:** see [RELEASE-PLAN-SMB.md](RELEASE-PLAN-SMB.md).
