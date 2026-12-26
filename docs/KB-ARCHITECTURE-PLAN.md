# Knowledge Base 3-Tier Volatility Architecture (Docker / Python) — Plan

- **Design Doc:** `docs/KB-ARCHITECTURE-DESIGN.md`
- **Track:** Track 2 (Architect + Direct/Delegate — 3 Phases; Tracks 1A & 1B have disjoint file ownership)
- **Status:** COMPLETED LOCALLY — Ready for optional commit / Docker rebuild & live DB sync on request
- **Git State at Planning:** Clean working tree on `main` (`56d76f6`).

---

## Rule Checklist (Distilled)
1. Never modify `/home/khangnt/project/support-agent` (read-only reference only, `D-01`).
2. Zero Cloudflare dependencies (`D-02`); pure Python 3.12 + SQLite + `httpx` + existing `app/` modules.
3. Preserve byte-for-byte static system prefix stability (`tests/test_prompt_cache_stability.py`), `FILE_APPROVAL_RULE_VI/EN`, and `COMMERCIAL_TERMS_VI/EN` (VAT/contract/SLA stay "unconfirmed — owner must confirm").
4. Preserve multi-base KB separation: public docs in `kb/`, support-only docs (`10`–`13`) in `kb/support/`.
5. Do not `git commit` or restart live Docker containers unless explicitly requested.

---

## Phase 1 — Core Tooling & Content Sync (Disjoint Parallelizable Tracks)

### Track 1A — Ingestion, Hot-Data Push & Sync Scripts
**Owned Files:** `scripts/ingest_kb.py`, `scripts/push_hot_data.py` (new), `scripts/sync_assets_from_cf.py`, `Dockerfile`, `tests/test_kb_scripts.py` (new)
1. Upgrade `scripts/ingest_kb.py`:
   - Add `--file` (repeatable / comma-separated), `--delta` (hash diff against `kb_sources.content_hash`, skip unchanged), `--prune` (with `--delta` and no `--file`, remove deleted `seed:*` docs), `--dry-run`, and `--db` (optional DB path override for testing/ops).
   - Keep `ingest_directory(kb_dir, *, skip_embed=False, ...)` backward-compatible for `tests/test_access_control.py`.
2. Create `scripts/push_hot_data.py`:
   - Parse YAML frontmatter & body from `kb-hot/*.md` (ignoring unsupported keys like `audience` cleanly).
   - Enforce per-file (`<= min(maxChars, 4000)`) and total (`<= 8000`) char budgets.
   - Support `--dry-run`, `--file`, `--hot-dir`, `--local` (+ optional `--db`), and `--url` (+ `--token` / `ADMIN_API_TOKEN`).
3. Update `scripts/sync_assets_from_cf.py` to sync `kb-hot/*.md` alongside `kb/` + `kb/support/`.
4. Update `Dockerfile` to `COPY --chown=appuser:appuser kb-hot ./kb-hot`.
5. Add `tests/test_kb_scripts.py` covering:
   - `ingest_kb.py`: `--dry-run`, `--file` (public & `support/`), `--delta` skipping unchanged files, `--delta --prune` removing deleted `seed:*` without touching `admin` docs.
   - `push_hot_data.py`: frontmatter parsing, budget validation, `--dry-run`, `--local` SQLite upsert bumping `hot_version`, `--url` mocked HTTP `PUT`, and end-to-end `resolve_hot_data_for_turn` resolving `{{hot:changelog}}`, `{{hot:features}}`, `{{hot:known-issues}}`.

### Track 1B — Tier 3 Slimming (`product_facts.py`) & Tier 1/2 Content (`kb/`, `kb-hot/`)
**Owned Files:** `app/agent/product_facts.py`, `kb/*.md`, `kb/support/*.md`, `kb-hot/*.md` (new), `tests/test_product_facts.py`
1. Sync `kb/` (6 public files), `kb/support/` (4 support files including new `13-support-dung-hieu-qua.md`), and `kb-hot/` (3 live files: `changelog.md`, `features.md`, `known-issues.md`) from `/home/khangnt/project/support-agent` (read-only).
2. Slim `app/agent/product_facts.py` (Tier 3):
   - Bump `LAST_KNOWN_RELEASE` to `version="1.2.7"`, `published_at="2026-12-25"`.
   - Replace verbose v1.2.5 feature wall with concise Pro summary + pointer to `<hot_data_context>` / `get_hot_data` for latest features, agents/profiles, and changelog.
   - Update baseline facts to v1.2.7: `18 tool MCP cốt lõi (19 khi bật delegate ở bản Pro; hỗ trợ thêm profile lite 7 tool và readonly)`, Linux `glibc >= 2.28` (Ubuntu 20.04+), Windows no VC++ Redistributable, Delegate safety warning.
   - Keep `COMMERCIAL_TERMS_VI`, `COMMERCIAL_TERMS_EN`, and `FILE_APPROVAL_RULE_VI/EN` 100% intact.
3. Update `tests/test_product_facts.py`:
   - Match slimmed v1.2.7 Tier 3 facts (`18 tool`, `glibc >= 2.28`, `<hot_data_context>` pointer).
   - Verify `{{hot:changelog}}`, `{{hot:features}}`, `{{hot:known-issues}}` bridges exist in `kb/` & `kb/support/` and `kb-hot/*.md` stay within char budgets.

**Verify Gate 1:**
- `uv run ruff check . && uv run ruff format --check .` exits `0`.
- `uv run pytest tests/test_product_facts.py tests/test_prompt_cache_stability.py tests/test_hot_data.py tests/test_kb_scripts.py tests/test_access_control.py tests/test_verifier.py -q` exits `0`.

---

## Phase 2 — Full Test Suite & CLI Smoke Verification
**Owned Files:** Verification only (fixes if regressions appear)
1. Run full pytest suite: `uv run pytest -q`.
2. Run isolated CLI smoke checks against a temp SQLite DB (`/tmp/test_kb_3tier.db`, cleaned up afterward):
   - `uv run python scripts/ingest_kb.py --dry-run`
   - `uv run python scripts/ingest_kb.py --delta --skip-embed --db /tmp/test_kb_3tier.db` (run twice to verify 0 changes on 2nd run)
   - `uv run python scripts/ingest_kb.py --file 00-product-truth.md --dry-run`
   - `uv run python scripts/push_hot_data.py --dry-run`
   - `uv run python scripts/push_hot_data.py --local --db /tmp/test_kb_3tier.db`
3. Audit `git diff --stat` against the distilled rule checklist.

**Verify Gate 2:**
- `uv run ruff check . && uv run ruff format --check .` exits `0`.
- `uv run pytest -q` exits `0` (0 failures).
- All CLI smoke checks exit `0`.

---

## Phase 3 — Memory Write-Back & Handoff
1. Update `.agent/STATE.md` and `.agent/BOOKMARKS.md` with completion status and verified outputs.
2. Provide exact commands for rebuilding Docker / running delta KB ingest & hot-data push on the user's live instance.

---

## Checkpoint Log
- `2026-12-26`: Created `docs/KB-ARCHITECTURE-DESIGN.md` and `docs/KB-ARCHITECTURE-PLAN.md` after auditing `support-agent` (`af68eb1`) and `support-agent-docker` (`56d76f6`).
- `2026-12-26`: Executed Phases 1–2 directly after user approval. Synced 10 `kb/` + `kb/support/` docs and 3 `kb-hot/` docs, slimmed `app/agent/product_facts.py` to v1.2.7 (preserving `COMMERCIAL_TERMS_VI/EN`), upgraded `scripts/ingest_kb.py` (`--delta`, `--prune`, `--file`, `--dry-run`, `--db`) & `scripts/sync_assets_from_cf.py`, added `scripts/push_hot_data.py` & `Dockerfile` `kb-hot` copy, and added `tests/test_kb_scripts.py`.
- `2026-12-26`: Verify Gates 1 & 2 PASSED — `ruff check` + `ruff format --check` clean on `app scripts tests`, `pytest -q` `1043 passed` (`0 failed`), CLI smoke checks verified `ingest_kb.py --delta` (`add=10` -> `skip=10` on 2nd run, 52 chunks) and `push_hot_data.py --local` (3 sources, `5632/8000` chars, `hotVersion=h27372a6d56a`).
