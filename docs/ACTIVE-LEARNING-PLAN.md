# Active Learning & Proactive Follow-Up — Implementation Plan (`support-agent-docker`)

> **Design Doc:** `docs/ACTIVE-LEARNING-DESIGN.md`
> **Target Repo:** `/home/khangnt/project/support-agent-docker` (Python 3.12 + FastAPI + SQLite + APScheduler + TypeScript Widget)
> **Execution Track:** Track 2 — Architect + Delegate Mode (Phased with Verify Gates)

---

## Pre-Flight Notes & Rules Enforced
- **Dirty Tree Check:** `.gitignore` has uncommitted local edits — do NOT touch or revert `.gitignore`.
- **Hard Invariants:**
  - Zero Cloudflare dependencies (`D-02`, `D-03`).
  - Channel-agnostic proactive dispatch via `ChannelAdapter` (`D-06`); never hardcode channel names in `app/learning/`.
  - Widget built from `widget/widget.ts` into committed `static/widget.js` via `npm run build --prefix widget` (`D-05`).
  - Static prompt prefix remains byte-for-byte deterministic; no auto-apply without explicit Admin approval.
  - All new Admin endpoints must enforce `authorize_admin(request, ...)` RBAC + target write permission on apply/rollback.
  - No `git commit` unless requested by the user.

---

## File Ownership Map

| Phase | New Files | Modified Files |
|---|---|---|
| **Phase 1: Schema, Config & Signal Capture** | `migrations/0011_active_learning.sql`, `app/learning/__init__.py`, `app/learning/types.py`, `app/learning/config_store.py`, `app/learning/signals.py`, `tests/test_learning_signals.py` | `app/conversations/store.py`, `app/routes/public.py`, `app/agent/loop.py`, `app/channels/worker.py` |
| **Phase 2: Daily Synthesis Engine & Apply/Rollback** | `app/learning/synthesizer.py`, `app/learning/applier.py`, `tests/test_learning_synthesizer.py`, `tests/test_learning_applier.py` | `app/notify/email.py`, `app/main.py` |
| **Phase 3: Proactive Follow-Up (Widget + Channels)** | `app/learning/proactive.py`, `tests/test_proactive_followup.py` | `app/routes/public.py`, `app/main.py`, `widget/widget.ts`, `static/widget.js` |
| **Phase 4: Admin RBAC, API Routes & Modular UI** | `app/routes/admin_learning.py`, `app/admin/templates/tab_learning.html`, `app/admin/scripts/learning.js`, `tests/test_admin_learning_api.py` | `app/identity/admin.py`, `app/main.py`, `app/admin/ui.py`, `app/admin/templates/shell.html`, `app/admin/scripts/core.js`, `app/admin/styles/admin.css` |
| **Phase 5: Integration, Docs & Full Verification** | — | `.env.example`, `README.md`, `.agent/STATE.md`, `.agent/BOOKMARKS.md` |

*(Phases 2 & 3 have disjoint core files after Phase 1 lands and can run sequentially or in parallel with `app/main.py` merged in Phase 4.)*

---

## Phased Breakdown & Verify Gates

### Phase 1 — Schema, Config Store & Real-Time Signal Capture
1. Create `migrations/0011_active_learning.sql` (`learning_signals`, `learning_proposals`, `learning_runs`, plus proactive columns on `conversations`).
2. Create `app/learning/types.py` (Pydantic models for `ActiveLearningConfig`, `ProactiveConfig`, `LearningSignal`, `LearningProposal`, typed target payloads).
3. Create `app/learning/config_store.py` (load/save `active_learning_config` in `kb_meta` with defaults & validation).
4. Create `app/learning/signals.py`:
   - `detect_implicit_turn_signal(...)`: combines `DecisionOutcome`, `TurnUnderstanding`, and accent-folded VI/EN dissatisfaction/praise patterns to classify `implicit_dissatisfied` / `implicit_positive` targeting the prior assistant reply.
   - `record_learning_signal(...)`: idempotent insert with dedup index.
   - Hook into `record_message_feedback` (`rating='down'` -> `rating_down`, `rating='up'` -> `rating_up`), `flag_conversation` (`flagged`), and post-turn recording in `app/agent/loop.py` / `app/channels/worker.py`.
5. Unit tests in `tests/test_learning_signals.py`.

- **Verify Gate 1:**
  ```bash
  uv run ruff check app/learning app/conversations app/routes/public.py app/agent/loop.py app/channels/worker.py tests/test_learning_signals.py
  uv run pytest tests/test_learning_signals.py tests/test_storage.py tests/test_turn_pipeline.py -q --tb=short
  ```

### Phase 2 — Daily Synthesis Engine, LLM Drafter & Atomic Apply/Rollback
1. Create `app/learning/synthesizer.py`:
   - `run_daily_learning_synthesis(rt, trigger_source="cron", dry_run=False)`:
     - Collects `status='new'` signals (capped, priority-ordered).
     - Loads KB doc catalog + relevant KB chunks + Hot-Data summaries + current Persona.
     - Runs LLM Judge & Proposal Drafter in bounded batches (structured JSON with strict schema validation + prompt-injection framing).
     - Dismisses false-positive implicit signals; NEVER dismisses `flagged`, `rating_down`, or `rating_up`.
     - Deduplicates/merges into existing `pending` proposals by `(target_type, target_id, topic_key)`.
     - Logs `learning_runs` and sends optional daily digest email via `app/notify/email.py`.
2. Create `app/learning/applier.py`:
   - `apply_proposal(rt, proposal_id, actor, edited_payload=None, review_note=None)`:
     - Verifies target write permission, captures `rollback_snapshot_json`, executes atomic write via `upsert_kb_doc` / `upsert_hot_data_source` / `save_agent_persona` / `create_golden_qa` (triggering standard cache invalidation).
   - `rollback_proposal(rt, proposal_id, actor, reason=None)`: restores snapshot cleanly.
3. Wire daily APScheduler job in `app/main.py` (`check_and_run_daily_learning`).
4. Tests with mocked LLM in `tests/test_learning_synthesizer.py` and `tests/test_learning_applier.py` (testing all 4 target types + cache invalidation + rollback!).

- **Verify Gate 2:**
  ```bash
  uv run ruff check app/learning app/notify/email.py app/main.py tests/test_learning_synthesizer.py tests/test_learning_applier.py
  uv run pytest tests/test_learning_synthesizer.py tests/test_learning_applier.py tests/test_golden_qa_and_memory.py tests/test_hot_data.py tests/test_persona.py -q --tb=short
  ```

### Phase 3 — Proactive Asking User (Web Widget + Channel Adapters)
1. Create `app/learning/proactive.py`:
   - Eligibility evaluator (`evaluate_proactive_eligibility`), quiet-hours helper, contextual VI/EN template picker (`support_check` vs `consult_feedback`), optional LLM 1-liner mode with safe fallback.
   - `trigger_widget_proactive_followup(rt, session_id, last_message_id)` -> records `layer='proactive_followup'`, returns message + quick actions.
   - `run_channel_proactive_sweep(rt)` -> channel-agnostic sweep over eligible channel conversations using `ChannelWorker`/`ChannelAdapter.send_reply` (`D-06`), recording message and updating `proactive_count`.
2. Add `POST /api/chat/proactive` (session-authenticated) in `app/routes/public.py` + wire 5-minute APScheduler sweep in `app/main.py`.
3. Update `widget/widget.ts`:
   - Idle timer after qualifying assistant replies (cancelled on input/send/rating), calls `POST /api/chat/proactive`, renders proactive bubble + quick-action chips (`👍 Rõ ràng, hữu ích`, `🔧 Vẫn đang vướng`, `👎 Chưa đúng ý`) wired to feedback/chat.
   - Rebuild `static/widget.js` via `npm run build --prefix widget`.
4. Tests in `tests/test_proactive_followup.py`.

- **Verify Gate 3:**
  ```bash
  npm run build --prefix widget
  uv run ruff check app/learning/proactive.py app/routes/public.py app/main.py tests/test_proactive_followup.py
  uv run pytest tests/test_proactive_followup.py tests/test_channel_admin_reply.py tests/test_security.py -q --tb=short
  ```

### Phase 4 — Admin RBAC, API Routes & Modular Admin UI Tab
1. Update `app/identity/admin.py` to add `learning:read` and `learning:write` to `Permission` & `ROLE_PERMISSIONS`.
2. Create `app/routes/admin_learning.py` (mount in `app/main.py`):
   - `GET /api/admin/learning/overview` (counts, pending badge, last run, config)
   - `GET /api/admin/learning/proposals` (filters: `status`, `kind`, `targetType`)
   - `GET /api/admin/learning/proposals/{id}`
   - `POST /api/admin/learning/proposals/{id}/approve` (accepts optional edited payload + note)
   - `POST /api/admin/learning/proposals/{id}/reject`
   - `POST /api/admin/learning/proposals/{id}/rollback`
   - `GET /api/admin/learning/signals` (audit raw signals + judge decisions)
   - `POST /api/admin/learning/run` (manual synthesis trigger)
   - `GET / PUT /api/admin/learning/config` (Active Learning + Proactive settings)
3. Add modular UI in `app/admin/`:
   - `templates/tab_learning.html`, `scripts/learning.js`, wire into `ui.py`, `templates/shell.html` (`Active Learning` tab + `learningBadge`), `scripts/core.js`, `styles/admin.css`.
4. RBAC & API tests in `tests/test_admin_learning_api.py` (including role-escalation checks).

- **Verify Gate 4:**
  ```bash
  uv run ruff check app/ tests/test_admin_learning_api.py
  uv run pytest tests/test_admin_learning_api.py tests/test_admin_roles_api.py tests/test_role_security_adversarial.py -q --tb=short
  ```

### Phase 5 — Full Regression Suite & Documentation Sync
1. Update `.env.example`, `README.md`, `.agent/STATE.md`, `.agent/BOOKMARKS.md`.
2. Run full verification:
   ```bash
   uv run ruff check .
   uv run ruff format --check .
   uv run pytest -q --tb=short
   git status --short
   git diff --stat
   ```

---

## Checkpoint Log
- [x] **Phase 1:** Schema, Config Store & Signal Capture (`Gate 1` — `dj_31d37462`, `ruff` + `49/49` pytest passed)
- [x] **Phase 2:** Daily Synthesis Engine & Apply/Rollback (`Gate 2` — `dj_1157087c`, `ruff` + `65/65` pytest passed)
- [x] **Phase 3:** Proactive Follow-Up (Widget + Channels) (`Gate 3` — `dj_f180d629`, widget build + `ruff` + `41/41` pytest passed)
- [x] **Phase 4:** Admin RBAC, API Routes & Modular UI (`Gate 4` — `dj_5c021539`, `ruff` + `22/22` pytest passed)
- [x] **Phase 5:** Full Suite, Docs & Pre-Completion Audit (`Gate 5` — `ruff check` + `ruff format --check app tests scripts` + `1142/1142` pytest passed)
