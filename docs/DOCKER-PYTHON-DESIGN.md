# Thiết kế Kiến trúc — `local-mcp-support-agent-docker` (Python + Docker Self-Hosted)

- **Trạng thái:** `LOCKED — READY FOR EXECUTION`
- **Ngày tạo:** 2026-12-21
- **Repo tham chiếu (không sửa đổi):** `/home/khangnt/project/local-mcp-support-agent` (commit `1cffaf0`, Cloudflare Workers + D1 + KV + Vectorize)
- **Repo mới:** `/home/khangnt/project/local-mcp-support-agent-docker`
- **Mục tiêu:** Cung cấp phiên bản **Python + Docker** độc lập 100% (không phụ thuộc Cloudflare Workers / D1 / KV / Vectorize / Workers AI) dành cho khách hàng có VPS / hosting riêng, giữ nguyên **100% hành vi nghiệp vụ, HTTP API contract, Admin Console, Widget và độ phủ test** so với `local-mcp-support-agent`.

---

## 1. Nguyên tắc Thiết kế

1. **Zero Cloudflare Lock-in:** Chạy bằng 1 lệnh `docker compose up -d` trên bất kỳ VPS/host Linux/macOS/Windows nào (Coolify, Portainer, Railway, Fly.io, Ubuntu VPS).
2. **Single-Container Default (Zero External Infra Required):** Mặc định chỉ cần **1 container** (`support-agent`) + 1 Docker volume (`/data`) lưu toàn bộ SQLite (WAL + FTS5 + Vector BLOBs + TTL KV). Hỗ trợ tuỳ chọn `redis` profile nếu khách hàng scale nhiều worker.
3. **100% API & Widget Compatibility:** Giữ nguyên toàn bộ **35 HTTP endpoints**, JSON request/response schemas, mã lỗi, header CORS, HMAC session token, và `/widget.js` để tái sử dụng nguyên bản Widget và chạy đối chiếu trực tiếp bằng `eval-suite.mjs` / `uat-browser.mjs`.
4. **Test-Driven Parity:** Mọi module Python đều có bộ `pytest` tương ứng **1-1** với 10 file Vitest (90+ cases) của `local-mcp-support-agent/test/`.

---

## 2. Ánh xạ Hạ tầng: Cloudflare Workers → Python Docker

| Thành phần | `local-mcp-support-agent` (Cloudflare) | `local-mcp-support-agent-docker` (Python) | Chi tiết triển khai |
| :--- | :--- | :--- | :--- |
| **HTTP Runtime** | Hono on Cloudflare Workers (`src/index.ts`) | **FastAPI + Uvicorn** (`app/main.py`, `app/routes/*`) | Async I/O, Pydantic v2 validation, Lifespan hooks, `BackgroundTasks` thay `ctx.waitUntil`. |
| **Database + FTS5** | Cloudflare D1 (`migrations/0001..0003`) | **SQLite 3 (WAL mode) + FTS5** (`aiosqlite`) | File `/data/support-agent.db`. Chạy nguyên bản SQL schema `0001`, `0002`, `0003` + `0004_docker_kv_and_vectors.sql`. |
| **Vector Store** | Cloudflare Vectorize (`kb`, `semcache`, 1024-dim cosine) | **SQLite Vector Table + NumPy Cosine Search** (`app/storage/vector_store.py`) | Lưu float32 BLOB + metadata (`namespace`, `lang`, `kb_version`, `category`) trong SQLite, tải/cache index vào RAM để tính cosine < 2 ms cho hàng nghìn chunks, không cần container Qdrant/Milvus riêng và không lỗi native wheel trên ARM64/x64. |
| **KV Cache & Rate Limit** | Cloudflare KV (`EXACT_CACHE_KV`, `RATE_LIMIT_KV`) | **Pluggable KV (`sqlite` mặc định / `redis` tuỳ chọn)** (`app/storage/kv_store.py`) | Mặc định dùng bảng `kv_entries (namespace, key, value, expires_at)` trong SQLite với atomic upsert & lazy/cron expiry. Bật `KV_BACKEND=redis` khi chạy multi-replica. |
| **Embeddings** | Workers AI `@cf/baai/bge-m3` / OpenAI-compatible | **Local ONNX (`fastembed`) nhúng sẵn mặc định** + tuỳ chọn `openai-compatible` / `gemini` | Mặc định `EMBEDDING_PROVIDER=local` dùng `fastembed` (ONNX Runtime CPU, $0, chạy offline, pre-download model trong bước `docker build` vào `/app/.cache/fastembed` để khởi động tức thì). Model mặc định song ngữ VI/EN `intfloat/multilingual-e5-small` (384-dim, ~120 MB, nhanh trên CPU) hoặc `intfloat/multilingual-e5-large` (1024-dim); vẫn hỗ trợ đổi sang `openai-compatible` / `gemini` qua env. |
| **LLM & Fallback** | `openai-compatible` (Chat + Responses), `openai`, `gemini`, `workers-ai` | `openai-compatible` (Chat `/v1/chat/completions` + Responses `/v1/responses`), `openai`, `gemini` | Giữ nguyên `FallbackLLMRouter`, cooldown theo modality (`text` vs `vision`), `llm_route_health`, `SecretVault` (AES-256-GCM qua thư viện `cryptography`), static-prefix prompt caching. |
| **Cron Scheduler** | Cloudflare Cron (`*/15 * * * *`) | **APScheduler (`AsyncIOScheduler`)** trong FastAPI lifespan | Chạy Google Drive delta sync, Hot-Data link refresh (tối đa 10 nguồn/lần), và dọn rác KV/semcache hết hạn mỗi `CRON_INTERVAL_MINUTES` (mặc định 15 phút). |
| **Email Alerts** | Resend API (`src/notify/email.ts`) | **Resend API + tuỳ chọn SMTP** (`app/notify/email.py`) | Giữ nguyên Resend API; bổ sung fallback SMTP cho khách hàng self-host có mail server riêng. |
| **Widget & Admin UI** | `dist/widget.js` + `src/admin/ui.ts` | `static/widget.js` (đồng bộ từ bản build widget) + `app/admin/ui.py` (3 tab Admin Console) | Giữ nguyên 3 tab (Overview & Model Fallback + Vault, KB CRUD + Hot-Data, Conversations & Alerts); thay phần hiển thị Cloudflare D1/KV/Vectorize quota bằng Docker/SQLite/Disk/Memory status. |

---

## 3. Cấu trúc Thư mục Repo Mới

```text
local-mcp-support-agent-docker/
├── .agent/                          # Persistent memory (OVERVIEW, STATE, BOOKMARKS)
├── docs/
│   ├── DOCKER-PYTHON-DESIGN.md      # Tài liệu thiết kế này
│   ├── DOCKER-PYTHON-PLAN.md        # Kế hoạch triển khai theo phase
│   └── SELF-HOST-GUIDE-VI.md        # Hướng dẫn khách hàng tự deploy bằng Docker
├── app/
│   ├── __init__.py
│   ├── main.py                      # FastAPI app, lifespan (DB migrate + APScheduler), CORS, error handlers
│   ├── config.py                    # Typed Settings (pydantic-settings), đọc .env
│   ├── storage/
│   │   ├── db.py                    # aiosqlite connection pool (WAL, foreign_keys, busy_timeout) + migrator
│   │   ├── kv_store.py              # Abstract KV + SQLiteKVStore + RedisKVStore
│   │   └── vector_store.py          # Abstract VectorStore + SQLiteNumpyVectorStore (namespaces: kb, semcache)
│   ├── security/
│   │   └── middleware.py            # CORS allowlist + same-origin, HMAC-SHA256 session, Turnstile, rate limit, daily budget, constant-time admin auth
│   ├── llm/
│   │   ├── types.py                 # ChatMessage, ToolCall, LLMResponse, Usage, Modality
│   │   ├── secret_vault.py          # AES-256-GCM encrypt/decrypt, masking, SQLite kb_meta precedence
│   │   ├── openai_compatible.py     # Chat Completions + Responses API (/v1/responses), SSE, multimodal, cached_tokens
│   │   ├── gemini.py                # Google AI Studio REST API, thought-part skipping, cachedContentTokenCount, SSE
│   │   ├── embeddings.py            # OpenAICompatibleEmbedding, GeminiEmbedding, optional LocalONNXEmbedding
│   │   ├── routing_types.py         # Route config, cooldown constants
│   │   ├── routing_store.py         # D1/SQLite route config & llm_route_health CRUD
│   │   ├── fallback_router.py       # Ordered cross-provider fallback + modality-aware cooldown + SSRF guard
│   │   └── factory.py               # Provider resolution & validation
│   ├── cache/
│   │   ├── exact_cache.py           # Layer 0: NFC Vietnamese normalization, SHA-256 key, kb_version/hot_version
│   │   └── semantic_cache.py        # Layer 1: eligibility gate, cosine >= 0.93, hit_count++, queryVector reuse
│   ├── rag/
│   │   ├── chunker.py               # Deterministic SHA-256, YAML/GDocs/filename metadata, 350-500 token overlap
│   │   ├── retriever.py             # Parallel SQLite FTS5 BM25 + Vector cosine -> RRF (k=60), top-4 / ~1200 token cap
│   │   ├── kb_admin.py              # Live Markdown CRUD + reindex + kb_version bump
│   │   ├── gdrive_auth.py           # RS256 Service Account JWT (cryptography) + token cache + API key fallback
│   │   └── gdrive_sync.py           # Delta sync (add/skip/modify/delete) + text/plain fallback
│   ├── hot_data/
│   │   ├── types.py                 # HotDataSource, HotDataSyncResult, WebhookResult
│   │   ├── parsers.py               # URL normalization (Sheets/GitHub), SSRF guard (DNS + IP), CSV, .xlsx (ZIP+XML, 128KB cap), JSONPath
│   │   ├── reader.py                # Unified HTTPS link/file reader + Google login HTML detection
│   │   ├── store.py                 # SQLite hot_data_sources CRUD + hot_version
│   │   ├── resolver.py              # always / keyword / {{hot:tag}} / on-demand catalog resolution
│   │   └── webhook_adapters.py      # generic, google-apps-script, github-release (prepend), HMAC & SHA-256 idempotency
│   ├── tools/
│   │   ├── search_kb.py
│   │   ├── get_latest_release.py    # 5-min KV cache + platform filter
│   │   ├── diagnose_setup.py        # 6 deterministic OS/client playbooks
│   │   ├── build_handoff_card.py    # Zalo VI / Telegram EN / Email + handoff_leads log
│   │   └── get_hot_data.py          # On-demand hot-data fetch tool
│   ├── agent/
│   │   ├── prompt.py                # Byte-for-byte deterministic STATIC_SYSTEM_PREFIX + dynamic suffix + injection guard
│   │   └── loop.py                  # 4-layer funnel (L0 -> L1 -> L2 -> L3), max_steps=3, tool timeout, escalation, multimodal
│   ├── conversations/
│   │   └── store.py                 # conversations & conversation_messages CRUD + negative rating flagging
│   ├── notify/
│   │   └── email.py                 # Resend API + optional SMTP alert on negative feedback
│   ├── admin/
│   │   └── ui.py                    # 3-tab /admin HTML console (Docker/SQLite adapted)
│   └── routes/
│       ├── public.py                # /widget.js, /api/health, /api/chat/session, /api/chat, /api/chat/feedback
│       ├── admin_core.py            # /admin, /api/admin/metrics, /api/admin/quota, /api/admin/keys/*, /api/admin/models/*
│       ├── admin_kb.py              # /api/admin/kb/sync, /reindex, /status, /docs/*
│       ├── admin_conversations.py   # /api/admin/conversations/*
│       └── hot_data.py              # /api/admin/hot-data/* + /api/hot-data/webhook/:id
├── migrations/
│   ├── 0001_init_support_agent.sql  # Copy nguyên bản từ repo gốc
│   ├── 0002_model_fallback.sql      # Copy nguyên bản từ repo gốc
│   ├── 0003_hot_data.sql            # Copy nguyên bản từ repo gốc
│   └── 0004_docker_kv_and_vectors.sql # Bảng kv_entries + vector_entries cho Docker self-hosted
├── kb/                              # Seed VI/EN Markdown KB (đồng bộ từ repo gốc)
├── static/
│   └── widget.js                    # Prebuilt Shadow-DOM widget (đồng bộ từ dist/widget.js)
├── scripts/
│   ├── ingest_kb.py                 # CLI nạp kb/*.md vào SQLite + Vector store
│   └── sync_assets_from_cf.py       # Đồng bộ widget.js, migrations, kb/ từ repo gốc (read-only)
├── tests/                           # 10 file pytest đối chiếu 1-1 với local-mcp-support-agent/test/
│   ├── conftest.py                  # In-memory SQLite + FakeKV + FakeVectorStore + AsyncClient fixtures
│   ├── test_prompt_cache_stability.py
│   ├── test_security.py
│   ├── test_secret_vault.py
│   ├── test_chunker_and_rrf.py
│   ├── test_cache_layers.py
│   ├── test_llm_adapters.py
│   ├── test_model_fallback.py
│   ├── test_gdrive_sync.py
│   ├── test_hot_data.py
│   └── test_agent_loop.py
├── pyproject.toml                   # Quản lý bằng uv (FastAPI, uvicorn, httpx, aiosqlite, numpy, cryptography, apscheduler, pydantic-settings, pytest, pytest-asyncio, respx, ruff)
├── Dockerfile                       # Multi-stage python:3.12-slim + uv, non-root user, HEALTHCHECK
├── docker-compose.yml               # 1-container mặc định + optional redis profile
├── .dockerignore
├── .env.example                     # Đầy đủ biến môi trường, chú thích rõ ràng
├── setup.sh                         # Script cài đặt nhanh 1 lệnh cho khách hàng Linux/macOS
└── README.md
```

---

## 4. Ma trận Đối chiếu Test 1-1 với `local-mcp-support-agent/test/`

Mỗi file test trong `local-mcp-support-agent/test/` (tổng **10 file, 90+ test cases**) sẽ được port sang `tests/test_*.py` với cùng các assertions cốt lõi, sau đó chạy thêm kiểm chứng hộp đen (black-box) bằng script gốc:

| # | Test gốc (Vitest) | Test Python (`pytest`) | Trọng tâm đối chiếu |
| :--- | :--- | :--- | :--- |
| 1 | `prompt-cache-stability.test.ts` | `test_prompt_cache_stability.py` | Byte-for-byte identical `messages[0]` VI/EN, 0 timestamps/IDs, brand guardrails, `<knowledge_context>` injection escape, frozen tool schemas |
| 2 | `security.test.ts` | `test_security.py` | CORS allowlist + same-origin, constant-time admin key, HMAC 1h token, Turnstile skip, 15/10m & 40/day rate limit, budget breaker, image validation, `/api/admin/quota` |
| 3 | `secret-vault.test.ts` | `test_secret_vault.py` | AES-256-GCM random IV, tamper/wrong-key rejection, masking, SQLite `kb_meta` storage, vault > env precedence, fail-closed, `/api/admin/keys` |
| 4 | `chunker-and-rrf.test.ts` | `test_chunker_and_rrf.py` | SHA-256, metadata parser, 350-500 token overlap chunking, seed `kb/*.md` guardrails, FTS5 Vietnamese escaping, exact RRF `k=60`, top-4/1200-token cap, FTS5 fallback |
| 5 | `cache-layers.test.ts` | `test_cache_layers.py` | L0 NFC/NFD Vietnamese norm, TTL, `kb_version`/`lang` invalidation; L1 gate, `>= 0.93` hit + `hit_count++`, miss returning `queryVector`, expiry, skip live/handoff/error |
| 6 | `llm-adapters.test.ts` | `test_llm_adapters.py` | OpenAI Chat + Responses `/v1/responses`, `prompt_cache_key`, DeepSeek `prompt_cache_hit_tokens`, SSE + fragmented tool calls, Gemini + `cachedContentTokenCount` + thought skipping, multimodal images, embedding index sorting |
| 7 | `model-fallback.test.ts` | `test_model_fallback.py` | SSRF guard on `baseUrl`, modality cooldown (`vision` vs `text`), `/admin` + `/api/admin/models` CRUD + probe, `/api/admin/kb/docs` CRUD + vector upsert + `kb_version`, negative-only `down` flag + email + resolve |
| 8 | `gdrive-sync.test.ts` | `test_gdrive_sync.py` | RS256 Service Account JWT + token cache, API key fallback, order-independent `kb_version`, add -> skip -> modify/add/delete + `text/plain` fallback |
| 9 | `hot-data.test.ts` | `test_hot_data.py` | Sheets/GitHub URL norm, SSRF guard, RFC-4180 VI CSV, `.xlsx` ZIP/XML + 128KB cap, JSONPath, private Sheet HTML rejection, `always`/`keyword`/`{{hot:tag}}`/catalog + stable static prefix, Admin API + webhook adapters + HMAC + SHA-256 idempotency |
| 10 | `agent-loop.test.ts` | `test_agent_loop.py` | 5 tools, 4-layer funnel L0->L1->L2->L3, tool timeout, escalation retry, budget degradation, image bypass & image-only turns |
| **E2E** | `scripts/eval-suite.mjs` | Chạy trực tiếp script gốc trỏ vào `http://localhost:8000` | Kiểm chứng 69/69 eval assertions trên API Python thật |
| **UAT** | `docker compose up` + `curl` | Smoke test container thật | `/api/health`, `/widget.js`, `/admin`, `/api/chat/session`, `/api/chat` |

---

## 5. Khác biệt Có chủ đích & Rủi ro Kỹ thuật

1. **Embedding mặc định là Local ONNX (`fastembed`, $0, offline):** Khác với bản Cloudflare dùng Workers AI, bản Docker nhúng sẵn model ONNX trong Docker image ở bước `docker build` (không tải lúc runtime, không cần API key embedding). Khi đổi `EMBEDDING_PROVIDER` hoặc `EMBEDDING_MODEL` làm thay đổi chiều vector (`dim`), `vector_store` tự kiểm tra `dim` và yêu cầu chạy `POST /api/admin/kb/reindex` thay vì crash âm thầm. Trong `pytest`, luôn dùng `FakeEmbeddingAdapter` (deterministic vector) để test chạy nhanh < 3s không cần load ONNX thật, kèm 1 test riêng đánh dấu `@pytest.mark.slow` (hoặc smoke test trong container) để kiểm chứng `LocalONNXEmbeddingAdapter` thật.
2. **SQLite Concurrency:** Bật `PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA busy_timeout=5000;` và mặc định chạy Uvicorn `1 worker` (async event loop xử lý hàng trăm concurrent requests vì bottleneck nằm ở LLM HTTP I/O). Nếu khách hàng muốn multi-worker, dùng `KV_BACKEND=redis`.
3. **SSRF Guard chuẩn hơn trên Docker:** Ngoài kiểm tra scheme `https://` và hostname literal như Worker, Python dùng `socket.getaddrinfo` + `ipaddress` để chặn cả domain resolve ra private/loopback/link-local IP (tránh DNS rebinding vào metadata endpoint `169.254.169.254` hay Docker internal network).
4. **Không chạm vào repo `local-mcp-support-agent`:** Toàn bộ code mới nằm ở `/home/khangnt/project/local-mcp-support-agent-docker`; chỉ đọc file từ `local-mcp-support-agent` để đối chiếu logic & test.

---

## 6. Chiến lược Verify & Test Bắt buộc (Verification Contract)

Mọi Phase chỉ được tính là hoàn thành khi đạt đủ **3 tầng kiểm chứng** sau (không được bỏ qua hay đánh dấu xanh khi chưa chạy thật):

1. **Tầng 1 — Static & Lint Gate:**
   - `uv run ruff check app tests` (0 errors)
   - `uv run ruff format --check app tests`
2. **Tầng 2 — Unit & Integration Test Parity Gate (1-1 với `local-mcp-support-agent/test/`):**
   - Chạy `uv run pytest -v` (exit code 0, 0 skipped trừ khi được đánh dấu rõ `@pytest.mark.slow`).
   - Toàn bộ **10 file test** phải đối chiếu đầy đủ các kịch bản trong 10 file Vitest gốc (90+ assertions):
     - Prompt cache byte-stability, Security + CORS + HMAC + Rate Limit + Budget + Image validation, Secret Vault AES-256-GCM, Chunker + FTS5 + RRF `k=60`, L0/L1 Cache, LLM Adapters (Chat + Responses + Gemini + SSE + Multimodal + Embeddings), Model Fallback + Modality Cooldown + Admin CRUD + Feedback Email, Google Drive RS256 Delta Sync, Hot-Data v2 (URL/CSV/XLSX/JSONPath/Webhook/HMAC/Idempotency), và Agent Loop 4-layer funnel + 5 tools.
3. **Tầng 3 — Real Docker Runtime & Black-Box Parity Gate:**
   - `docker build -t local-mcp-support-agent-docker:test .` (verify bước pre-download model ONNX `fastembed` thành công, image không chứa Node.js hay secrets).
   - Khởi chạy container thật (`docker compose up -d` hoặc `docker run`) và kiểm chứng:
     - `GET /api/health` → HTTP 200, `status: "ok"`, `embeddingProvider: "local"`.
     - `GET /widget.js` → HTTP 200, `application/javascript`, khớp kích thước với `local-mcp-support-agent/dist/widget.js`.
     - `GET /admin` → HTTP 200, HTML 3 tab.
     - `POST /api/chat/session` → HTTP 200, trả HMAC token hợp lệ.
     - Chạy `scripts/ingest_kb.py` trong container với ONNX embedding thật → kiểm chứng `kb_chunks` + `vector_entries` > 0 và search ra kết quả tiếng Việt/Anh.
     - Chạy đối chiếu hộp đen bằng `node /home/khangnt/project/local-mcp-support-agent/scripts/eval-suite.mjs` (offline/endpoint mode) để xác nhận tương thích contract.
