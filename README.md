# Local MCP Support Agent — Docker Self-Hosted Edition

Standalone, zero-Cloudflare Python 3.12 + FastAPI + Docker edition of **Local MCP Support Agent** with 100% API, Shadow-DOM Widget, 3-tab Admin Console, and test parity.

## Highlights

- **Single-Container Default:** One container (`support-agent`) + one volume (`/data/support-agent.db` with SQLite WAL, FTS5, NumPy vector search, and TTL KV). Optional `redis` profile for multi-replica deployments.
- **Pre-Baked Local ONNX Embeddings ($0 Offline):** `intfloat/multilingual-e5-small` (384-dim, VI/EN) is downloaded via `fastembed` during `docker build` into `/app/.cache/fastembed`. Instant startup, zero embedding API cost. Optional `openai-compatible` and `gemini` embedding overrides supported.
- **Zero Node.js in Runtime Image:** Serves the prebuilt `static/widget.js` directly from FastAPI.
- **Pluggable LLM & Fallback Router:** OpenAI-compatible (Chat Completions & Responses API), OpenAI, and Gemini with modality-aware cooldowns (`text` vs `vision`), static-prefix prompt caching, and AES-256-GCM Secret Vault.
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
uv run ruff check app tests
uv run ruff format --check app tests
uv run pytest -v
```
