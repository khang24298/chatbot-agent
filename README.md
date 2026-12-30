# Local MCP Support Agent — Docker Self-Hosted Edition

Self-hosted sales and support chatbot: Python 3.12 + FastAPI + SQLite in one Docker container, with a website widget, chat channels and an admin console. It started as a port of the Cloudflare edition of **Local MCP Support Agent** and now has features of its own.

## Status

Runs today for Local MCP. Not yet ready for other businesses; [docs/RELEASE-PLAN-SMB.md](docs/RELEASE-PLAN-SMB.md) (Vietnamese) says what is missing and in which order it will be built.

| Area | Today | Not yet |
|---|---|---|
| Channels | Website widget, Zalo Bot | Telegram, Messenger, Zalo OA |
| Bots | One sales bot, plus any number of custom agents; each channel can have its own voice and contacts | Sales features (lead memory, Golden Q&A, turn planning) for custom agents |
| Live data | Price and promotion tables from a link, a file or a webhook | Product catalog. A source keeps at most 200 rows and 12,000 characters (default 80 rows, 4,000), and the rest is dropped |
| People | Contact card, alerts by email or webhook, flags on a 👎 or a failed reply | Replying from `/admin`, pausing the bot in a chat, flagging unhappy customers automatically |
| Branding | Brand, contacts and product facts can be edited in `/admin` | Widget texts, hand-off cards, alert emails and two tools still name Local MCP |

## Documentation

| Document | For |
|---|---|
| [SELF-HOST-GUIDE-VI.md](docs/SELF-HOST-GUIDE-VI.md) | Installing and running it (Vietnamese) |
| [CHANNELS.md](docs/CHANNELS.md) | Developers: channels, custom agents, knowledge bases |
| [ACTIVE-LEARNING-DESIGN.md](docs/ACTIVE-LEARNING-DESIGN.md) | Active Learning & Proactive Follow-Up architecture (closed-loop human-in-the-loop improvement) |
| [RELEASE-PLAN-SMB.md](docs/RELEASE-PLAN-SMB.md) | Release plan for small and medium businesses (Vietnamese) |
| [CHATBOT-CORE-DESIGN.md](docs/CHATBOT-CORE-DESIGN.md) | Longer-term design; its first table says what is built (Vietnamese) |
| `DOCKER-PYTHON-*.md`, `SALES-QUALITY-*.md`, `AGENT-PROMPTS.md` | History: finished plans and their prompts |

## Highlights

- **Single-Container Default:** One container (`support-agent`) + one volume (`/data/support-agent.db` with SQLite WAL, FTS5, NumPy vector search, and TTL KV). Optional `redis` profile for multi-replica deployments.
- **Pre-Baked Local ONNX Embeddings ($0 Offline):** `intfloat/multilingual-e5-small` (384-dim, VI/EN) is downloaded via `fastembed` during `docker build` into `/app/.cache/fastembed`. Instant startup, zero embedding API cost. Optional `openai-compatible` and `gemini` embedding overrides supported.
- **Zero Node.js in Runtime Image:** Serves the prebuilt `static/widget.js` directly from FastAPI. Its source is in `widget/`.
- **Pluggable LLM & Tiered Fallback Router:** OpenAI-compatible (Chat Completions & Responses API), OpenAI, and Gemini with modality-aware cooldowns (`text` vs `vision`), `fast`/`closer`/`any` tier routing, transient retry, static-prefix prompt caching, and AES-256-GCM Secret Vault.
- **Sales-Quality Suite (`cost-saver` vs `sales-pro`):** Defaults to `cost-saver` for backward compatibility; toggle `sales-pro` in `/admin` for Persona Studio, Decision Router (`heuristic` / `typesafe-jev`), Golden Q&A ("Dạy Bot"), async Lead Memory, Handoff Guard + Owner Lead Alerts, accent-insensitive Vietnamese FTS5 RAG, and SSE streaming (`POST /api/chat?stream=1`).
- **Chat Channels & Custom Agents:** Connect Zalo Bot (or any channel, by adding one adapter file) in `/admin` -> **Bots & Channels**, and give each channel its own agent with its own knowledge bases. All chats appear in Conversations with a channel filter and customer names. See [docs/CHANNELS.md](docs/CHANNELS.md).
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

- **LLM Providers:** Set `LLM_PROVIDER` (`openai-compatible`, `openai`, `gemini`, `openai-codex`), `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` in `.env` — or manage encrypted keys and multi-route fallbacks live in `/admin` (Secret Vault overrides `.env`).
- **ChatGPT subscription (`openai-codex`):** In `/admin` -> **Model Fallback**, press **Connect via Device Code**, then add the **OpenAI Codex (gpt-6-luna)** route. Tokens are encrypted in SQLite and renew themselves. While the account is signed out, these routes are skipped, so keep a second route from another provider.
- **Reasoning effort:** `LLM_REASONING_EFFORT` (default `auto`), or per route in `/admin`. If a provider refuses the setting, the request is repeated without it.
- **Web search:** Set `TAVILY_API_KEY` (or store it in Secret Vault) to give the bot a `web_search` tool, at most 2 searches per message. Answers that used it are not cached.
- **Notifications (Resend / SMTP):** Set `ADMIN_NOTIFY_EMAIL` plus either `RESEND_API_KEY` or `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`, `SMTP_USE_TLS`.
- **Google Drive Live KB Sync:** Set `GDRIVE_FOLDER_ID` plus Service Account (`GDRIVE_SERVICE_ACCOUNT_EMAIL`, `GDRIVE_PRIVATE_KEY_PEM`) or `GDRIVE_API_KEY`.
- **Admin roles & internal documents:** `ADMIN_API_KEY` is the recovery `owner`; create named `owner`/`editor`/`agent`/`auditor` keys in `/admin` -> Access. Documents are kept in knowledge bases: the website reads `public`, custom agents read the bases you give them, and nothing reads `internal`. Files in `kb/<name>/` go to the base `<name>`.
- **Hot-Data v2 & Webhooks:** Manage live CSV/XLSX/JSON/Google Sheet sources in `/admin` -> Knowledge Base -> Hot-Data, and authenticate push updates with `HOT_DATA_WEBHOOK_SECRET`.
- **Multi-Replica Scale (Optional Redis):** Set `KV_BACKEND=redis` and `REDIS_URL=redis://redis:6379/0` in `.env`, then run:
  ```bash
  docker compose --profile redis up -d
  ```

### Behind a reverse proxy: set `TRUSTED_PROXIES`

Rate limits are per client IP. The app reads `X-Forwarded-For`, `CF-Connecting-IP` and `X-Real-IP` only when the connection comes from an IP or CIDR listed in `TRUSTED_PROXIES`; otherwise it uses the socket IP.

- **Behind Nginx, Caddy or Cloudflare Tunnel, you must set it.** Left empty, all visitors share one rate limit (15 messages per 10 minutes by default). The log warns about this once per process.
- **Exposed directly, leave it empty.**

```env
# Subnet of the Docker compose network (find yours with `docker network inspect`)
TRUSTED_PROXIES=172.18.0.0/16
```

Keep port 8000 closed to the internet when you set this. Do not set uvicorn's `FORWARDED_ALLOW_IPS=*`, which would accept forged IPs again. Full Nginx and Cloudflare Tunnel examples are in [section 6 of the self-host guide](docs/SELF-HOST-GUIDE-VI.md).

## Sales-Pro Mode, Persona Studio & Streaming

All sales-quality features stay disabled by default (`mode: "cost-saver"`) so existing deployments keep zero extra latency or token cost until enabled in `/admin`:

- **`cost-saver` vs `sales-pro`:** Switch modes in `/admin` -> **Persona & Sales**. `cost-saver` uses the zero-cost `heuristic` router and compact prompt; `sales-pro` unlocks the Vietnamese product truth table, tiered `fast`/`closer` escalation, Golden Q&A retrieval, Lead Memory, and Owner Lead Alerts.
- **Persona Studio:** Configure brand name, Vietnamese register (`viRegister`), sales playbook, handoff contact info, golden dialogues, and strict guardrails in the **Persona & Sales** tab or via `GET/PUT /api/admin/persona`.
- **Decision Router (`heuristic` / `typesafe-jev`):** Defaults to the built-in 0ms/$0 `heuristic` classifier. To enable `typesafe-jev` (`jev-1.16.0` via TypeSafe API or `typesafe/jev-1.16` via OpenRouter with a 650ms fail-open timeout), set `TYPESAFE_API_KEY` or `OPENROUTER_API_KEY` (or store them in Secret Vault), configure it in the **Model Fallback** tab, and verify with **Live Test** (`POST /api/admin/decision-router/test`). In `sales-pro` mode it also suggests the tone, the reasoning effort (for routes set to `auto`) and whether to search the web.
- **Golden Q&A ("Dạy Bot"):** Promote strong replies from the **Conversations** tab with one click (**Dạy Bot / Lưu câu mẫu**) or manage entries in **Persona & Sales** (`GET/POST/PUT/DELETE /api/admin/golden-qa`). Stored in SQLite `golden_qa` and the `golden_qa` vector namespace (gated to 0 vector queries when empty).
- **Lead Memory & Owner Lead Alerts:** Conversation lead state (`lead_state_json`, `sales_stage`) is saved with each turn, before the reply completes; owner alerts are sent afterwards. The Handoff Guard automatically creates a handoff card when the bot confirms escalation or a visitor shares a phone number / `ready_to_buy` signal, triggering deduplicated owner alerts (1-hour KV dedup, bypassed on phone numbers) via Resend, SMTP, or webhook.
- **SSE Streaming (`POST /api/chat?stream=1`):** Streams `text/event-stream` frames (`event: status`, `event: delta`, `event: done`) while keeping standard JSON on `POST /api/chat`. Supported automatically by the bundled `static/widget.js` (with clickable links).

## Active Learning & Proactive Follow-Up

Human-in-the-loop continuous improvement and idle follow-ups, managed live in `/admin` -> **Active Learning** (`GET/PUT /api/admin/learning/config`, stored in SQLite `kb_meta`):

- **Signal Capture (`learning_signals`):** Captures explicit flags (`flagged`), negative ratings (`rating_down`), positive ratings (`rating_up`), and real-time Decision + heuristic implicit dissatisfaction/praise (`implicit_dissatisfied`, `implicit_positive`) with zero extra LLM calls on the live chat path.
- **Daily Synthesis Cron (`learning_proposals`):** An APScheduler daily job (default `02:00` Asia/Ho_Chi_Minh, plus manual **Chạy tổng hợp ngay** via `POST /api/admin/learning/run`) uses the LLM router to verify implicit signals, cluster recurring issues, and draft reviewable **Fixes** (from flags/dislikes/dissatisfaction) and **Wins** (from likes/praise) targeting `kb`, `hot_data`, `persona`, or `golden_qa`. Explicit flags, 👎, and 👍 are never dismissed.
- **Admin Review, Atomic Apply & 1-Click Rollback:** Nothing is auto-applied. Admins inspect evidence links, edit diffs, and approve (`POST /api/admin/learning/proposals/{id}/approve`, enforcing both `learning:write` and the target resource's write permission), triggering normal re-chunking/re-embedding and cache invalidation while saving a `rollback_snapshot` for 1-click undo (`.../rollback`).
- **Proactive Follow-Up (Widget + Channels):** After a substantive advisory/support reply, if the user stays idle without rating and the bot is not paused for human takeover, the website widget (`POST /api/chat/proactive`, default 90s idle) shows a contextual check-in with quick-action chips (`👍 Rõ ràng, hữu ích`, `🔧 Vẫn đang vướng`, `👎 Chưa đúng ý`), while a 5-minute channel-agnostic sweep sends bounded check-ins on connected channels within local active hours.

## Alerts and Flags

Set `ADMIN_NOTIFY_EMAIL`: it has no default, and without it no email is sent. A webhook (`NOTIFY_WEBHOOK_URL`) works without it. While no alert can be sent, `/admin` shows a reminder.

| What happens | Flagged in Conversations | Alert |
|---|---|---|
| 👎 on the website widget | Yes | Yes |
| 👍 on the website widget | No | Only with `ADMIN_NOTIFY_ON_RATING=all` |
| The bot sends a contact card (asks for a person, complains, wants to buy, leaves a phone number) | No | Yes, at most one an hour per chat and card type; always for a phone number |
| A message the bot could not answer or deliver, on the website or a channel | Yes | Only if it holds a phone number |
| The bot says it does not know, or the customer is unhappy without asking for a person | No | No |

The bot keeps answering in every case. To take over, contact the customer outside `/admin`.

## When a Part Fails

| Part | What customers get |
|---|---|
| ChatGPT account signed out, or one provider down | The next route answers |
| Tavily down | An answer without web search; after 2 failures in a row, no search for 1 minute |
| Decision model down | The built-in rules; after 3 failures in a row, the model is skipped for 1 minute |
| Reasoning effort refused by a provider | The same model answers without the setting |
| Slow DNS for a route's `baseUrl` | The last checked routing configuration stays in use; other chats are not held up |

If every route fails there is no model left to answer, so configure at least two providers.

## Upgrading Existing Deployments

1. Back up `/data/support-agent.db` (see Backup & Restore below).
2. Rebuild and restart the container (`docker compose up -d --build`). On boot, the server applies every new file in `migrations/`. `0005_sales_quality.sql` needs step 3 below (it adds `title_folded`/`content_folded`, rebuilds `kb_chunks_fts`, adds lead/decision columns, and creates `golden_qa`).
3. Populate `title_folded` and `content_folded` for existing KB chunks to enable accent-insensitive Vietnamese FTS5 search:
   ```bash
   # Option A: Re-ingest local Markdown KB files
   docker compose exec support-agent python scripts/ingest_kb.py

   # Option B: Reindex all existing DB chunks via Admin API
   curl -X POST http://127.0.0.1:8000/api/admin/kb/reindex \
     -H "Authorization: Bearer $ADMIN_API_KEY"
   ```

Migrations `0006` (document access, admin keys, audit log), `0007`–`0010` (channels, agents, human takeover, chat roles), and `0011` (active learning tables & proactive tracking) need no extra step. Existing documents stay public, and existing conversations are kept as channel `website`.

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

# Only after changing widget/widget.ts (needs Node.js); commit static/widget.js too
npm ci --prefix widget && npm run build --prefix widget
```

## License

This project is licensed under the [MIT License](LICENSE).
