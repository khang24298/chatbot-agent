# Local MCP Support Agent — Docker Self-Hosted Edition

Standalone, zero-Cloudflare Python 3.12 + FastAPI + Docker edition of **Local MCP Support Agent** with 100% API, Shadow-DOM Widget, 4-tab Admin Console, and test parity.

## Highlights

- **Single-Container Default:** One container (`support-agent`) + one volume (`/data/support-agent.db` with SQLite WAL, FTS5, NumPy vector search, and TTL KV). Optional `redis` profile for multi-replica deployments.
- **Pre-Baked Local ONNX Embeddings ($0 Offline):** `intfloat/multilingual-e5-small` (384-dim, VI/EN) is downloaded via `fastembed` during `docker build` into `/app/.cache/fastembed`. Instant startup, zero embedding API cost. Optional `openai-compatible` and `gemini` embedding overrides supported.
- **Zero Node.js in Runtime Image:** Serves the prebuilt `static/widget.js` directly from FastAPI.
- **Pluggable LLM & Tiered Fallback Router:** OpenAI-compatible (Chat Completions & Responses API), OpenAI, and Gemini with modality-aware cooldowns (`text` vs `vision`), `fast`/`closer`/`any` tier routing, transient retry, static-prefix prompt caching, and AES-256-GCM Secret Vault.
- **Sales-Quality Suite (`cost-saver` vs `sales-pro`):** Defaults to `cost-saver` for backward compatibility; toggle `sales-pro` in `/admin` for Persona Studio, Decision Router (`heuristic` / `typesafe-jev`), Golden Q&A ("Dạy Bot"), async Lead Memory, Handoff Guard + Owner Lead Alerts, accent-insensitive Vietnamese FTS5 RAG, and SSE streaming (`POST /api/chat?stream=1`).
- **Live Knowledge Base & Hot-Data v2:** Admin Console Markdown CRUD, Google Drive delta sync, live URL/CSV/XLSX/JSON hot-data sources, and HMAC-signed webhooks.

## 3-Step Quickstart

```bash
# 1. Auto-generate secrets in .env, build image (pre-bakes ONNX model), and start container
chmod +x setup.sh && ./setup.sh

# 2. Seed initial Knowledge Base using the pre-baked local ONNX model
docker compose exec support-agent python scripts/ingest_kb.py

# 3. Open Admin Console to add your LLM provider key & fallback routes
#    http://127.0.0.1:8000/admin
```

Embed the widget on any site:

```html
<script src="https://your-domain.example/widget.js" defer></script>
```

## Configuration Summary

See `.env.example` for all environment variables and [docs/SELF-HOST-GUIDE-VI.md](docs/SELF-HOST-GUIDE-VI.md) for the full Vietnamese operations guide.

- **LLM Providers:** Set `LLM_PROVIDER` (`openai-compatible`, `openai`, `gemini`), `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` in `.env` — or manage encrypted keys and multi-route fallbacks live in `/admin` (Secret Vault overrides `.env`).
- **Notifications (Resend / SMTP):** Set `ADMIN_NOTIFY_EMAIL` plus either `RESEND_API_KEY` or `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`, `SMTP_USE_TLS`.
- **Google Drive Live KB Sync:** Set `GDRIVE_FOLDER_ID` plus Service Account (`GDRIVE_SERVICE_ACCOUNT_EMAIL`, `GDRIVE_PRIVATE_KEY_PEM`) or `GDRIVE_API_KEY`.
- **Hot-Data v2 & Webhooks:** Manage live CSV/XLSX/JSON/Google Sheet sources in `/admin` -> Knowledge Base -> Hot-Data, and authenticate push updates with `HOT_DATA_WEBHOOK_SECRET`.
- **Multi-Replica Scale (Optional Redis):** Set `KV_BACKEND=redis` and `REDIS_URL=redis://redis:6379/0` in `.env`, then run:
  ```bash
  docker compose --profile redis up -d
  ```

## Sales-Pro Mode, Persona Studio & Streaming

All sales-quality features stay disabled by default (`mode: "cost-saver"`) so existing deployments keep zero extra latency or token cost until enabled in `/admin`:

- **`cost-saver` vs `sales-pro`:** Switch modes in `/admin` -> **Persona & Sales**. `cost-saver` uses the zero-cost `heuristic` router and compact prompt; `sales-pro` unlocks the Vietnamese product truth table, tiered `fast`/`closer` escalation, Golden Q&A retrieval, Lead Memory, and Owner Lead Alerts.
- **Persona Studio:** Configure brand name, Vietnamese register (`viRegister`), sales playbook, handoff contact info, golden dialogues, and strict guardrails in Tab 4 (**Persona & Sales**) or via `GET/PUT /api/admin/persona`.
- **Decision Router (`heuristic` / `typesafe-jev`):** Defaults to the built-in 0ms/$0 `heuristic` classifier. To enable `typesafe-jev` (`jev-1.16.0` via TypeSafe API or `typesafe/jev-1.16` via OpenRouter with a 650ms fail-open timeout), set `TYPESAFE_API_KEY` or `OPENROUTER_API_KEY` (or store them in Secret Vault), configure it in Tab 1 (**Model & Routing**), and verify with **Live Test** (`POST /api/admin/decision-router/test`).
- **Golden Q&A ("Dạy Bot"):** Promote strong replies from Tab 3 (**Conversations**) with one click (**Dạy Bot / Lưu câu mẫu**) or manage entries in Tab 4 (`GET/POST/PUT/DELETE /api/admin/golden-qa`). Stored in SQLite `golden_qa` and the `golden_qa` vector namespace (gated to 0 vector queries when empty).
- **Lead Memory & Owner Lead Alerts:** Conversation lead state (`lead_state_json`, `sales_stage`) updates asynchronously via FastAPI `BackgroundTasks`. The Handoff Guard automatically creates a handoff card when the bot confirms escalation or a visitor shares a phone number / `ready_to_buy` signal, triggering deduplicated owner alerts (1-hour KV dedup, bypassed on phone numbers) via Resend, SMTP, or webhook.
- **SSE Streaming (`POST /api/chat?stream=1`):** Streams `text/event-stream` frames (`event: status`, `event: delta`, `event: done`) while keeping standard JSON on `POST /api/chat`. Supported automatically by the bundled `static/widget.js` (with clickable links).

## Upgrading Existing Deployments

1. Back up `/data/support-agent.db` (see Backup & Restore below).
2. Rebuild and restart the container (`docker compose up -d --build`). On boot, the server automatically applies `migrations/0005_sales_quality.sql` (adding `title_folded`/`content_folded`, rebuilding `kb_chunks_fts`, adding lead/decision columns, and creating `golden_qa`).
3. Populate `title_folded` and `content_folded` for existing KB chunks to enable accent-insensitive Vietnamese FTS5 search:
   ```bash
   # Option A: Re-ingest local Markdown KB files
   docker compose exec support-agent python scripts/ingest_kb.py

   # Option B: Reindex all existing DB chunks via Admin API
   curl -X POST http://127.0.0.1:8000/api/admin/kb/reindex \
     -H "Authorization: Bearer $ADMIN_API_KEY"
   ```

## Backup & Restore SQLite

```bash
# Online hot backup (WAL-safe)
docker compose exec support-agent python -c \
  "import sqlite3; src=sqlite3.connect('/data/support-agent.db'); dst=sqlite3.connect('/data/backup.db'); src.backup(dst); dst.close(); src.close()"
cp ./data/backup.db ./backup-$(date +%F).db

# Restore
docker compose down
cp ./backup-YYYY-MM-DD.db ./data/support-agent.db
rm -f ./data/support-agent.db-wal ./data/support-agent.db-shm
docker compose up -d
```

## Changing Embedding Model & Reindexing

- **Switch pre-baked local ONNX model:** Update `EMBEDDING_MODEL` in `.env` (e.g. `intfloat/multilingual-e5-large`), rebuild (`docker compose up -d --build`), and reindex:
  ```bash
  curl -X POST http://127.0.0.1:8000/api/admin/kb/reindex \
    -H "Authorization: Bearer $ADMIN_API_KEY"
  ```
- **Switch to API embeddings:** Set `EMBEDDING_PROVIDER=openai-compatible` (or `gemini`), `EMBEDDING_MODEL`, `EMBEDDING_BASE_URL`, and `EMBEDDING_API_KEY` in `.env`, restart (`docker compose up -d`), then call `POST /api/admin/kb/reindex`.

## Local Development & Tests

```bash
uv sync
uv run ruff check app tests scripts
uv run ruff format --check app tests scripts
uv run pytest -q
```
