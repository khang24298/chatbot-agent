# Agent Execution Prompts — `local-mcp-support-agent-docker`

Bộ 5 prompt tuần tự (gom 7 phase thành 5 lượt thực thi gọn) để chạy trên coding agent khác (Claude Code / Cursor / Codex / Antigravity). Mỗi prompt đều có **Reference files**, **Implementation scope**, và **Mandatory Verification Gate** (không pass không sang phần tiếp theo).

---

## Prompt 1 — Phase 1 & 2: Scaffold, Storage Layer, Security, Secret Vault & Prompt Stability

```text
You are building `/home/khangnt/project/local-mcp-support-agent-docker`, a standalone self-hosted Python 3.12 + Docker port of `/home/khangnt/project/local-mcp-support-agent`.

HARD RULES:
- NEVER modify anything inside `/home/khangnt/project/local-mcp-support-agent` (strictly read-only reference).
- First read `docs/DOCKER-PYTHON-DESIGN.md` and `docs/DOCKER-PYTHON-PLAN.md` in the target repo.
- Use `uv` for Python 3.12 dependency management. Zero Cloudflare dependencies.
- Default embedding provider is `local` (ONNX via `fastembed`, pre-cached in Docker image at `/app/.cache/fastembed`), with optional `openai-compatible` and `gemini`.
- Copy prebuilt `dist/widget.js`, `migrations/0001..0003`, and `kb/*.md` from the reference repo.

TASK — Execute Phase 1 & Phase 2:
1. Initialize repo scaffold:
   - `git init`, `.gitignore`, `.env.example`, `pyproject.toml` (deps: fastapi, uvicorn[standard], httpx, aiosqlite, numpy, cryptography, apscheduler, pydantic-settings, fastembed, python-multipart; dev: pytest, pytest-asyncio, respx, ruff).
   - Run `uv sync`.
   - Copy `migrations/0001_init_support_agent.sql`, `0002_model_fallback.sql`, `0003_hot_data.sql` from reference repo.
   - Add `migrations/0004_docker_kv_and_vectors.sql` defining `kv_entries(namespace, key, value, expires_at)` and `vector_entries(id, namespace, vector_blob, dim, lang, kb_version, category, metadata_json, updated_at)`.
   - Copy `dist/widget.js` -> `static/widget.js` and `kb/*.md` -> `kb/`.
2. Implement `app/config.py` (pydantic-settings mirroring reference `src/config.ts` plus Docker/SQLite/Redis/local-embed settings).
3. Implement `app/storage/`:
   - `db.py`: `aiosqlite` wrapper with `PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA busy_timeout=5000;` and deterministic SQL migration runner.
   - `kv_store.py`: `KVStore` protocol + `SQLiteKVStore` (default, TTL expiry) + `RedisKVStore` (optional).
   - `vector_store.py`: `VectorStore` protocol + `SQLiteNumpyVectorStore` (float32 BLOB, in-memory cache per namespace `kb`/`semcache`, cosine similarity, exact metadata filters `lang`/`kb_version`/`category`, dimension mismatch detection).
4. Implement `app/security/middleware.py`, `app/llm/secret_vault.py`, and `app/agent/prompt.py` by reading and matching exact behavior of:
   - Reference `src/security/middleware.ts`
   - Reference `src/llm/secret-vault.ts`
   - Reference `src/agent/prompt.ts` (keep `STATIC_SYSTEM_PREFIX` byte-for-byte deterministic across VI/EN, zero timestamps/IDs, exact brand guardrails, `<knowledge_context>` closing-tag neutralization, frozen 5 tool schemas).
5. Create `tests/conftest.py` and port 1-to-1 unit tests from reference `test/`:
   - `tests/test_prompt_cache_stability.py` (mirroring `prompt-cache-stability.test.ts`)
   - `tests/test_security.py` (mirroring "Security Middleware Helpers" from `security.test.ts`)
   - `tests/test_secret_vault.py` (mirroring "Secret Vault crypto primitives" & "Secret Vault D1 store & precedence" from `secret-vault.test.ts`)

VERIFICATION GATE (must all exit 0 before finishing):
- `uv run ruff check app tests`
- `uv run pytest -v tests/test_prompt_cache_stability.py tests/test_security.py tests/test_secret_vault.py`
Report exact test counts and any deliberate Python/Docker differences.
```

---

## Prompt 2 — Phase 3: RAG Pipeline, Cache Layers (L0 & L1) & Google Drive Delta Sync

```text
Continue building `/home/khangnt/project/local-mcp-support-agent-docker` (Phase 3).
NEVER modify `/home/khangnt/project/local-mcp-support-agent` (read-only reference).

Read these reference files before coding:
- `src/rag/chunker.ts`, `src/rag/retriever.ts`, `src/rag/kb-admin.ts`, `src/rag/gdrive-auth.ts`, `src/rag/gdrive-sync.ts`
- `src/cache/exact-cache.ts`, `src/cache/semantic-cache.ts`
- `test/chunker-and-rrf.test.ts`, `test/cache-layers.test.ts`, `test/gdrive-sync.test.ts`

TASK — Execute Phase 3:
1. Implement `app/rag/`:
   - `chunker.py`: deterministic SHA-256 hex, YAML frontmatter + Google Docs top metadata + filename conventions, 350-500 token overlap chunking preserving heading context.
   - `retriever.py`: FTS5 Vietnamese/technical token escaping, parallel SQLite FTS5 BM25 + `VectorStore` cosine search, exact RRF (`k=60`), top-4 / ~1200 token cap, precomputed `query_vector` reuse, graceful fallback to vector results if FTS5 fails.
   - `kb_admin.py`: live Markdown CRUD (`kb_documents`, `kb_sources`, `kb_chunks`, vector upsert/delete, `kb_version` recomputation).
   - `gdrive_auth.py`: RS256 Service Account JWT using `cryptography` (with PEM normalization + access token cache) + API key fallback.
   - `gdrive_sync.py`: incremental delta sync (add -> skip -> modify/add/delete, Google Doc markdown export with `text/plain` fallback, order-independent `kb_version` bump).
2. Implement `app/cache/`:
   - `exact_cache.py`: Layer 0 NFC/NFD Vietnamese normalization, punctuation/casing/whitespace normalization, SHA-256 key scoped by `kb_version`/`hot_version`/`lang`, TTL, malformed entry safety.
   - `semantic_cache.py`: Layer 1 eligibility gate (single-turn, 8..300 chars, non-live intent), cosine `>= 0.93` hit hydrating `semantic_cache_entries` + `hit_count++` + `last_hit_at`, miss returning `query_vector` for L2 reuse, expiry/version invalidation, skip write-back for `get_latest_release`/`build_handoff_card`/errors.
3. Port 1-to-1 tests from reference:
   - `tests/test_chunker_and_rrf.py` (including validation of all seed `kb/*.md` files against brand guardrails)
   - `tests/test_cache_layers.py`
   - `tests/test_gdrive_sync.py`

VERIFICATION GATE (must all exit 0):
- `uv run ruff check app tests`
- `uv run pytest -v tests/test_chunker_and_rrf.py tests/test_cache_layers.py tests/test_gdrive_sync.py`
- `uv run pytest -v` (ensure all previous tests stay green)
```

---

## Prompt 3 — Phase 4: LLM Adapters, Local ONNX + API Embeddings & Model Fallback Router

```text
Continue building `/home/khangnt/project/local-mcp-support-agent-docker` (Phase 4).
NEVER modify `/home/khangnt/project/local-mcp-support-agent` (read-only reference).

Read these reference files before coding:
- `src/llm/types.ts`, `src/llm/openai-compatible.ts`, `src/llm/gemini.ts`, `src/llm/embeddings.ts`, `src/llm/factory.ts`
- `src/llm/routing-types.ts`, `src/llm/routing-store.ts`, `src/llm/fallback-router.ts`
- `test/llm-adapters.test.ts`, `test/model-fallback.test.ts` (router & SSRF parts)

TASK — Execute Phase 4:
1. Implement `app/llm/types.py`, `app/llm/openai_compatible.py`, `app/llm/gemini.py`:
   - `openai_compatible.py`: support BOTH Chat Completions (`/v1/chat/completions`) AND Responses API (`/v1/responses`), optional `prompt_cache_key`, parse `cached_tokens` AND DeepSeek `prompt_cache_hit_tokens` (fallback 0), SSE streaming with fragmented tool call reassembly, multimodal base64 image serialization, descriptive errors on non-OK HTTP.
   - `gemini.py`: Google AI Studio REST API, tool/message translation, skip `thought` parts, parse `cachedContentTokenCount`, explicit `cachedContent` support, SSE streaming, multimodal images.
2. Implement `app/llm/embeddings.py`:
   - `LocalFastEmbedAdapter` (default `EMBEDDING_PROVIDER=local`): uses `fastembed.TextEmbedding` with `cache_dir=settings.fastembed_cache_path` and a verified bilingual VI/EN 1024-dim model (e.g. `intfloat/multilingual-e5-large`), run in `asyncio.to_thread` so it never blocks the event loop.
   - `OpenAICompatibleEmbeddingAdapter`: batching + sort out-of-order `index` fields.
   - `GeminiEmbeddingAdapter`: Google AI Studio `embedContent`/`batchEmbedContents`.
   - `create_embedding_adapter()` factory defaulting to `local` and validating API credentials when `openai-compatible` or `gemini` is selected.
3. Implement `app/llm/factory.py`, `app/llm/routing_types.py`, `app/llm/routing_store.py`, `app/llm/fallback_router.py`:
   - Ordered cross-provider fallback, modality-aware cooldown (`text` vs `vision`), `llm_route_health` SQLite persistence, Vault key resolution.
   - Strengthened SSRF guard: block non-HTTPS, localhost/private/link-local literals AND DNS-resolved private IPs (`ipaddress` + `socket.getaddrinfo`, configurable bypass flag only for unit tests if needed).
4. Port 1-to-1 tests from reference:
   - `tests/test_llm_adapters.py` (mirroring all OpenAI Chat, Responses API, DeepSeek cached tokens, SSE, Gemini, multimodal, factory, and embedding tests — replacing Workers AI adapter test with `LocalFastEmbedAdapter` test using a lightweight stub/mock for unit speed + optional slow real-model test).

VERIFICATION GATE (must all exit 0):
- `uv run ruff check app tests`
- `uv run pytest -v tests/test_llm_adapters.py`
- `uv run pytest -v`
```

---

## Prompt 4 — Phase 5: Hot-Data v2, 5 Agentic Tools, 4-Layer Agent Loop, Conversations & Alerts

```text
Continue building `/home/khangnt/project/local-mcp-support-agent-docker` (Phase 5).
NEVER modify `/home/khangnt/project/local-mcp-support-agent` (read-only reference).

Read these reference files before coding:
- `src/hot-data/*.ts` (types, parsers, reader, store, resolver, webhook-adapters)
- `src/tools/*.ts` (search-kb, get-latest-release, diagnose-setup, build-handoff-card, get-hot-data)
- `src/agent/loop.ts`, `src/conversations/store.ts`, `src/notify/email.ts`
- `test/hot-data.test.ts`, `test/agent-loop.test.ts`

TASK — Execute Phase 5:
1. Implement `app/hot_data/`:
   - `types.py`, `parsers.py`: Google Sheets edit/pubhtml & GitHub blob URL normalization, SSRF guard, RFC-4180 Vietnamese CSV parser (quoted commas/newlines -> Markdown), real `.xlsx` parser (`zipfile` + `xml.etree.ElementTree`, enforcing 128 KB cap), nested JSONPath -> compact Markdown table, private Google Sheet HTML login rejection.
   - `reader.py`, `store.py`, `resolver.py`: SQLite `hot_data_sources` CRUD, `hot_version` zero-vector cache invalidation, `always` / `keyword` / `{{hot:tag}}` KB quick-attach / on-demand catalog resolution while keeping `STATIC_SYSTEM_PREFIX` byte-stable.
   - `webhook_adapters.py`: `generic`, `google-apps-script`, `github-release` (auto-prepend changelog), `X-Webhook-Secret` / `Authorization: Bearer` / `X-HotData-Signature: sha256=<hmac>` auth, SHA-256 idempotency.
2. Implement 5 tools in `app/tools/`:
   - `search_kb.py`, `get_latest_release.py` (5-min KV cache + platform filter + graceful network error), `diagnose_setup.py` (all 6 deterministic playbooks with OS & client notes), `build_handoff_card.py` (Zalo VI `@khangnguyen81` / Telegram EN `@khangnguyen81` / Email `contacts@vietclans.org` + `handoff_leads` SQLite insert), `get_hot_data.py`.
3. Implement `app/agent/loop.py`:
   - Full 4-layer funnel (L0 -> L1 -> L2 reusing `query_vector` -> L3 max_steps=3), per-tool `asyncio.wait_for` timeout, Pydantic arg validation, escalation model retry on primary failure, daily budget degradation, image attachment bypass (L0/L1 read+write skipped; images attached only to current turn), image-only turns (skip L2 embedding/FTS + neutral instruction).
4. Implement `app/conversations/store.py` and `app/notify/email.py` (Resend API + optional SMTP fallback, notify ONLY on negative rating `down`).
5. Port 1-to-1 tests from reference:
   - `tests/test_hot_data.py` (unit + store + resolver + webhook adapter parts; API route tests completed in Phase 6)
   - `tests/test_agent_loop.py` (all 5 tool tests + all 10 agent loop funnel tests)

VERIFICATION GATE (must all exit 0):
- `uv run ruff check app tests`
- `uv run pytest -v tests/test_hot_data.py tests/test_agent_loop.py`
- `uv run pytest -v`
```

---

## Prompt 5 — Phase 6 & 7: 35 FastAPI Routes, Admin UI, Cron, Docker Image & Full E2E Parity Verification

```text
Complete `/home/khangnt/project/local-mcp-support-agent-docker` (Phase 6 & Phase 7).
NEVER modify `/home/khangnt/project/local-mcp-support-agent` (read-only reference).

Read these reference files before coding:
- `src/index.ts`, `src/admin/ui.ts`
- `test/security.test.ts` (Hono routes), `test/secret-vault.test.ts` (Admin API), `test/model-fallback.test.ts` (full suite), `test/hot-data.test.ts` (Admin API & webhook routes)
- `scripts/ingest-kb.mjs`, `scripts/eval-suite.mjs`

TASK — Execute Phase 6 & Phase 7:
1. Implement all 35 HTTP routes in `app/routes/` + `app/main.py` matching exact paths, status codes, auth, and JSON shapes of `src/index.ts`:
   - Public: `GET /widget.js`, `GET /api/health`, `POST /api/chat/session`, `POST /api/chat`, `POST /api/chat/feedback`
   - Admin Core: `GET /admin`, `GET /api/admin/metrics`, `GET /api/admin/quota` (report SQLite DB size, disk free, RAM, KV/vector counts instead of CF D1/KV/Vectorize quotas), `GET/PUT/DELETE /api/admin/keys`, `GET/PUT/DELETE /api/admin/models`, `POST /api/admin/models/reset-cooldown`, `POST /api/admin/models/test`
   - Admin KB: `POST /api/admin/kb/sync`, `POST /api/admin/kb/reindex`, `GET /api/admin/kb/status`, `GET/PUT/DELETE /api/admin/kb/docs`
   - Admin Conversations: `GET /api/admin/conversations`, `GET/PATCH /api/admin/conversations/:sessionId`
   - Hot-Data: `GET /api/admin/hot-data`, `POST /api/admin/hot-data/preview`, `POST /api/admin/hot-data/sync-all`, `GET/PUT/DELETE /api/admin/hot-data/:id`, `POST /api/admin/hot-data/:id/sync`, `POST /api/admin/hot-data/:id/upload`, `POST /api/hot-data/webhook/:id`
2. Implement `app/admin/ui.py` (3-tab Admin Console ported from `src/admin/ui.ts`, adapted for Docker/SQLite labels) and APScheduler in `app/main.py` lifespan (`*/15` Google Drive delta sync + due Hot-Data links + KV expiry cleanup).
3. Implement `scripts/ingest_kb.py` (CLI to seed `kb/*.md` into SQLite + Vector store) and `scripts/sync_assets_from_cf.py`.
4. Complete ALL remaining integration tests across all 10 test files:
   - `tests/test_security.py` (full route suite)
   - `tests/test_secret_vault.py` (full `/api/admin/keys` + FallbackLLMRouter suite)
   - `tests/test_model_fallback.py` (full `/admin`, `/api/admin/models`, `/api/admin/kb/docs`, `/api/chat/feedback` + Resend email suite)
   - `tests/test_hot_data.py` (full Admin API + `/api/hot-data/webhook/:id` suite)
5. Create Docker & Self-Hosting deliverables:
   - `Dockerfile`: multi-stage `python:3.12-slim` + `uv`, pre-download the default `fastembed` ONNX model into `/app/.cache/fastembed` during `docker build`, non-root user `appuser`, `VOLUME /data`, `HEALTHCHECK` probing port 8000 `/api/health`.
   - `docker-compose.yml`: single-container default (`support-agent` + named volume `support_data:/data`) + optional `redis` service under `profiles: ["redis"]`.
   - `.dockerignore`, `setup.sh` (interactive 1-command Docker setup generating `.env` with strong random secrets + `docker compose up -d --build` + health check), `README.md`, and `docs/SELF-HOST-GUIDE-VI.md`.

MANDATORY VERIFICATION GATE (all commands must exit 0):
1. `uv run ruff check app tests`
2. `uv run pytest -v` (confirm all 10 test files pass, report exact test count vs reference 90+ cases)
3. `docker build -t local-mcp-support-agent-docker:test .`
4. Run container with temp `.env` + volume, verify live HTTP smoke tests on port 8000:
   - `GET /api/health` -> 200 JSON with `kbVersion`
   - `GET /widget.js` -> 200 JS bundle
   - `GET /admin` -> 200 HTML
   - `POST /api/chat/session` -> 200 session token
   - `GET /api/admin/kb/status` with `ADMIN_API_KEY` -> 200 JSON
   - Tear down test container & clean up temp volumes.
5. Verify `scripts/ingest_kb.py` against a temp SQLite DB using real pre-baked local ONNX embeddings (`fastembed`) and confirm vector search returns relevant VI/EN chunks.
```
