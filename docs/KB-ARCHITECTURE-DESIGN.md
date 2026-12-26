# Knowledge Base 3-Tier Volatility Architecture (Docker / Python) — Design

- **Status:** IMPLEMENTED & VERIFIED LOCALLY
- **Date:** 2026-12-26
- **Reference:** Ported from `/home/khangnt/project/support-agent` (`af68eb1`, `docs/KB-ARCHITECTURE-DESIGN.md`), adapted to `support-agent-docker`'s multi-base KB layout (`kb/` + `kb/support/`), SQLite + NumPy vector store, and SMB safety invariants (`COMMERCIAL_TERMS_VI/EN`).
- **Scope:** `kb/`, `kb/support/`, `kb-hot/` (new), `app/agent/product_facts.py`, `scripts/ingest_kb.py`, `scripts/push_hot_data.py` (new), `scripts/sync_assets_from_cf.py`, `Dockerfile`, `tests/test_product_facts.py`, `tests/test_kb_scripts.py` (new)

---

## 1. Problem Statement

`local-mcp` features, tool schemas, changelogs, and troubleshooting workarounds change weekly or daily. In `support-agent-docker`, three bottlenecks remain:

1. **Volatile facts duplicated across static files & Python code:** Version numbers (`v1.2.5`), tool counts (`20 tool`), and granular feature lists are repeated across `kb/*.md`, `kb/support/*.md`, and `app/agent/product_facts.py`.
2. **Hot-Data v2 underutilized for live product info:** `app/hot_data/resolver.py` already supports `{{hot:<tag-or-id>}}` markers in RAG chunks, `inject_mode` (`always` / `keyword` / `on-demand`), `trigger_keywords`, `lang`, and zero-vector `hot_version` cache invalidation — yet dynamic changelogs, feature matrices, and active known issues are still baked into static vector chunks.
3. **Full re-embedding on every KB ingest:** `scripts/ingest_kb.py` re-chunks and re-embeds every file in `kb/` and `kb/support/` on every run, with no `--delta` hash diffing, `--file` selective ingest, or `--dry-run` preview.

---

## 2. Target Architecture: 3-Tier Volatility Separation

| Tier | Volatility | Storage & Index | Runtime Injection | What Belongs Here |
| :--- | :--- | :--- | :--- | :--- |
| **Tier 1: Static Core (Cold)** | Months | `kb/*.md` (`public` base) & `kb/support/*.md` (`support` base) → SQLite FTS5 + NumPy vectors | Hybrid RAG (`Principal`-scoped). Embeds `{{hot:...}}` bridges to Tier 2. | Evergreen product truth, pricing & billing, benchmarks, install & troubleshooting playbooks, FAQs, support guides. |
| **Tier 2: Live Hot-Data (Hot)** | Daily / Weekly | `kb-hot/*.md` → SQLite `hot_data_sources` (**Zero Vector Re-index**) | Injected in user turn `<hot_data_context>` via `{{hot:tag}}`, keyword triggers, or `get_hot_data` tool. Updated via CLI push, Admin UI, URL Cron, or Webhook. | `local-mcp-changelog`, `local-mcp-features`, `local-mcp-known-issues`. |
| **Tier 3: Minimal Cached Facts (Frozen)** | Rare | `app/agent/product_facts.py` (overridable by `persona.product_facts_vi/en` & `last_known_release`) | Part of static system prefix (`build_static_system_prefix`, byte-stable for Prompt Caching). | Pricing rules, contacts, `FILE_APPROVAL_RULE_VI/EN`, `COMMERCIAL_TERMS_VI/EN` (unconfirmed VAT/contract/SLA rule), fallback `LAST_KNOWN_RELEASE` (`v1.2.7`, `2026-12-25`), and 1 concise pointer to `<hot_data_context>` / `get_hot_data`. |

### Preserved `support-agent-docker` Invariants
- **Multi-base KB folder layout:** Public docs live directly in `kb/` (`00`–`05`); support-only docs (`10`–`13`, including newly synced `13-support-dung-hieu-qua.md`) live in `kb/support/` so website bots never read support-only docs.
- **SMB Commercial Terms preserved (`ad6a813`):** Keep `COMMERCIAL_TERMS_VI` and `COMMERCIAL_TERMS_EN` intact (VAT invoices, contracts/quotes, and SLA remain "unconfirmed — owner must confirm", never overwritten with CF's "chưa có chính sách").
- **Zero Cloudflare dependencies (`D-02`):** Pure Python 3.12 + SQLite + `httpx` + existing `app.hot_data.store` and `app.rag.kb_admin`.
- **Docker parity:** Copy `kb-hot/` into the runtime image in `Dockerfile` so `scripts/push_hot_data.py --local` works directly inside containers.

---

## 3. File Ownership & Seed Layout

### Tier 1 — `kb/` & `kb/support/`
Synced from `/home/khangnt/project/support-agent/kb/` via `scripts/sync_assets_from_cf.py`:
- `kb/`: `00-product-truth.md`, `01-pricing-and-plans.md`, `02-benchmarks.md`, `03-install-and-troubleshooting.md`, `04-faq-vi.md`, `05-faq-en.md`
- `kb/support/`: `10-support-cai-dat-cap-nhat.md`, `11-support-tunnel-ket-noi-ai.md`, `12-support-tra-cuu-loi.md`, `13-support-dung-hieu-qua.md` (new)
- Static docs embed `{{hot:changelog}}`, `{{hot:features}}`, and `{{hot:known-issues}}` bridges instead of duplicating volatile release notes/feature lists.

### Tier 2 — `kb-hot/`
Compact Markdown files (`<= 3,500 chars` each, within `DEFAULT_HOT_DATA_MAX_CHARS = 4000` and `DEFAULT_HOT_DATA_MAX_TOTAL_CHARS = 8000`):
- `kb-hot/changelog.md` (`id: local-mcp-changelog`, tags: `changelog`, `version`, `release`, `injectMode: keyword`)
- `kb-hot/features.md` (`id: local-mcp-features`, tags: `features`, `tools`, `delegate`, `injectMode: keyword`)
- `kb-hot/known-issues.md` (`id: local-mcp-known-issues`, tags: `known-issues`, `hotfix`, `troubleshooting`, `injectMode: keyword`)

*(Note: `support-agent-docker`'s `hot_data_sources` schema does not have an `audience` column; `scripts/push_hot_data.py` gracefully ignores extra frontmatter keys like `audience` so `kb-hot/*.md` stays 1-to-1 compatible with `support-agent`.)*

---

## 4. Tooling Upgrades

### 4.1 Delta & Selective KB Ingestion (`scripts/ingest_kb.py`)
Keep `ingest_directory(kb_dir, *, skip_embed=False, ...)` backward-compatible while adding:
- **`--file <name>` (repeatable or comma-separated):** Ingest only matching files (matches filename like `00-product-truth.md` or relative path like `support/10-support-cai-dat-cap-nhat.md`).
- **`--delta`:** Compare each file's `chunked.doc_hash` against existing `kb_sources.content_hash` in SQLite; skip unchanged files completely (zero unnecessary ONNX embedding calls). When `--delta` runs without `--file` and `--prune` is passed, delete removed `seed:*` sources (never touching `provider != 'seed'` admin/gdrive docs) and clean up orphan vectors.
- **`--dry-run`:** Print exact action plan (`ADD`, `UPDATE`, `SKIP`, `PRUNE`) and chunk counts without mutating SQLite or running embeddings.
- Orphan vector cleanup on modified files is already handled atomically by `upsert_kb_doc` in `app/rag/kb_admin.py` (and mirrored when `skip_embed=True` by deleting stale chunk IDs from `vector_store` if present).

### 4.2 Hot-Data Push Script (`scripts/push_hot_data.py`)
Zero-new-dependency Python CLI reading `kb-hot/*.md` YAML frontmatter + Markdown body:
- **`--dry-run`:** Validate frontmatter schema, per-file char budget (`<= min(maxChars, 4000)`), and total char budget (`<= 8000`), printing a summary table.
- **`--file <name>` (repeatable or comma-separated):** Push only specified file(s).
- **`--local`:** Upsert directly into local SQLite (`DATABASE_PATH` or `--db`) using `app.hot_data.store.upsert_hot_data_source` (`input_mode="file"`, `inline_content=body`), bumping `hot_version` and invalidating KV cache.
- **`--url <base-url>` + `--token` / `ADMIN_API_TOKEN`:** Push to a running Docker instance via `PUT <base-url>/api/admin/hot-data/<id>`.

### 4.3 Asset Sync Script (`scripts/sync_assets_from_cf.py`)
Extend to also copy `kb-hot/*.md` from the CF reference repo into `kb-hot/` (with `--skip-hot` opt-out) alongside `kb/` + `kb/support/`.

---

## 5. Verification Strategy

1. `uv run ruff check .` and `uv run ruff format --check .` exit `0`.
2. `uv run pytest -q` (all existing 1037+ tests + new `tests/test_kb_scripts.py`) exits `0`.
3. CLI verification on an isolated temp SQLite DB (never mutating production `./data/`):
   - `uv run python scripts/ingest_kb.py --dry-run`
   - `uv run python scripts/ingest_kb.py --delta --skip-embed` (run twice: 1st indexes 10 files, 2nd skips all 10 as unchanged)
   - `uv run python scripts/ingest_kb.py --file 00-product-truth.md --dry-run`
   - `uv run python scripts/push_hot_data.py --dry-run`
   - `uv run python scripts/push_hot_data.py --local --db /tmp/...` + end-to-end `resolve_hot_data_for_turn` check for `{{hot:changelog}}`, `{{hot:features}}`, `{{hot:known-issues}}`.
