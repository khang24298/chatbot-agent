# Multi-Channel Live Admin Reply, Human Takeover & Rich Text — Design

- **Status:** IMPLEMENTED & VERIFIED LOCALLY (2026-12-26)
- **Date:** 2026-12-26
- **Reference:** Ported from `/home/khangnt/project/support-agent` (`e46b501` & `634b1fd`), generalized to `support-agent-docker`'s channel-agnostic `ChannelAdapter` architecture (`D-06`).
- **Scope:** `migrations/0009_channel_human_takeover.sql` (new), `app/channels/base.py`, `app/channels/text.py`, `app/channels/adapters/zalo_bot.py`, `app/channels/store.py`, `app/channels/worker.py`, `app/conversations/store.py`, `app/routes/admin_conversations.py`, `app/admin/ui.py`, `tests/test_channel_admin_reply.py` (new)

---

## 1. Goals & Architectural Invariants

Bring full parity with `support-agent`'s live admin reply, human takeover pause, and rich text editing — while upholding `support-agent-docker`'s core multi-channel invariant:

- **`D-06` Channel-Agnostic Core:** The worker, conversation store, admin API routes, and Admin UI **never** hardcode `"zalo"` or any specific channel name. Every channel adapter registered in `ChannelRegistry` automatically gets live admin push reply, human takeover pause/resume, character/chunk counting, and formatted preview.
- **Role-Based Access Control:** All reply/pause endpoints enforce `authorize_admin(request, "conversations:write")` (preserving `owner`/`editor`/`agent` write permissions and blocking `auditor`).
- **Zero Cloudflare Dependencies (`D-02`):** Pure SQLite (`channel_contacts` + `conversations` + `conversation_messages`) + `httpx` via `ChannelContext`.

---

## 2. Data Model (`migrations/0009_channel_human_takeover.sql`)

Extend `channel_contacts` (already keyed by `(connection_id, chat_id)` for all channel adapters):

```sql
ALTER TABLE channel_contacts ADD COLUMN bot_paused_until TEXT;
```

- When `bot_paused_until` is an ISO-8601 UTC timestamp in the future (`now < bot_paused_until`), `ChannelWorker` records incoming customer messages into `conversation_messages` without running the LLM or sending an automated reply.
- Indefinite pause uses `"9999-12-31T23:59:59.000Z"`.
- Resuming sets `bot_paused_until = NULL`.

### Bijective Session-to-Chat Mapping (`app/channels/store.py`)
`session_id_for(connection_id, chat_id)` already encodes non-URL-safe characters as `~<hex>~`. Add its exact inverse:
- `chat_id_from_session_id(connection_id: str, session_id: str) -> str | None`
  - Returns `None` if `connection_id == "website"` or `session_id` does not start with `f"{connection_id}:"`.
  - Decodes `~([0-9a-fA-F]+)~` back to the exact original `chat_id` for any adapter.

---

## 3. Channel Adapter Rich-Text Contract

### `app/channels/base.py`
Add one optional class attribute on `ChannelAdapter`:
- `rich_format: ClassVar[Literal["plain", "markdown", "zalo-markdown"]] = "plain"`
- Keep `max_text_chars: ClassVar[int] = 2000` and `format_reply(self, markdown: str) -> str` (defaults to `to_plain_text(markdown)`).

### `app/channels/text.py`
Add `to_zalo_markdown(markdown: str) -> str` (matching CF `634b1fd`):
- Strips fenced code block delimiters (` ``` `), converts `[label](url)` to `label: url`, clamps `#####`/`######` to `####`, normalizes `*`/`+` list bullets to `- `, and preserves `**bold**`, `*italic*`, `~~strike~~`, `` `code` ``, `> quote`, `{big}`, `{underline}`, and `{red|orange|yellow|green}`.

### `app/channels/adapters/zalo_bot.py`
- Set `rich_format = "zalo-markdown"`.
- Override `format_reply(self, markdown: str) -> str` → `to_zalo_markdown(markdown)`.
- Update `send_text` to send `{"chat_id": chat_id, "text": text, "parse_mode": "markdown"}`.
- Update `reply_notes` to reflect Markdown support (keep concise, `< 900` chars, avoid tables).

---

## 4. Worker Human Takeover (`app/channels/worker.py`)

In `ChannelWorker._answer()` (before quota, rate-limit, typing, or LLM):
1. Check `contact.bot_paused_until`: if `rt.now_dt() < _parse_iso(contact.bot_paused_until)`:
   - Extract logged text (text + photo/unreadable note if present).
   - Call `record_unanswered_message(...)` so the customer's message appears immediately in the Admin Console transcript (without flagging the conversation as an error).
   - Return immediately without sending typing indicator or calling the LLM.

---

## 5. Admin API Endpoints (`app/routes/admin_conversations.py`)

### Enriched Conversation Metadata (`GET /api/admin/conversations` & `GET /api/admin/conversations/{session_id}`)
Add channel-agnostic fields to each conversation payload:
- `botPausedUntil: str | None` (from `channel_contacts`)
- `canReply: bool` (`True` when `connection_id != "website"` and adapter exists)
- `connectionName: str | None` (human-readable connection label from `channel_connections`, e.g., `"Zalo CSKH"`, `"Telegram Shop"`)
- `maxReplyChars: int` (from `adapter.max_text_chars`, default `2000`)
- `richFormat: "plain" | "markdown" | "zalo-markdown"` (from `adapter.rich_format`)

### `POST /api/admin/conversations/{session_id}/reply`
- Auth: `conversations:write`.
- Body: `{ "markdown": "<1..8000 chars>", "pauseMinutes": 60 | 0 | null }` (omitted defaults to `60`; `null` = indefinite; `0` = leave pause unchanged).
- Flow:
  1. Verify conversation exists (`404`) and `connection_id != "website"` (`400`).
  2. Load `Connection` (`get_connection`), verify enabled & adapter registered, decrypt credentials (`503` if unavailable).
  3. Recover `chat_id = chat_id_from_session_id(connection.id, session_id)`.
  4. Format via `adapter.format_reply(markdown)` (`400` if empty), split via `split_message(formatted, adapter.max_text_chars)`.
  5. Push chunks via `adapter.send_text(ctx, chat_id, chunk)` (map `ChannelSendError`: `429` if `quota_exceeded`, else `502`, returning `chunksSent`).
  6. Save message via `record_admin_reply(...)` (`role="assistant"`, `layer="human_admin"`, `provider="human"`, `model="admin"`).
  7. Update `bot_paused_until` if `pauseMinutes != 0`.
  8. Return `{ ok: True, message, chunksSent, formattedText, plainText, botPausedUntil }`.

### `POST /api/admin/conversations/{session_id}/bot-pause`
- Auth: `conversations:write`.
- Body: `{ "paused": true | false, "minutes": 60 | null }` (when `paused=true`: `null` = indefinite, omitted = `60`).
- Updates `channel_contacts.bot_paused_until` and returns `{ ok: True, botPausedUntil }`.

---

## 6. Admin Console UI (`app/admin/ui.py`)

Channel-agnostic Inbox Reply & Takeover UI (never hardcodes channel names):
1. **Conversation list:** Display `Đang tạm dừng AI` badge when `botPausedUntil` is active.
2. **Transcript:** Render `human_admin` messages with distinct `NHÂN VIÊN` badge and safe Markdown HTML rendering (bold, italic, strike, code, blockquote, links, plus `{big}`/`{underline}`/color spans).
3. **Takeover Control Bar (when `c.canReply && can("conversations:write")`):**
   - Shows live AI status (`AI đang tự động trả lời` / `AI đang tạm dừng đến ...` / `vô thời hạn`).
   - Quick buttons: `Tạm dừng AI 1h`, `Tạm dừng vô thời hạn`, `Bật lại AI`.
4. **Rich Text Editor (RTE):**
   - Contenteditable composer with toolbar: Bold, Italic, Strike, Inline Code, Quote, Bullet list, Numbered list, Link; conditionally renders `{big}`, `{underline}`, and 4 color buttons (`red`, `orange`, `yellow`, `green`) only when `c.richFormat === "zalo-markdown"`.
   - Live char & chunk counter against `c.maxReplyChars`.
   - Toggleable preview showing the exact formatted output that will be sent.
   - Pause duration selector (`60 phút`, `30 phút`, `24 giờ`, `Vô thời hạn`, `Không tạm dừng`).
   - Send button labeled dynamically with connection name (`Gửi qua <connectionName>`) + `Ctrl/Cmd + Enter` shortcut.
   - Non-destructive transcript polling (`8s`) while viewing a replyable conversation so incoming customer messages appear live without clearing the editor.
