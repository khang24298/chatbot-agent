# Kế hoạch Triển khai — `local-mcp-support-agent-docker`

- **Trạng thái:** `LOCKED — READY FOR EXECUTION`
- **Thiết kế tham chiếu:** [docs/DOCKER-PYTHON-DESIGN.md](DOCKER-PYTHON-DESIGN.md)
- **Repo đối chiếu (chỉ đọc):** `/home/khangnt/project/local-mcp-support-agent` (`1cffaf0`)
- **Quyết định đã chốt:**
  1. **Embedding mặc định:** Nhúng sẵn Local ONNX (`fastembed`, pre-download trong `docker build`, $0/offline), vẫn hỗ trợ tuỳ chọn `openai-compatible` và `gemini`.
  2. **Widget:** Copy sẵn `local-mcp-support-agent/dist/widget.js` vào `static/widget.js` (không cài Node.js trong Docker).
  3. **Vị trí repo:** `/home/khangnt/project/local-mcp-support-agent-docker`.

---

## Phase 1 — Khởi tạo Repo, Cấu hình & Tầng Storage (SQLite + KV + Vector)
- [ ] Khởi tạo Git repo, `pyproject.toml` (quản lý bằng `uv`, Python 3.12, deps gồm `fastapi`, `uvicorn`, `httpx`, `aiosqlite`, `numpy`, `cryptography`, `apscheduler`, `pydantic-settings`, `fastembed`, dev deps: `pytest`, `pytest-asyncio`, `respx`, `ruff`), `.gitignore`, `.env.example`, `app/config.py`.
- [ ] Copy nguyên bản `migrations/0001..0003` từ `local-mcp-support-agent/migrations/` và tạo `migrations/0004_docker_kv_and_vectors.sql` (`kv_entries`, `vector_entries`).
- [ ] Cài đặt `app/storage/db.py` (SQLite WAL + FTS5 + auto-migrator), `app/storage/kv_store.py` (SQLite TTL KV mặc định + Redis tuỳ chọn), `app/storage/vector_store.py` (SQLite BLOB + NumPy cosine similarity, metadata filter `lang`/`kb_version`/`category`, namespaces `kb`/`semcache`, kiểm tra `dim` an toàn).
- [ ] Đồng bộ `static/widget.js` và `kb/*.md` từ repo gốc.
- [ ] Tạo `tests/conftest.py` với in-memory SQLite, `FakeKVStore`, `FakeEmbeddingAdapter`, `AsyncClient` fixtures.
- **Verify Gate 1:** `uv sync && uv run ruff check app tests && uv run pytest tests/test_storage.py -v` (test migrations + FTS5 + KV TTL + Vector cosine filter).

## Phase 2 — Security Middleware, Secret Vault & Prompt Stability
- [ ] Cài đặt `app/security/middleware.py` (CORS allowlist + same-origin, constant-time `ADMIN_API_KEY`, HMAC-SHA256 1h session, optional Turnstile, per-IP 15/10m & 40/day rate limit, daily token budget circuit breaker).
- [ ] Cài đặt `app/llm/secret_vault.py` (AES-256-GCM với `cryptography`, masking, SQLite `kb_meta` storage, vault > env precedence, fail-closed).
- [ ] Cài đặt `app/agent/prompt.py` (byte-for-byte deterministic `STATIC_SYSTEM_PREFIX`, `00-app-brief.md` guardrails, `<knowledge_context>` injection neutralization, frozen tool schemas).
- [ ] Port & chạy pass 3 bộ test đối chiếu:
  - `tests/test_prompt_cache_stability.py` (đối chiếu `prompt-cache-stability.test.ts`)
  - `tests/test_security.py` phần helpers (đối chiếu `security.test.ts`)
  - `tests/test_secret_vault.py` phần crypto & store (đối chiếu `secret-vault.test.ts`)
- **Verify Gate 2:** `uv run ruff check app tests && uv run pytest tests/test_prompt_cache_stability.py tests/test_security.py tests/test_secret_vault.py -v`.

## Phase 3 — RAG Pipeline, Cache Layers (L0 & L1) & Google Drive Sync
- [ ] Cài đặt `app/rag/chunker.py` (SHA-256, YAML/GDocs/filename metadata, 350–500 token overlap + headings), `app/rag/retriever.py` (parallel FTS5 BM25 + Vector cosine -> RRF `k=60`, top-4 / ~1200 token cap, FTS5 graceful fallback), `app/rag/kb_admin.py`.
- [ ] Cài đặt `app/cache/exact_cache.py` (L0 NFC Vietnamese normalization, TTL, `kb_version`/`hot_version`) và `app/cache/semantic_cache.py` (L1 eligibility gate, cosine `>= 0.93`, `hit_count++`, `queryVector` reuse).
- [ ] Cài đặt `app/rag/gdrive_auth.py` (RS256 JWT + token cache + API key fallback) và `app/rag/gdrive_sync.py` (delta sync + `text/plain` fallback).
- [ ] Port & chạy pass 3 bộ test đối chiếu:
  - `tests/test_chunker_and_rrf.py` (đối chiếu `chunker-and-rrf.test.ts`)
  - `tests/test_cache_layers.py` (đối chiếu `cache-layers.test.ts`)
  - `tests/test_gdrive_sync.py` (đối chiếu `gdrive-sync.test.ts`)
- **Verify Gate 3:** `uv run ruff check app tests && uv run pytest tests/test_chunker_and_rrf.py tests/test_cache_layers.py tests/test_gdrive_sync.py -v`.

## Phase 4 — Pluggable LLM Adapters, Local ONNX Embeddings & Model Fallback Router
- [ ] Cài đặt `app/llm/types.py`, `app/llm/openai_compatible.py` (Chat Completions + Responses `/v1/responses`, SSE streaming, fragmented tool calls, multimodal images, `prompt_cache_key`, `cached_tokens`, DeepSeek `prompt_cache_hit_tokens`), `app/llm/gemini.py` (REST API, thought-part skipping, `cachedContentTokenCount`, SSE, multimodal).
- [ ] Cài đặt `app/llm/embeddings.py` với `LocalONNXEmbeddingAdapter` (`fastembed`, mặc định), `OpenAICompatibleEmbeddingAdapter` (sorting out-of-order indices), `GeminiEmbeddingAdapter`, và `create_embedding_adapter`.
- [ ] Cài đặt `app/llm/factory.py`, `app/llm/routing_types.py`, `app/llm/routing_store.py`, `app/llm/fallback_router.py` (ordered fallback, modality-aware cooldown `text` vs `vision`, SSRF guard với DNS/IP check).
- [ ] Port & chạy pass `tests/test_llm_adapters.py` (đối chiếu `llm-adapters.test.ts` + unit test `LocalONNXEmbeddingAdapter`).
- **Verify Gate 4:** `uv run ruff check app tests && uv run pytest tests/test_llm_adapters.py -v`.

## Phase 5 — Hot-Data v2, 5 Agentic Tools, Agent Loop, Conversations & Alerts
- [ ] Cài đặt `app/hot_data/` (`types.py`, `parsers.py` gồm URL norm + SSRF guard + RFC-4180 VI CSV + `.xlsx` ZIP/XML 128KB cap + JSONPath, `reader.py`, `store.py`, `resolver.py`, `webhook_adapters.py`).
- [ ] Cài đặt 5 tools trong `app/tools/` (`search_kb`, `get_latest_release`, `diagnose_setup`, `build_handoff_card`, `get_hot_data`).
- [ ] Cài đặt `app/agent/loop.py` (4-layer funnel L0 -> L1 -> L2 -> L3, `max_steps=3`, tool timeout, escalation model retry, budget degradation, image bypass & image-only turns).
- [ ] Cài đặt `app/conversations/store.py` và `app/notify/email.py` (Resend + optional SMTP).
- [ ] Port & chạy pass:
  - `tests/test_hot_data.py` (đối chiếu `hot-data.test.ts`)
  - `tests/test_agent_loop.py` (đối chiếu `agent-loop.test.ts`)
- **Verify Gate 5:** `uv run ruff check app tests && uv run pytest tests/test_hot_data.py tests/test_agent_loop.py -v`.

## Phase 6 — FastAPI Routes (35 Endpoints), Admin Console UI, Cron & Integration Tests
- [ ] Cài đặt `app/routes/` (`public.py`, `admin_core.py`, `admin_kb.py`, `admin_conversations.py`, `hot_data.py`), `app/admin/ui.py` (3-tab Admin Console thích nghi cho Docker/SQLite), và `app/main.py` (FastAPI lifespan + APScheduler Cron `*/15 * * * *`).
- [ ] Viết `scripts/ingest_kb.py` và `scripts/sync_assets_from_cf.py`.
- [ ] Hoàn thiện & chạy pass toàn bộ integration tests:
  - `tests/test_security.py` (full route suite + image validation + `/api/admin/quota`)
  - `tests/test_secret_vault.py` (full `/api/admin/keys` + live model test suite)
  - `tests/test_model_fallback.py` (đối chiếu `model-fallback.test.ts` — full `/admin`, `/api/admin/models`, `/api/admin/kb/docs`, `/api/chat/feedback` + Resend/SMTP email)
- **Verify Gate 6:** `uv run ruff check app tests && uv run pytest -v` (toàn bộ 10/10 file test parity pass 100%).

## Phase 7 — Dockerization, Pre-Baked ONNX Model, Packaging & Real Container E2E Verify
- [ ] Viết `Dockerfile` (multi-stage `python:3.12-slim` + `uv`, pre-download model `fastembed` vào `/app/.cache/fastembed` lúc build, non-root user, `HEALTHCHECK`), `docker-compose.yml` (1-container default + optional `redis` profile), `.dockerignore`, `setup.sh`, `README.md`, `docs/SELF-HOST-GUIDE-VI.md`.
- [ ] **Verify Gate 7 (Bắt buộc chạy thật):**
  1. `uv run ruff check app tests && uv run ruff format --check app tests`
  2. `uv run pytest -v` (toàn bộ suite pass 100%)
  3. `docker build -t local-mcp-support-agent-docker:test .`
  4. Chạy container thật (port test, e.g. `18000:8000`), kiểm chứng:
     - `GET /api/health` (HTTP 200, `embeddingProvider: "local"`)
     - `GET /widget.js` (HTTP 200, non-empty JS)
     - `GET /admin` (HTTP 200, HTML 3 tab)
     - `POST /api/chat/session` (HTTP 200, HMAC token)
     - Chạy `scripts/ingest_kb.py` trong container với ONNX embedding thật → kiểm chứng DB có chunks & vector entries > 0
  5. Dọn dẹp container test sau khi verify xong.
