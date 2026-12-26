# Multi-Channel Live Admin Reply, Human Takeover & Rich Text — Plan

- **Design Doc:** `docs/MULTI-CHANNEL-REPLY-DESIGN.md`
- **Track:** Track 2 (Architect + Direct — 3 Phases)
- **Status:** COMPLETED & VERIFIED LOCALLY (2026-12-26)
- **Git State at Planning:** Clean working tree on `main` (`bf59ddd`).

---

## Rule Checklist (Distilled)
1. **`D-06` Strict Channel-Agnostic Core:** Never hardcode `"zalo"` in `worker.py`, `conversations/store.py`, `routes/admin_conversations.py`, or `admin/ui.py`; all channel behavior flows through `ChannelAdapter` properties (`format_reply`, `send_text`, `max_text_chars`, `rich_format`) and `connectionName`.
2. **`D-01` & `D-02`:** Never modify `/home/khangnt/project/support-agent`; zero Cloudflare dependencies.
3. **RBAC:** Enforce `authorize_admin(request, "conversations:write")` on both `/reply` and `/bot-pause`.
4. **Backward Compatibility:** Keep existing `GET/PATCH /api/admin/conversations` fields intact; additive fields only.
5. **No `git commit` or live Docker restart** unless explicitly requested.

---

## Phase 1 — Schema, Adapter Rich Text & Core Backend

### 1A — Migration & Channel Layer
**Files:** `migrations/0009_channel_human_takeover.sql` (new), `app/channels/base.py`, `app/channels/text.py`, `app/channels/adapters/zalo_bot.py`, `app/channels/store.py`, `app/channels/worker.py`
1. Create `migrations/0009_channel_human_takeover.sql` adding `bot_paused_until TEXT` to `channel_contacts`.
2. Add `rich_format: ClassVar[Literal["plain", "markdown", "zalo-markdown"]] = "plain"` to `ChannelAdapter` (`app/channels/base.py`).
3. Add `to_zalo_markdown()` to `app/channels/text.py`.
4. Update `ZaloBotAdapter` (`app/channels/adapters/zalo_bot.py`): `rich_format = "zalo-markdown"`, `format_reply` → `to_zalo_markdown`, `send_text` includes `"parse_mode": "markdown"`, updated `reply_notes`.
5. Update `app/channels/store.py`:
   - Add `bot_paused_until: str | None = None` to `Contact` and `get_contact()`.
   - Add `set_contact_bot_pause(db, connection_id, chat_id, paused_until)`.
   - Add `chat_id_from_session_id(connection_id, session_id)` (exact inverse of `session_id_for`).
6. Update `app/channels/worker.py`:
   - In `_answer()`, if `contact.bot_paused_until` is in the future, record the customer message via `record_unanswered_message(...)` and return without typing/LLM/reply.

### 1B — Conversations Store & Admin API Routes
**Files:** `app/conversations/store.py`, `app/routes/admin_conversations.py`
1. In `app/conversations/store.py`:
   - Enrich `_CONVERSATION_SELECT` / `_map_conversation_row` with `connectionName` (from `channel_connections`) and `botPausedUntil` (from `channel_contacts` lookup).
   - Add `record_admin_reply(db, *, session_id, message_id, content, now)`.
2. In `app/routes/admin_conversations.py`:
   - Enrich conversation payloads with `canReply`, `maxReplyChars`, `richFormat` from `rt.channels`.
   - Add `POST /api/admin/conversations/{session_id}/reply` (Pydantic validation, adapter lookup, credential decryption, formatting, chunk splitting, `send_text`, `record_admin_reply`, optional `bot_paused_until` update).
   - Add `POST /api/admin/conversations/{session_id}/bot-pause` (pause/indefinite/resume).

**Verify Gate 1:**
- `.venv/bin/ruff check app tests && .venv/bin/ruff format --check app tests` exits `0`.
- Existing `.venv/bin/pytest tests/test_channels.py tests/test_admin_roles.py -q` exits `0`.

---

## Phase 2 — Admin Console Multi-Channel Rich Text UI & Comprehensive Tests

### 2A — Admin UI (`app/admin/ui.py`)
1. Add RTE CSS styles (`.rte-box`, `.rte-toolbar`, `.rte-btn`, `.rte-editor`, `.rte-footer`, `.rte-preview`, `.takeover-bar`, `.msg-box.human-admin`).
2. Add client-side helpers: `renderRichMarkdown(md)`, `htmlToMarkdown(root)`, `formatForChannelPreview(md, richFormat)`.
3. Update `loadConversations()` to show `Tạm dừng AI` badge when `botPausedUntil` is active.
4. Update `loadConversationDetail()` to:
   - Render `human_admin` messages with `NHÂN VIÊN` badge and safe rich text HTML.
   - Render Takeover Bar + RTE composer whenever `c.canReply && can("conversations:write")` (dynamically showing connection label, `maxReplyChars`, and Zalo color/big controls only when `richFormat === "zalo-markdown"`).
   - Add non-destructive transcript auto-refresh (`8s` interval) while viewing a replyable channel conversation (auto-cleared when switching tabs/conversations).

### 2B — Test Suite (`tests/test_channel_admin_reply.py` new)
1. Unit tests for `chat_id_from_session_id` round-trip and `to_zalo_markdown` + `ZaloBotAdapter` `parse_mode: "markdown"`.
2. Integration tests for `POST /reply` and `POST /bot-pause` across BOTH `ZaloBotAdapter` AND a generic `FakeAdapter`:
   - Rich text formatting, chunk splitting, `record_admin_reply` (`layer="human_admin"`), `pauseMinutes` (`60`, `0`, `null`), `bot-pause` pause/resume.
   - Error handling: website conversation (`400`), missing conversation (`404`), quota exceeded (`429`), send failure (`502`), RBAC (`auditor` `403`, `agent`/`owner` `200`).
3. End-to-end `ChannelWorker` human takeover test: paused chat records incoming customer message with zero LLM calls and zero outbound sends; resumed chat replies normally.

**Verify Gate 2:**
- `.venv/bin/ruff check app scripts tests && .venv/bin/ruff format --check app scripts tests` exits `0`.
- Full `.venv/bin/pytest -q --tb=short` exits `0` (`0` failures).

---

## Phase 3 — Memory Write-Back & Handoff
1. Update `docs/MULTI-CHANNEL-REPLY-DESIGN.md`, `docs/MULTI-CHANNEL-REPLY-PLAN.md`, `.agent/STATE.md`, and `.agent/BOOKMARKS.md`.
2. Report verified summary and migration/rebuild instructions.

---

## Checkpoint Log
- `2026-12-26`: Audited `support-agent` (`e46b501`, `634b1fd`) and `support-agent-docker` (`bf59ddd`). Created `docs/MULTI-CHANNEL-REPLY-DESIGN.md` and `docs/MULTI-CHANNEL-REPLY-PLAN.md`.
- `2026-12-26`: Implemented Phases 1–2 (`migrations/0009_channel_human_takeover.sql`, `ChannelAdapter.rich_format`, `to_zalo_markdown`, `ZaloBotAdapter` `parse_mode: "markdown"`, `channel_contacts.bot_paused_until`, `ChannelWorker` pause gate, `record_admin_reply`, `POST /api/admin/conversations/{session_id}/reply` & `/bot-pause`, Admin UI Takeover Bar + Rich Text Editor + 8s polling, `tests/test_channel_admin_reply.py`). Verify Gate 2 passed: `ruff check`/`format` clean + `1047/1047` pytest passing.
