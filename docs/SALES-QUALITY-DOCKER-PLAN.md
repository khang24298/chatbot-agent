# Sales-Quality, Production Hardening & Parity Upgrade Plan (Docker Python Edition)

- **Target Repo:** `/home/khangnt/project/local-mcp-support-agent-docker` (branch `main`, base `4556d29`)
- **Reference Repo (Read-Only):** `/home/khangnt/project/local-mcp-support-agent` (`main`, diff `1cffaf0..f75ce2b` — 15 commits)
- **Status:** `COMPLETED — VERIFIED`
- **Execution Track:** Track 2 — Architect + Delegate Mode (`delegate(runtime="auto")`)

---

## 1. Tóm tắt phạm vi cập nhật từ `local-mcp-support-agent` (`1cffaf0..f75ce2b`)

| Nhóm thay đổi trên `main` | Commits nguồn | Áp dụng cho bản Docker Python |
|---|---|---|
| **Vietnamese RAG & Anti-Poisoning Cache** | `0cb8495`, `94bc388` | Port đầy đủ: migration `0005`, `app/rag/vietnamese.py` (accent folding `đ->d`, slang chat Việt, giữ danh từ có dấu trong FTS5, multi-turn query expansion), cache anti-poisoning guards, tự động purge L0/L1 khi feedback `down`. |
| **Persona Studio & Product Truth Table** | `0cb8495`, `ec6b5aa`, `9e631ae`, `b56b8f2` | Port đầy đủ: `app/persona/{types,store}.py`, `app/agent/product_facts.py` (bảng sự thật tiếng Việt, quy tắc hỏi duyệt file/terminal, cấm cụm "an toàn tuyệt đối"), `build_static_system_prefix(persona, lang)` giữ byte-for-byte cache stability, `resolve_cache_key(kb_version, persona_version, lang)`. |
| **Decision Router & Tiered Routing + Retry** | `0cb8495`, `94bc388`, `640bc28` | Port `app/decision/{types,heuristic,jev_adapter,router}.py` (không dùng Cloudflare Workers AI `clef-adapter` theo invariant D-01/zero-CF; `workers-ai-clef` nếu được truyền vào sẽ fail-open an toàn về `heuristic` hoặc từ chối rõ ở UI). Bổ sung `tier`, `cache_eligible`, `cost_input_per_1m`, `cost_output_per_1m`, tier-aware ordering và transient retry trong `app/llm/fallback_router.py`. |
| **Lead Memory & Golden Q&A Flywheel** | `0cb8495` | Port đầy đủ: `app/conversations/lead_memory.py` (chạy nền qua FastAPI `BackgroundTasks` thay `ctx.waitUntil`), `app/rag/golden_qa.py` (CRUD + vector namespace `golden_qa` trên `SQLiteNumpyVectorStore` sẵn có + gating `golden_qa_count > 0`). |
| **Handoff Guard & Lead Owner Alert** | `564b1a4`, `cde6aa7` | Port đầy đủ: `app/agent/handoff_guard.py` (tự tạo phiếu khi bot khẳng định đã gửi hoặc khách để lại SĐT / `ready_to_buy`; KHÔNG tạo nhầm khi bot chỉ mới đề nghị gửi), `send_lead_alert` + `notify_lead_once` (dedup 1 giờ qua KVStore) trong `app/notify/email.py`. |
| **Release Manifest Fallback** | `76c9b87` | Port đầy đủ vào `app/tools/get_latest_release.py`: khi manifest lỗi HTTP/JSON/network, trả `LAST_KNOWN_RELEASE` (`v1.2.2`, `2026-12-18`, `stale=True`) kèm ghi chú không kể lỗi hệ thống cho khách. |
| **Streaming SSE & Widget Clickable Links** | `0cb8495`, `76c9b87`, `cde6aa7` | Bổ sung `stream()` trong `FallbackRouter`, `run_support_agent_stream()` trong `app/agent/loop.py`, `POST /api/chat?stream=1` (`StreamingResponse` `text/event-stream`). Đồng bộ `dist/widget.js` (34.6 KB, đã hỗ trợ SSE + clickable links) và `kb/*.md` qua `scripts/sync_assets_from_cf.py` (giữ D-05: zero Node.js trong Docker). |
| **Admin API (+9 endpoints) & Admin UI** | `0cb8495` | Thêm 9 Admin endpoints (`persona`, `decision-router`, `golden-qa`) và nâng cấp `app/admin/ui.py` (Tab **Persona & Sales**, cấu hình + Live Test Decision Router ở Tab 1, nút **"Dạy Bot / Lưu câu mẫu"** ở Tab 3 Conversations). |
| **Customer Packaging (CF-only)** | `1045643` | Bỏ qua các script Wrangler/Cloudflare (`setup.ps1`, `wrangler.toml.template`, `build-package.mjs`). Thay bằng cập nhật `.env.example`, `README.md`, `docs/SELF-HOST-GUIDE-VI.md` cho bản Docker. |

---

## 2. Quyết định kiến trúc & Bất biến (Invariants)

1. **Zero Cloudflare Dependency (D-01):** Không có `workers-ai-clef` thực thi thật; Decision Router hỗ trợ `heuristic` (mặc định 0đ/0ms trong `cost-saver` và fallback cuối) và `typesafe-jev` (`jev-1.16.0` qua TypeSafe API hoặc `typesafe/jev-1.16` qua OpenRouter `/api/v1/decisions`, strict 650ms timeout).
2. **Migration Numbering:** Dùng `migrations/0005_sales_quality.sql` (vì Docker đã có `0004_docker_kv_and_vectors.sql`). Phải tương thích chạy lại/upgrade trên DB đã có sẵn dữ liệu.
3. **Zero Node.js in Docker (D-05):** Đồng bộ `static/widget.js` và `kb/*.md` từ `../local-mcp-support-agent` bằng `scripts/sync_assets_from_cf.py`.
4. **Backward Compatibility (`cost-saver` default):** Mọi tính năng `sales-pro` mặc định tắt (`mode: "cost-saver"`) cho đến khi Admin bật trong `/admin`. Không làm gãy 104 tests hiện có.
5. **100% Test Parity (D-03):** Port đủ 7 test files mới + cập nhật 2 test files hiện có + copy `tests/eval-sales-vi.json`.
6. **Dirty-Tree & Git Safety:** Working tree `local-mcp-support-agent-docker` đang sạch (`4556d29`). Không tự `git commit` trừ khi được yêu cầu.

---

## 3. Kế hoạch triển khai 6 Phases

### Phase 1 — Schema (`0005`), Assets Sync, Vietnamese RAG & Anti-Poisoning Cache
- **Files to create:**
  - `migrations/0005_sales_quality.sql` — Thêm `title_folded`/`content_folded` vào `kb_chunks` & rebuild `kb_chunks_fts` + triggers; thêm `lead_state_json`/`sales_stage` vào `conversations`; thêm `decision_json`/`tier_used`/`est_cost_usd` vào `conversation_messages`; tạo bảng `golden_qa` + index `idx_golden_qa_lang_enabled`.
  - `app/rag/vietnamese.py` — `fold_vietnamese()` (`NFD` + `đ/Đ -> d`), slang normalizer (`ko`, `dc`, `bn`, `ib`, `bh`, `sp`, `hd`, `ck`, `cty`, ...), stopwords tiếng Việt có dấu + không dấu, bảo toàn danh từ tiếng Việt có dấu trong FTS5 (`94bc388`), và zero-cost contextual multi-turn query expander.
  - `tests/test_vietnamese_rag.py` — Port 1-1 từ `test/vietnamese-rag.test.ts`.
- **Files to modify:**
  - `app/rag/retriever.py` — Dùng `app/rag/vietnamese.py` trong `build_fts_query` và truy vấn cột `title_folded`/`content_folded`.
  - `app/rag/kb_admin.py`, `app/rag/gdrive_sync.py`, `scripts/ingest_kb.py` — Ghi `title_folded` và `content_folded` khi upsert chunks.
  - `app/cache/exact_cache.py`, `app/cache/semantic_cache.py` — Thêm hàm purge/delete theo key/entry khi nhận feedback `down`.
  - `app/conversations/store.py`, `app/routes/public.py` — Purge L0/L1 cache entry tương ứng khi `POST /api/chat/feedback` nhận rating `down`; hỗ trợ lưu thêm `decision_json`, `tier_used`, `est_cost_usd`, `lead_state_json`, `sales_stage`.
  - Chạy `uv run python scripts/sync_assets_from_cf.py` để đồng bộ `static/widget.js` và `kb/{00-product-truth,04-faq-vi,05-faq-en}.md`.
- **Verify Gate 1:**
  - `uv run ruff check app tests scripts`
  - `uv run pytest tests/test_vietnamese_rag.py tests/test_chunker_and_rrf.py tests/test_cache_layers.py -q`

### Phase 2 — Product Truth, Persona Studio & Prompt Cache Stability
- **Files to create:**
  - `app/agent/product_facts.py` — Port `FILE_APPROVAL_RULE_VI/EN`, `LAST_KNOWN_RELEASE`, `is_local_mcp_brand()`, `build_vietnamese_product_facts()`.
  - `app/persona/__init__.py`, `app/persona/types.py` — Pydantic v2 schemas (`AgentPersonaInput`, `AgentPersonaConfig`, `GoldenDialogue`, `DEFAULT_LOCAL_MCP_PERSONA_INPUT`, `DEFAULT_ENTERPRISE_SALES_PRESET`).
  - `app/persona/store.py` — Đọc/ghi `agent_persona_v1` trong SQLite `kb_meta`, in-memory cache + `persona_version` (SHA-256 short hash).
  - `tests/test_product_facts.py`, `tests/test_persona.py` — Port 1-1 từ `test/product-facts.test.ts` & `test/persona.test.ts`.
- **Files to modify:**
  - `app/agent/prompt.py` — Cập nhật `build_static_system_prefix(persona, lang)` (tiếng Việt 100% tự nhiên + bảng sự thật `sales-pro` + `golden_dialogues` + `banned_phrases` + `strict_guardrails`), thêm `<sales_guidance>`, `<customer_memory>`, `<golden_examples>` vào `build_dynamic_user_turn()`.
  - `app/tools/build_handoff_card.py` — Đọc thông tin liên hệ & template handoff từ `AgentPersonaConfig` (fallback về constants mặc định).
  - `app/tools/get_latest_release.py` — Trả `LAST_KNOWN_RELEASE` (`stale=True`, ẩn lỗi kỹ thuật) khi manifest lỗi HTTP/JSON/network.
  - `app/llm/factory.py` — `resolve_cache_key(kb_version, persona_version, lang)`.
  - `tests/test_prompt_cache_stability.py` — Cập nhật test byte-stability với `persona`.
- **Verify Gate 2:**
  - `uv run ruff check app tests`
  - `uv run pytest tests/test_product_facts.py tests/test_persona.py tests/test_prompt_cache_stability.py -q`

### Phase 3 — Decision Router (`heuristic` / `typesafe-jev`), Tiered Routing & Transient Retry
- **Files to create:**
  - `app/decision/__init__.py`
  - `app/decision/types.py` — Pydantic models (`DecisionOutcome`, `DecisionInput`, `DecisionConfig`, `resolve_effective_route_tier()`, thresholds `closer_threshold=0.35`, `needs_human_threshold=0.65`).
  - `app/decision/heuristic.py` — Bộ phân loại 0đ/0ms cho `cost-saver` và fallback cuối.
  - `app/decision/jev_adapter.py` — Async `httpx` adapter cho TypeSafe Jev (`jev-1.16.0` / OpenRouter `typesafe/jev-1.16`), strict 650ms timeout, lấy API key từ Secret Vault / env.
  - `app/decision/router.py` — Code guards (bypass khi L0 hit / có ảnh / tin nhắn ngắn), fail-open orchestration, đọc/ghi config `decision_router_v1` trong `kb_meta`.
  - `tests/test_decision_router.py` — Port 1-1 từ `test/decision-router.test.ts` (bỏ case Workers AI binding, thay bằng verify fail-open về `heuristic`).
- **Files to modify:**
  - `app/config.py`, `app/llm/routing_types.py`, `app/llm/secret_vault.py` — Thêm `TYPESAFE_API_KEY`, `OPENROUTER_API_KEY` vào `RawEnvSettings`, `AppConfig.fallback_api_keys`, `ALLOWED_API_KEY_ENVS`; thêm `tier`, `cache_eligible`, `cost_input_per_1m`, `cost_output_per_1m` vào `ModelRouteConfig` & `RoutingMeta`.
  - `app/llm/fallback_router.py` — Tier-aware route ordering (`fast` / `closer` / `any`), transient retry (429/5xx/timeout ngắn), và `async def stream(req)` phát `LLMStreamChunk` có fallback qua route kế tiếp trước khi có token đầu tiên.
- **Verify Gate 3:**
  - `uv run ruff check app tests`
  - `uv run pytest tests/test_decision_router.py tests/test_model_fallback.py tests/test_llm_adapters.py -q`

### Phase 4 — Lead Memory, Golden Q&A Flywheel, Handoff Guard & Owner Lead Alert
- **Files to create:**
  - `app/conversations/lead_memory.py` — Trích xuất/cập nhật `lead_state_json` bất đồng bộ (gọi qua `BackgroundTasks`).
  - `app/rag/golden_qa.py` — CRUD bảng `golden_qa`, upsert/delete vector trong namespace `golden_qa` của `SQLiteNumpyVectorStore`, cập nhật `golden_qa_count` trong `kb_meta`, và `search_golden_qa()` tái sử dụng `query_vector` (gating `golden_qa_count == 0` -> 0 vector queries).
  - `app/agent/handoff_guard.py` — Port `contains_phone_number()`, `promises_handoff()` (phân biệt lời hứa vs lời đề nghị `is_offer_vi`), `resolve_missing_handoff()`.
  - `tests/test_golden_qa_and_memory.py`, `tests/test_lead_handoff.py` — Port 1-1 từ `test/golden-qa-and-memory.test.ts` & `test/lead-handoff.test.ts`.
- **Files to modify:**
  - `app/notify/email.py` — Tách `deliver_to_admin()`, bổ sung `LeadAlert`, `send_lead_alert()`, và `notify_lead_once()` (dedup 3600s qua `KVStore`, `force=True` khi khách để lại SĐT).
  - `app/agent/loop.py` — Tích hợp toàn diện:
    1. Chạy song song `asyncio.gather(decision_router.decide(...), embeddings.embed_one(...))`.
    2. Bơm `<golden_examples>` (chỉ khi `golden_qa_count > 0`) và `<customer_memory>`.
    3. Áp dụng `handoff_guard.resolve_missing_handoff()` sau khi model trả lời -> tự tạo phiếu + trigger `notify_lead_once()` qua background task.
    4. Anti-poisoning cache guards (`not fallback_used`, `route.cache_eligible`, `decision.cache_safe`, `handoff_card is None`).
    5. Tính `est_cost_usd` chính xác theo route & lưu `decision_json`, `tier_used`, `est_cost_usd`.
    6. Bổ sung `run_support_agent_stream()` phát các sự kiện SSE (`status` -> `delta` -> `done`).
  - `tests/test_agent_loop.py` — Cập nhật theo các hành vi mới.
- **Verify Gate 4:**
  - `uv run ruff check app tests`
  - `uv run pytest tests/test_golden_qa_and_memory.py tests/test_lead_handoff.py tests/test_agent_loop.py -q`

### Phase 5 — FastAPI Routes (+9 Admin APIs, SSE `/api/chat?stream=1`) & Admin Console UI
- **Files to create:**
  - `app/routes/admin_sales.py` — 9 Admin endpoints (auth Bearer `ADMIN_API_KEY`):
    - `GET /api/admin/persona`, `PUT /api/admin/persona`
    - `GET /api/admin/decision-router`, `PUT /api/admin/decision-router`, `POST /api/admin/decision-router/test`
    - `GET /api/admin/golden-qa`, `POST /api/admin/golden-qa`, `PUT /api/admin/golden-qa/{id}`, `DELETE /api/admin/golden-qa/{id}`
  - `tests/test_streaming_sse.py` — Port 1-1 từ `test/streaming-sse.test.ts`.
  - `tests/eval-sales-vi.json` — Copy dataset 25 kịch bản tư vấn tiếng Việt từ `test/eval-sales-vi.json`.
- **Files to modify:**
  - `app/routes/public.py` — Hỗ trợ `POST /api/chat?stream=1` (`StreamingResponse`, `media_type="text/event-stream"`, giữ nguyên JSON mặc định); chạy `update_lead_state()` & `notify_lead_once()` trong FastAPI `BackgroundTasks`; purge cache khi feedback `down`.
  - `app/main.py` — Mount `admin_sales` router; đảm bảo `migrations/0005_sales_quality.sql` được áp dụng khi boot.
  - `app/admin/ui.py` — Nâng cấp Admin UI đạt 100% parity với `src/admin/ui.ts`:
    - Tab 1 (Model & Routing): Thêm phần cấu hình Decision Router (`heuristic` / `typesafe-jev`) + Live Test Decision + hiển thị trường `tier`/`cacheEligible`/`cost` của route.
    - Tab 3 (Conversations): Hiển thị `sales_stage`, `lead_state`, `tier_used`, `est_cost_usd` + nút **"Dạy Bot / Lưu câu mẫu"** tạo Golden Q&A 1-click.
    - Tab 4 mới (**Persona & Sales**): Chỉnh sửa `mode` (`cost-saver` / `sales-pro`), `brandName`, `viRegister`, `salesPlaybook`, `contacts`, `goldenDialogues`, `strictGuardrails` + quản lý danh sách Golden Q&A.
- **Verify Gate 5:**
  - `uv run ruff check app tests scripts`
  - `uv run ruff format --check app tests scripts`
  - `uv run pytest -q` (100% pass toàn bộ test cũ + 7 file test mới)

### Phase 6 — Docs, `.env.example` & Real Docker Container E2E Verification
- **Files to modify:**
  - `.env.example` — Thêm `TYPESAFE_API_KEY`, `OPENROUTER_API_KEY`.
  - `README.md`, `docs/SELF-HOST-GUIDE-VI.md` — Bổ sung hướng dẫn chế độ `sales-pro`, Persona Studio, Golden Q&A, Decision Router, và quy trình nâng cấp DB + reindex KB (`ingest_kb.py` / `POST /api/admin/kb/reindex`) để điền `title_folded`/`content_folded`.
- **Verify Gate 6 (End-to-End Docker Audit):**
  - `docker build -t local-mcp-support-agent-docker:test .` (thành công, non-root `appuser`, zero Node.js).
  - Chạy container tạm với volume sạch -> verify:
    1. `GET /api/health` -> `200 OK`
    2. `GET /admin` -> `200 OK` (đủ các tab mới)
    3. `GET /widget.js` -> `200 OK` (khớp bản mới có SSE + clickable links)
    4. `GET /api/admin/persona`, `GET /api/admin/decision-router`, `GET /api/admin/golden-qa` -> `401` khi thiếu key, `200` khi có Bearer key
    5. Chạy `ingest_kb.py` với local ONNX -> verify `kb_chunks.title_folded` được điền và FTS5 query tiếng Việt không dấu trả đúng kết quả
    6. `POST /api/chat?stream=1` -> trả đúng SSE framing (`event: status`, `event: delta`, `event: done`)
  - Dọn sạch container tạm sau khi verify.

---

## 4. Chiến lược thực thi đề xuất (Delegate Orchestration)

Do phạm vi trải rộng trên ~25 files (tạo mới + chỉnh sửa) và cần chạy test/ruff/Docker build dài, đề xuất thực thi bằng **Track 2 (`delegate(runtime="auto")`)** theo trình tự tuần tự có kiểm soát để tránh xung đột file:
- **Wave 1 (Sequential):** Phase 1 + Phase 2 (Schema `0005`, `vietnamese.py`, `product_facts.py`, `persona/`, `prompt.py`, `sync_assets_from_cf.py`).
- **Wave 2 (Sequential):** Phase 3 + Phase 4 (`decision/`, `fallback_router.py`, `lead_memory.py`, `golden_qa.py`, `handoff_guard.py`, `email.py`, `agent/loop.py`).
- **Wave 3 (Sequential):** Phase 5 + Phase 6 (`routes/admin_sales.py`, `routes/public.py`, `admin/ui.py`, `tests/test_streaming_sse.py`, docs, full `pytest` + `ruff` + `docker build` & live container smoke test).

---

## 5. Checkpoint Log

- `[2026-12-22]` Audited `local-mcp-support-agent` diff `1cffaf0..f75ce2b` (15 commits) and mapped full upgrade plan to `local-mcp-support-agent-docker`.
- `[2026-12-22]` Completed Phases 1–5 (`ruff` + `ruff format` + `159 passed` in `pytest`).
- `[2026-12-22]` Completed Phase 6: updated `.env.example`, `README.md`, `docs/SELF-HOST-GUIDE-VI.md`, and `.agent/STATE.md`. Verified `uv run ruff check app tests scripts` (0 errors), `uv run ruff format --check app tests scripts` (92 files formatted), `uv run pytest -q` (159 passed), `docker build -t local-mcp-support-agent-docker:test .` (`789MB`, non-root `appuser`, zero Node.js), and live container E2E smoke test (`/api/health`, `/admin`, `/widget.js` SHA-256 match, `/api/admin/{persona,decision-router,golden-qa}` 401/200, `ingest_kb.py` 6 files / 22 chunks / `title_folded` 22/22 + accentless FTS5 `'cai dat'` 3 matches, `POST /api/chat?stream=1` SSE `status`/`delta`/`done`). Cleaned up temporary container and volume.
