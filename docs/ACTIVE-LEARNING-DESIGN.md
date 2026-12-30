# Active Learning, Continuous Improvement & Proactive Follow-Up — Design Document

> **Applies to:** `support-agent-docker` (Python/FastAPI/SQLite/APScheduler) and `support-agent` (Cloudflare Workers/TypeScript/D1/Cron)
> **Status:** DRAFT (Pending User Approval)
> **Created:** 2026-12-29

---

## 1. Goals & Closed-Loop Architecture

Build a human-in-the-loop **Active Learning & Improvement** flywheel paired with **Proactive User Check-ins** so the chatbot continuously improves its Knowledge Base (`kb`), Hot-Data (`kb-hot`), Persona, and Golden Q&A without ever self-modifying production data unsupervised.

```
Customer Chat ──► AI Advisory / Support Reply
                       │
      ┌────────────────┼────────────────┐
      ▼                ▼                ▼
Explicit React   Silence / Idle    Next User Turn
(👍 / 👎 / Flag) (Proactive Nudge) (Decision + LLM)
      │          Check-in / Rating       │
      └────────────────┴────────────────┘
                       ▼
              `learning_signals`
                       │
        Daily Cron (LLM Judge + Cluster + Draft)
                       ▼
             `learning_proposals`
   ┌───────────────────┴───────────────────┐
   ▼                                       ▼
Fixes (dissatisfied / flagged)      Wins (liked / helpful)
-> kb / hot_data / persona /        -> golden_qa / persona /
   golden_qa                           kb
   └───────────────────┬───────────────────┘
                       ▼
      Admin Console Review / Edit / Approve
                       │
                       ▼
   Atomic Apply + Cache Invalidation + Rollback Snapshot
```

### Core Design Invariants
1. **Human-in-the-Loop Mandatory:** No proposal is ever auto-applied to `kb`, `hot_data`, `persona`, or `golden_qa`. Admin must explicitly review (optionally edit) and click **Approve & Apply**.
2. **Zero Chat-Path Latency Tax:** Signal detection reuses existing Decision Router / Turn Understanding / Customer Signal outputs on the live turn; heavy LLM judging and proposal drafting run offline in the daily batch job.
3. **Channel-Agnostic (`D-06` in Docker):** Proactive channel check-ins operate purely through `ChannelAdapter` (`send_reply`) in Docker and through the Zalo adapter in CF — no channel-specific logic in the learning core.
4. **Prompt-Injection Safe:** User chat transcripts passed into the daily LLM Synthesizer are wrapped as untrusted quoted data; proposals cannot overwrite system guardrails or secret config and always store a `rollback_snapshot`.
5. **Budget-Bounded:** Daily synthesis caps candidate conversations per run (`maxConversationsPerRun`, default `40`) and checks `DAILY_TOKEN_BUDGET`.

---

## 2. Part A — Signal Capture (`learning_signals`)

Every qualifying event creates a row in `learning_signals` (deduplicated per `(session_id, message_id, signal_type)`):

### 2.1 Trigger Matrix

| Signal Type | Polarity | Source | Must Enter Daily Pipeline? |
|---|---|---|---|
| `flagged` | `negative` | Conversation flagged (`conversations.flagged = 1`, error flag, red flag, manual flag) | **Always** (high priority, never dropped by LLM judge) |
| `rating_down` | `negative` | User clicked 👎 on `/api/chat/feedback` (or proactive quick-action) | **Always** (high priority, never dropped by LLM judge) |
| `implicit_dissatisfied` | `negative` | **Decision + Heuristic/Understanding** detects dissatisfaction on turn `N` referring to assistant reply `N-1` (before user ever flags!) | Candidate -> **LLM Judge confirms** in daily batch |
| `rating_up` | `positive` | User clicked 👍 on `/api/chat/feedback` (or proactive quick-action) | **Always** (drafts praise/win proposals) |
| `implicit_positive` | `positive` | Optional: Decision/Rule detects strong explicit praise/resolution ("chuẩn quá", "chạy được rồi cảm ơn", "worked!") after a support/advisory reply | Candidate -> **LLM Judge confirms** in daily batch |

### 2.2 Implicit Dissatisfaction Detection ("Decision + LLM quyết")

Two-stage hybrid detection so live chat stays fast while accuracy stays high:

- **Stage 1 — Real-Time Capture (on every turn, zero extra LLM call):**
  - Inspect the current turn's `DecisionOutcome` + `TurnUnderstanding` (Docker) / `detectCustomerSignal` (CF) + lightweight dissatisfaction lexicon (accent-folded VI/EN):
    - **Decision signals:** `sales_stage == "support_escalation"`, `needs_human == True` (`needs_human_prob >= 0.65`), `tone == "empathetic"`, or `turn_intent == "complaint"`.
    - **Rule signals (targeting the bot's prior reply):** phrases indicating wrong/vague/unhelpful answer (`"trả lời sai"`, `"không đúng ý"`, `"nói chung chung"`, `"trả lời vòng vo"`, `"bot ngu"`, `"không giúp được"`, `"vẫn lỗi hoài"`, `"vẫn không được"`, `"still not working"`, `"wrong answer"`, `"you didn't answer"`, `"useless"`), or repeated same-error follow-up (`stuck` / `leaving`).
  - When Stage 1 fires and there is a preceding assistant message (`target_message_id`), record a `learning_signals` row with `signal_type = 'implicit_dissatisfied'`, `decision_confidence`, and `status = 'new'`.
- **Stage 2 — LLM Confirmation Judge (in Daily Synthesis Batch):**
  - For `implicit_dissatisfied` and `implicit_positive` signals, the daily LLM synthesizer reads the surrounding 4-6 turn window and decides:
    - Is the dissatisfaction actually caused by a **bot knowledge gap, stale info, bad tone, or missed step**? (vs. user complaining about their own internet/OS while the bot answered accurately).
    - If `confirmed = false`, mark signal `status = 'dismissed'` with `judge_reason` (still auditable, zero noise in Admin queue).
    - If `confirmed = true`, cluster it with related signals and generate an actionable improvement proposal.
  - For `flagged`, `rating_down`, and `rating_up`: **skip dismissal** — always surface a draft proposal (or attach to an existing cluster proposal) so Admin never misses explicit user feedback.

---

## 3. Part B — Daily Synthesis Cronjob & Proposal Drafter

### 3.1 Scheduling & Execution
- **Docker (`support-agent-docker`):**
  - Register a dedicated APScheduler job (`active_learning_daily`) checking hourly (or `cron` trigger at configured `dailyRunHourLocal`, default `02:00` Asia/Ho_Chi_Minh), guarded by `kb_meta['learning_last_run_date']` so restarts don't double-run.
- **Cloudflare Workers (`support-agent`):**
  - Inside existing `scheduled()` (`*/15 * * * *`), check if `learning_config.enabled` is true, current hour matches `dailyRunHourUtc` (default `19` UTC = `02:00` GMT+7), and `kb_meta['learning_last_run_date'] != today`. Uses a D1/KV lease key to prevent duplicate execution.
- **Manual Trigger:** `POST /api/admin/learning/run` allows Admin to trigger a synthesis run immediately (with optional `sinceHours` / `dryRun`).

### 3.2 Synthesis Pipeline (4 Steps)
1. **Collect:** Fetch unprocessed `learning_signals` (`status = 'new'`, capped at `maxSignalsPerRun = 60`, prioritizing `flagged` and `rating_down` first, then `implicit_dissatisfied`, then `rating_up` / `implicit_positive`).
2. **Load Context Snapshots:**
   - List of existing KB doc titles & `source_id`s (+ relevant doc excerpts retrieved via `hybrid_search` for each signal's question).
   - List of existing Hot-Data source IDs, tags, and summaries.
   - Current `AgentPersona` (`customInstructions`, `salesPlaybook`, `objectionPlaybook`, `productFactsVi/En`).
3. **LLM Judge, Cluster & Draft:**
   - Call the configured LLM router (preferring `standard_consult` / `high_stakes_closer` tier with JSON structured output) in bounded batches (e.g., 8–10 signals per LLM call to keep prompts concise and reliable):
     - **Negative signals -> `kind = 'fix'`:**
       - Diagnose root cause: `missing_kb_fact` | `outdated_hot_data` | `unclear_steps` | `wrong_tone_or_rule` | `hallucination` | `handoff_missing`.
       - Select best target:
         - `kb` — propose appending/updating a specific section of an existing `source_id` (or creating a new KB doc if none matches).
         - `hot_data` — propose updating a volatile fact (pricing, changelog, known issues, promo) in an existing `hot_data_sources.id`.
         - `persona` — propose adding/editing a rule in `customInstructions`, `objectionPlaybook`, `salesPlaybook`, or `productFactsVi`/`productFactsEn`.
         - `golden_qa` — propose an exact ideal Q&A pair when the issue is a recurring phrasing/objection pattern.
     - **Positive signals (`rating_up`, confirmed `implicit_positive`) -> `kind = 'reinforce'`:**
       - Extract *why* the reply worked well (clear structure, exact command, empathetic phrasing, good comparison).
       - Draft either:
         - `golden_qa` (primary: capture the praised Q&A pair cleaned of PII/session details so future RAG retrieves it as a few-shot exemplar), OR
         - `persona` (distill a reusable response guideline into `customInstructions` / `objectionPlaybook`), OR
         - `kb` (if the bot gave a great troubleshooting explanation not yet written down in `kb/`).
4. **Deduplicate & Persist:**
   - Check open (`pending`) proposals with matching `(target_type, target_id, topic_key)`: merge new evidence references into the existing pending proposal instead of creating duplicates.
   - Insert into `learning_proposals` and mark processed signals as `processed` (or `dismissed`) with `proposal_id`.
   - Record run summary in `learning_runs`.
   - Optionally send 1 daily Admin Digest Email via existing email notifier (`notify/email`) when `pending_created > 0`.

---

## 4. Part C — Admin Review, Edit, Apply & Rollback

### 4.1 Proposal Payload Structure
Each `learning_proposals` record stores a typed `payload_json` so the Admin UI renders a clean editor and the Apply engine executes deterministically:

- **`target_type = 'kb'`:**
  ```json
  {
    "mode": "append_section | replace_section | create_doc",
    "sourceId": "03-install-and-troubleshooting.md",
    "docName": "03-install-and-troubleshooting.md",
    "lang": "vi",
    "category": "troubleshooting",
    "accessPolicy": "public",
    "sectionHeading": "## Lỗi kết nối Tunnel",
    "originalSnippet": "...",
    "proposedMarkdown": "..."
  }
  ```
- **`target_type = 'hot_data'`:**
  ```json
  {
    "hotSourceId": "known-issues",
    "mode": "append | replace_full",
    "originalContent": "...",
    "proposedContent": "..."
  }
  ```
- **`target_type = 'persona'`:**
  ```json
  {
    "field": "customInstructions | objectionPlaybook | salesPlaybook | productFactsVi | productFactsEn",
    "mode": "append | replace",
    "originalValue": "...",
    "proposedValue": "..."
  }
  ```
- **`target_type = 'golden_qa'`:**
  ```json
  {
    "lang": "vi",
    "tag": "general | pricing | objection | product | greeting",
    "questionText": "...",
    "answerText": "...",
    "sourceMessageId": "msg_..."
  }
  ```

### 4.2 Atomic Apply & Rollback Engine
When Admin clicks **Approve & Apply** (`POST /api/admin/learning/proposals/{id}/approve`):
1. Optional edited payload in request body overrides `proposed_payload_json` (saved to `admin_edited_payload_json`).
2. Capture `rollback_snapshot_json` of the exact current state before mutating.
3. Dispatch to existing domain stores (reusing ALL existing validation, FTS5/vector re-indexing, and cache invalidation!):
   - `kb`: fetch current doc via `get_kb_doc`, apply section replace/append (or create), call `upsert_kb_doc(...)` -> re-chunks, re-embeds, bumps `kb_version`.
   - `hot_data`: fetch current source via `get_hot_data_source`, merge content, call `upsert_hot_data_source(...)` (or `apply_uploaded_hot_data`) -> bumps `hot_version`.
   - `persona`: fetch via `get_agent_persona`, update target field, call `save_agent_persona(...)` -> bumps persona version & invalidates prompt cache.
   - `golden_qa`: call `create_golden_qa(...)` -> embeds into `golden_qa` vector namespace and stores `createdGoldenQaId` in `applied_result_json`.
4. Update proposal `status = 'applied'`, `reviewed_by`, `reviewed_at`, `applied_result_json`.
5. **Rollback (`POST /api/admin/learning/proposals/{id}/rollback`):** Restores `rollback_snapshot_json` (or deletes the created `golden_qa` record) and marks `status = 'rolled_back'`.

### 4.3 Admin RBAC (Docker)
- Add permissions `learning:read` and `learning:write` to `app/identity/admin.py`:
  - `owner`: `learning:read`, `learning:write`
  - `editor`: `learning:read`, `learning:write`
  - `agent`: `learning:read`
  - `auditor`: `learning:read`
- Additionally, `approve` & `rollback` check the target resource's write permission (`kb:write`, `hot:write`, `persona:write`, `golden:write`) so an actor can never escalate privileges through Learning Apply.

### 4.4 Admin UI (`Active Learning` Tab)
- Added under **Vận hành** in left sidebar (`shell.html` / `shell.ts`) with a pending-count badge (`learningBadge`).
- Views inside the tab:
  1. **KPI Strip & Actions:** Pending Fixes, Pending Wins (Likes), Applied (7d), Last Cron Run status + **"Chạy tổng hợp ngay" (Run Now)** button.
  2. **Filter Bar:** `Cần sửa (Fixes)` | `Đáng khen (Wins)` | `Đã áp dụng` | `Đã từ chối` + filter by target (`kb` / `hot_data` / `persona` / `golden_qa`).
  3. **Proposal Queue + Detail Editor (Master-Detail):**
     - Diagnosis summary, signal badges (`🚩 Flagged`, `👎 Dislike`, `🧠 Decision+LLM`, `👍 Helpful`), confidence score, clickable evidence links jumping straight to the conversation transcript.
     - Editable target selector + Before/After diff preview + live Markdown/text editor.
     - Buttons: **Duyệt & Áp dụng (Approve & Apply)**, **Từ chối (Reject)**, **Hoàn tác (Rollback)** (for applied items).
  4. **Settings Drawer/Panel:**
     - Toggle Active Learning daily cron, run hour, max signals/run, daily email digest toggle.
     - Toggle Proactive Asking (Widget + Channels), idle timeout (seconds for Widget, minutes for Channels), max nudges/session, quiet hours, mode (`template` vs `llm`), custom prompt/templates.

---

## 5. Part D — Proactive Asking User (Follow-Up on Silence)

### 5.1 Eligibility & Anti-Spam Rules (Shared across Widget & Channels)
A conversation is eligible for a proactive check-in **only if ALL hold**:
1. Feature is enabled for that surface (`proactive.widgetEnabled` or `proactive.channelsEnabled`).
2. Bot is NOT paused (`bot_paused_until` is null or in the past — never interrupt human takeover).
3. Last message in the conversation has `role = 'assistant'` and `layer` is NOT `proactive_followup`, `error`, or `human_admin`.
4. Last assistant message was **substantive** (length >= `minAssistantChars`, default `80` chars, and `turn_action` not in `("stop", "handoff")`, not a pure greeting/ack).
5. User has NOT already rated (`rating IS NULL`) that assistant message.
6. No proactive follow-up has been sent for that `last_message_id` yet, and `conversations.proactive_count < maxPerSession` (default `1` for Channels, `2` for Widget).
7. Idle duration elapsed since `last_message.created_at`:
   - **Web Widget:** `widgetIdleSeconds` (default `90s`, min `30s`, max `600s`).
   - **Channels (Zalo, etc.):** `channelIdleMinutes` (default `20 min`, min `5 min`, max `180 min`) AND within `channelMaxWindowHours` (default `12h`) AND within local active hours (default `08:00–21:30` Asia/Ho_Chi_Minh).

### 5.2 Contextual Message Strategy (Template-First + Optional LLM)
Select intent based on the last turn's `sales_stage` / `turn_intent` / `tools_used`:
- **`support_check` (troubleshooting / setup / technical advice):**
  - VI: *"Anh/chị thử bước trên có gặp vướng mắc ở chỗ nào không ạ? Nếu vẫn còn lỗi cứ nhắn lại (hoặc gửi ảnh) để em chỉnh lại cách xử lý ngay nhé."*
  - EN: *"Did those steps work for you, or did you run into any snag? Let me know where it got stuck and I'll adjust right away."*
- **`consult_feedback` (pricing / comparison / general consultation):**
  - VI: *"Thông tin trên đã đúng ý anh/chị chưa ạ? Nếu cần làm rõ thêm điểm nào hoặc thấy câu trả lời chưa đủ chi tiết, anh/chị cứ góp ý giúp em nhé."*
  - EN: *"Was that explanation clear and helpful? If anything is missing or didn't quite answer your question, feel free to let me know."*
- **Optional LLM mode (`proactive.generationMode = "llm"`):** Calls a fast/cheap tier model with the last Q&A pair to write 1 concise, natural follow-up sentence in the conversation's language (falls back to template on timeout/error).

### 5.3 Delivery Mechanics
- **Web Widget (`widget/widget.ts`):**
  - Tracks inactivity timer after any qualifying assistant reply; resets timer on user keypress/focus/send; cancels if user rates the message.
  - Fires `POST /api/chat/proactive` with `{ lastMessageId }` (Bearer session token).
  - Server re-verifies all eligibility rules, records the proactive assistant message in `conversation_messages` (`layer = 'proactive_followup'`), increments `conversations.proactive_count`, and returns `{ sent: true, messageId, content, quickActions }`.
  - Widget renders the follow-up bubble with 3 optional **Quick-Action Chips**:
    - `👍 Rõ ràng, hữu ích` -> calls `/api/chat/feedback` (`rating: 'up'`) on `lastMessageId` -> feeds **Active Learning Wins**!
    - `🔧 Vẫn đang vướng` -> prefills/sends follow-up prompt so bot immediately helps + logs signal!
    - `👎 Chưa đúng ý` -> calls `/api/chat/feedback` (`rating: 'down'`) on `lastMessageId` + opens quick feedback note -> feeds **Active Learning Fixes**!
  - *(Note for Docker: also add `GET /api/chat/messages` parity if needed so widget polling matches CF cleanly.)*
- **External Channels (Zalo Bot & future adapters):**
  - **Docker:** Periodic APScheduler job (every 5 minutes) scans eligible non-website conversations, sends via `ChannelAdapter.send_reply` (`D-06`), persists message (`layer = 'proactive_followup'`), updates `conversations.proactive_count` and `last_proactive_message_id`.
  - **Cloudflare Workers:** Runs inside existing `scheduled()` (`*/15 * * * *`), scans eligible `zalo:*` conversations, pushes via `sendZaloMessage`, persists message & tracking columns.

---

## 6. Database Schema Additions

Migration `0011_active_learning.sql` (Docker) & `0009_active_learning.sql` (CF):

```sql
-- 1. Proactive tracking columns on conversations
ALTER TABLE conversations ADD COLUMN proactive_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE conversations ADD COLUMN last_proactive_at TEXT;
ALTER TABLE conversations ADD COLUMN last_proactive_for_msg_id TEXT;

-- 2. Learning signals captured from live turns, flags, and user reactions
CREATE TABLE IF NOT EXISTS learning_signals (
  id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL,
  message_id TEXT,
  trigger_message_id TEXT,
  lang TEXT NOT NULL DEFAULT 'vi',
  channel TEXT NOT NULL DEFAULT 'website',
  signal_type TEXT NOT NULL, -- 'flagged' | 'rating_down' | 'implicit_dissatisfied' | 'rating_up' | 'implicit_positive'
  polarity TEXT NOT NULL,    -- 'negative' | 'positive'
  priority INTEGER NOT NULL DEFAULT 1, -- 3=flagged/down, 2=implicit_dissatisfied/up, 1=implicit_positive
  confidence REAL NOT NULL DEFAULT 1.0,
  reason TEXT,
  user_question TEXT,
  assistant_answer TEXT,
  followup_text TEXT,
  decision_json TEXT,
  status TEXT NOT NULL DEFAULT 'new', -- 'new' | 'processed' | 'dismissed'
  judge_reason TEXT,
  proposal_id TEXT,
  created_at TEXT NOT NULL,
  processed_at TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_learning_signals_dedup
  ON learning_signals(session_id, COALESCE(message_id, ''), signal_type);
CREATE INDEX IF NOT EXISTS idx_learning_signals_status_created
  ON learning_signals(status, priority DESC, created_at ASC);

-- 3. Admin-reviewable improvement & reinforcement proposals
CREATE TABLE IF NOT EXISTS learning_proposals (
  id TEXT PRIMARY KEY,
  run_id TEXT,
  kind TEXT NOT NULL,          -- 'fix' | 'reinforce'
  target_type TEXT NOT NULL,   -- 'kb' | 'hot_data' | 'persona' | 'golden_qa'
  target_id TEXT NOT NULL DEFAULT '',
  topic_key TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL,
  diagnosis TEXT NOT NULL,
  root_cause TEXT,
  confidence REAL NOT NULL DEFAULT 0.7,
  priority TEXT NOT NULL DEFAULT 'medium', -- 'high' | 'medium' | 'low'
  signal_count INTEGER NOT NULL DEFAULT 1,
  evidence_json TEXT NOT NULL DEFAULT '[]',
  proposed_payload_json TEXT NOT NULL,
  admin_edited_payload_json TEXT,
  rollback_snapshot_json TEXT,
  applied_result_json TEXT,
  status TEXT NOT NULL DEFAULT 'pending', -- 'pending' | 'approved' | 'applied' | 'rejected' | 'rolled_back' | 'failed'
  reviewed_by TEXT,
  review_note TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  reviewed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_learning_proposals_status_kind
  ON learning_proposals(status, kind, created_at DESC);

-- 4. Synthesis cron run audit log
CREATE TABLE IF NOT EXISTS learning_runs (
  id TEXT PRIMARY KEY,
  trigger_source TEXT NOT NULL, -- 'cron' | 'manual'
  status TEXT NOT NULL,         -- 'running' | 'completed' | 'failed'
  signals_scanned INTEGER NOT NULL DEFAULT 0,
  signals_confirmed INTEGER NOT NULL DEFAULT 0,
  signals_dismissed INTEGER NOT NULL DEFAULT 0,
  proposals_created INTEGER NOT NULL DEFAULT 0,
  proposals_merged INTEGER NOT NULL DEFAULT 0,
  error_message TEXT,
  started_at TEXT NOT NULL,
  finished_at TEXT
);
```

Configuration (`learning_config` & `proactive_config`) is stored as JSON in `kb_meta` (`key = 'active_learning_config'`), editable live from `/admin` with sensible defaults and zero restart required.
