# Sales-Quality Upgrade Prompts (Phase 1–6) — `local-mcp-support-agent-docker`

Bộ 6 prompt tuần tự (mỗi prompt 1 phase) để chạy trên coding agent (Claude Code / Cursor / Codex / Antigravity). Mỗi prompt có **Reference files**, **Implementation scope**, và **Mandatory Verification Gate** (phải pass exit 0 trước khi sang phase kế tiếp).

---

## Prompt 1 — Phase 1: Migration `0005`, Assets Sync, Vietnamese RAG & Anti-Poisoning Cache

```text
You are upgrading `/home/khangnt/project/local-mcp-support-agent-docker` to match `/home/khangnt/project/local-mcp-support-agent` (`1cffaf0..f75ce2b`).

HARD RULES:
- NEVER modify anything inside `/home/khangnt/project/local-mcp-support-agent` (strictly read-only reference).
- First read `docs/SALES-QUALITY-DOCKER-PLAN.md` in the target repo.
- Use `uv` for Python 3.12 commands. Zero Cloudflare dependencies.
- Do NOT `git commit`.

Read these reference files before coding:
- `migrations/0004_sales_quality.sql`
- `src/rag/vietnamese.ts`, `src/rag/retriever.ts`, `src/rag/kb-admin.ts`, `src/rag/gdrive-sync.ts`, `scripts/ingest-kb.mjs`
- `src/cache/exact-cache.ts`, `src/cache/semantic-cache.ts`
- `src/conversations/store.ts` (feedback + new columns `lead_state_json`, `sales_stage`, `decision_json`, `tier_used`, `est_cost_usd`)
- `test/vietnamese-rag.test.ts`

TASK — Execute Phase 1:
1. Create `migrations/0005_sales_quality.sql` (mirroring reference `0004_sales_quality.sql` since Docker already has `0004_docker_kv_and_vectors.sql`):
   - Add `title_folded` and `content_folded` to `kb_chunks`, rebuild `kb_chunks_fts` + triggers (`kb_chunks_ai/ad/au`) + `INSERT INTO kb_chunks_fts(kb_chunks_fts) VALUES('rebuild');`.
   - Add `lead_state_json`, `sales_stage` to `conversations`.
   - Add `decision_json`, `tier_used`, `est_cost_usd` to `conversation_messages`.
   - Create `golden_qa` table + `idx_golden_qa_lang_enabled` index.
2. Sync updated static widget (`dist/widget.js` with SSE + clickable links) and `kb/*.md`:
   - Run `uv run python scripts/sync_assets_from_cf.py`.
3. Create `app/rag/vietnamese.py` mirroring `src/rag/vietnamese.ts` (including commit `94bc388`: `fold_vietnamese` with NFD + `đ/Đ -> d`, Vietnamese chat slang expansion, accented + folded stopwords, preserving accented Vietnamese nouns in FTS5 queries, and zero-cost contextual multi-turn query expansion).
4. Update `app/rag/retriever.py`, `app/rag/kb_admin.py`, `app/rag/gdrive_sync.py`, and `scripts/ingest_kb.py` to populate `title_folded` / `content_folded` on chunk upsert and use `app/rag/vietnamese.py` for FTS5 queries.
5. Update `app/cache/exact_cache.py`, `app/cache/semantic_cache.py`, `app/conversations/store.py`, and `app/routes/public.py`:
   - Add cache purge helpers for L0 (`KVStore`) and L1 (`semantic_cache_entries` + `semcache` vector namespace).
   - Auto-purge matching L0/L1 cache entries when `POST /api/chat/feedback` receives a `down` rating.
   - Support persisting `decision_json`, `tier_used`, `est_cost_usd`, `lead_state_json`, `sales_stage` in `app/conversations/store.py`.
6. Create `tests/test_vietnamese_rag.py` porting all cases 1-to-1 from `test/vietnamese-rag.test.ts`.

VERIFICATION GATE (must all exit 0 before finishing):
- `uv run ruff check app tests scripts`
- `uv run pytest -v tests/test_vietnamese_rag.py tests/test_chunker_and_rrf.py tests/test_cache_layers.py`
- `uv run pytest -q` (all existing 104+ tests must remain green)
Report exact test counts and files changed.
```

---

## Prompt 2 — Phase 2: Product Truth Table, Persona Studio, Prompt Cache Stability & Release Fallback

```text
Continue upgrading `/home/khangnt/project/local-mcp-support-agent-docker` (Phase 2 of `docs/SALES-QUALITY-DOCKER-PLAN.md`).

HARD RULES:
- NEVER modify `/home/khangnt/project/local-mcp-support-agent` (read-only reference).
- Zero Cloudflare dependencies. Do NOT `git commit`.

Read these reference files before coding:
- `src/agent/product-facts.ts`, `src/agent/prompt.ts`
- `src/persona/types.ts`, `src/persona/store.ts`
- `src/tools/build-handoff-card.ts`, `src/tools/get-latest-release.ts`
- `src/llm/factory.ts` (`resolveCacheKey`)
- `test/product-facts.test.ts`, `test/persona.test.ts`, `test/prompt-cache-stability.test.ts`

TASK — Execute Phase 2:
1. Create `app/agent/product_facts.py` mirroring `src/agent/product-facts.ts`:
   - `FILE_APPROVAL_RULE_VI`, `FILE_APPROVAL_RULE_EN` (file edit/delete & terminal approval rule, forbidding "an toàn tuyệt đối" / "absolutely safe").
   - `LAST_KNOWN_RELEASE` (`version="1.2.2"`, `published_at="2026-12-18"`).
   - `is_local_mcp_brand()` and `build_vietnamese_product_facts(contacts)`.
2. Create `app/persona/__init__.py`, `app/persona/types.py`, `app/persona/store.py`:
   - Pydantic v2 schemas (`AgentPersonaInput`, `AgentPersonaConfig`, `GoldenDialogue`, `DEFAULT_LOCAL_MCP_PERSONA_INPUT`, `DEFAULT_ENTERPRISE_SALES_PRESET`).
   - Store `agent_persona_v1` in SQLite `kb_meta` with in-process cache + deterministic SHA-256 short `version` hash.
3. Update `app/agent/prompt.py`:
   - Implement `build_static_system_prefix(persona, lang)` preserving byte-for-byte determinism (zero timestamps/sessionIds), natural Vietnamese sales-pro prompt + product truth table + `golden_dialogues` + `banned_phrases` + `strict_guardrails`.
   - Extend `build_dynamic_user_turn()` to accept optional `<sales_guidance>`, `<customer_memory>`, and `<golden_examples>` blocks while preserving `<knowledge_context>` closing-tag neutralization.
4. Update `app/tools/build_handoff_card.py` to read contacts & handoff templates from `AgentPersonaConfig` (with default fallback).
5. Update `app/tools/get_latest_release.py` to return `LAST_KNOWN_RELEASE` (`ok=True`, `stale=True`, hiding internal HTTP/JSON/network errors from the LLM) when the manifest fetch fails.
6. Update `app/llm/factory.py` with `resolve_cache_key(kb_version, persona_version, lang)`.
7. Port 1-to-1 tests:
   - `tests/test_product_facts.py` (mirroring `test/product-facts.test.ts`)
   - `tests/test_persona.py` (mirroring `test/persona.test.ts` — keep route tests ready or mark/wire cleanly once Phase 5 adds `/api/admin/persona`, or implement only store/schema/prompt assertions now and add HTTP route assertions in Phase 5)
   - Update `tests/test_prompt_cache_stability.py` to match `test/prompt-cache-stability.test.ts`.

VERIFICATION GATE (must all exit 0 before finishing):
- `uv run ruff check app tests`
- `uv run pytest -v tests/test_product_facts.py tests/test_persona.py tests/test_prompt_cache_stability.py`
- `uv run pytest -q`
Report exact test counts and files changed.
```

---

## Prompt 3 — Phase 3: Decision Router (`heuristic` / `typesafe-jev`), Tiered Routing & Transient Retry

```text
Continue upgrading `/home/khangnt/project/local-mcp-support-agent-docker` (Phase 3 of `docs/SALES-QUALITY-DOCKER-PLAN.md`).

HARD RULES:
- NEVER modify `/home/khangnt/project/local-mcp-support-agent` (read-only reference).
- Zero Cloudflare dependencies: do NOT add Workers AI (`env.AI`) or `clef-adapter`. Decision Router supports `heuristic` (default in `cost-saver` and final fallback) and `typesafe-jev` (TypeSafe API / OpenRouter). If a stored/incoming config specifies `workers-ai-clef`, fail-open cleanly to `heuristic`.
- Do NOT `git commit`.

Read these reference files before coding:
- `src/decision/types.ts`, `src/decision/heuristic.ts`, `src/decision/jev-adapter.ts`, `src/decision/router.ts`
- `src/llm/routing-types.ts`, `src/llm/fallback-router.ts`, `src/config.ts`
- `test/decision-router.test.ts`

TASK — Execute Phase 3:
1. Update `app/config.py`, `app/llm/routing_types.py`, `app/llm/secret_vault.py`:
   - Add `TYPESAFE_API_KEY` and `OPENROUTER_API_KEY` to `RawEnvSettings`, `AppConfig.fallback_api_keys`, and `ALLOWED_API_KEY_ENVS`.
   - Add `tier: Literal["fast", "closer", "any"] | None`, `cache_eligible: bool | None`, `cost_input_per_1m: float | None`, `cost_output_per_1m: float | None` to `ModelRouteConfig` and `RoutingMeta`.
2. Create `app/decision/__init__.py`, `app/decision/types.py`, `app/decision/heuristic.py`, `app/decision/jev_adapter.py`, `app/decision/router.py`:
   - Mirror `DecisionOutcome`, `DecisionInput`, `DecisionConfig`, `resolve_effective_route_tier()` (`closer_threshold=0.35`, `needs_human_threshold=0.65`).
   - `heuristic.py`: 0-cost/0ms classifier for `cost-saver` and fail-open fallback.
   - `jev_adapter.py`: async `httpx` client for TypeSafe Jev (`jev-1.16.0`) and OpenRouter (`typesafe/jev-1.16` `/api/v1/decisions`), strict `timeout_ms` (default 650ms), reading API key from Secret Vault / env.
   - `router.py`: bypass guards (L0 hit, `has_images`, short trivial messages, `cost-saver` mode), fail-open orchestration on timeout/429/5xx, config persistence in SQLite `kb_meta` (`decision_router_v1`).
3. Update `app/llm/fallback_router.py`:
   - Add tier-aware candidate route ordering (`preferred_tier="fast" | "closer"`).
   - Add bounded transient retry (429/5xx/network timeout) matching commit `94bc388`.
   - Add `async def stream(req)` yielding `LLMStreamChunk` using existing `adapter.stream(req)` on `GeminiAdapter` & `OpenAICompatibleAdapter` (with route fallback before first emitted token, and fallback to `complete()` if an adapter lacks `stream()`).
4. Create `tests/test_decision_router.py` mirroring `test/decision-router.test.ts` (adapting CF Clef tests to verify Docker's fail-open to `heuristic`, and verifying parallel execution, 650ms timeout fail-open, 429/500 failover, escalation threshold 0.35, bypass guards, tier-aware ordering, transient retry, and per-route `estimate_cost_usd`).

VERIFICATION GATE (must all exit 0 before finishing):
- `uv run ruff check app tests`
- `uv run pytest -v tests/test_decision_router.py tests/test_model_fallback.py tests/test_llm_adapters.py`
- `uv run pytest -q`
Report exact test counts and files changed.
```

---

## Prompt 4 — Phase 4: Lead Memory, Golden Q&A Flywheel, Handoff Guard, Lead Alert & Agent Loop

```text
Continue upgrading `/home/khangnt/project/local-mcp-support-agent-docker` (Phase 4 of `docs/SALES-QUALITY-DOCKER-PLAN.md`).

HARD RULES:
- NEVER modify `/home/khangnt/project/local-mcp-support-agent` (read-only reference).
- Zero Cloudflare dependencies: use `SQLiteNumpyVectorStore` namespace `"golden_qa"`, `KVStore` for lead alert dedup, and return/schedule background callbacks (for FastAPI `BackgroundTasks`) instead of `ctx.waitUntil()`.
- Do NOT `git commit`.

Read these reference files before coding:
- `src/conversations/lead-memory.ts`
- `src/rag/golden-qa.ts`
- `src/agent/handoff-guard.ts`
- `src/notify/email.ts`
- `src/agent/loop.ts`
- `test/golden-qa-and-memory.test.ts`, `test/lead-handoff.test.ts`, `test/agent-loop.test.ts`

TASK — Execute Phase 4:
1. Create `app/conversations/lead_memory.py` mirroring `src/conversations/lead-memory.ts` (extract/merge `lead_state_json` & `sales_stage`, render `<customer_memory>` summary, safe async update helper).
2. Create `app/rag/golden_qa.py` mirroring `src/rag/golden-qa.ts`:
   - CRUD on `golden_qa` table.
   - Upsert/delete vectors in `VectorStore` namespace `"golden_qa"`.
   - Maintain `golden_qa_count` in `kb_meta`; `search_golden_qa()` MUST short-circuit with **0 vector store calls** when `golden_qa_count == 0`, and reuse precomputed `query_vector` when `> 0`.
3. Create `app/agent/handoff_guard.py` mirroring `src/agent/handoff-guard.ts`:
   - `contains_phone_number()` (excluding shop's official Zalo number).
   - `promises_handoff()` (distinguishing actual promise vs polite offer via `is_offer_vi`).
   - `resolve_missing_handoff()` returning `buy_pro | setup_service | troubleshooting_escalation | general_contact | None`.
4. Update `app/notify/email.py` mirroring `src/notify/email.ts`:
   - Refactor shared `deliver_to_admin()` supporting `conversation.flagged` and `lead.created`.
   - Add `LeadAlert`, `send_lead_alert()`, and `notify_lead_once()` (1-hour dedup key `lead_alert:{session_id}:{intent}` in `KVStore`, `force=True` when user left a phone number).
5. Update `app/agent/loop.py` mirroring `src/agent/loop.ts`:
   - Run `asyncio.gather(decision_router.decide(...), embeddings.embed_one(...))` in parallel.
   - Inject `<golden_examples>` (gated on `golden_qa_count > 0`), `<customer_memory>`, and `<sales_guidance>`.
   - Apply `resolve_missing_handoff()` after model synthesis -> auto-build `handoff_card` if missing + trigger `notify_lead_once()` via background callback.
   - Enforce Anti-Poisoning Cache guards (`not fallback_used`, `route.cache_eligible is not False`, `decision.cache_safe`, `handoff_card is None`).
   - Compute accurate `est_cost_usd` from route pricing and return `decision`, `tier_used`, `est_cost_usd`, and lead-memory update hook.
   - Add `run_support_agent_stream()` emitting SSE events (`status`, `delta`, `done`) for final synthesis.
6. Port 1-to-1 tests:
   - `tests/test_golden_qa_and_memory.py` (mirroring `test/golden-qa-and-memory.test.ts`)
   - `tests/test_lead_handoff.py` (mirroring `test/lead-handoff.test.ts`)
   - Update `tests/test_agent_loop.py` (mirroring `test/agent-loop.test.ts`).

VERIFICATION GATE (must all exit 0 before finishing):
- `uv run ruff check app tests`
- `uv run pytest -v tests/test_golden_qa_and_memory.py tests/test_lead_handoff.py tests/test_agent_loop.py`
- `uv run pytest -q`
Report exact test counts and files changed.
```

---

## Prompt 5 — Phase 5: FastAPI Routes (+9 Admin APIs, SSE `/api/chat?stream=1`) & Admin Console UI

```text
Continue upgrading `/home/khangnt/project/local-mcp-support-agent-docker` (Phase 5 of `docs/SALES-QUALITY-DOCKER-PLAN.md`).

HARD RULES:
- NEVER modify `/home/khangnt/project/local-mcp-support-agent` (read-only reference).
- Keep all existing 35 endpoints 100% backward compatible (including `POST /api/chat` returning JSON by default).
- Zero Cloudflare dependencies. Do NOT `git commit`.

Read these reference files before coding:
- `src/index.ts` (lines around `/api/chat`, `/api/chat/feedback`, `/api/admin/persona`, `/api/admin/decision-router`, `/api/admin/golden-qa`)
- `src/admin/ui.ts` (Tab 1 Decision Router + route tier/cost fields, Tab 3 Conversations lead/tier/cost + "Dạy Bot / Lưu câu mẫu" button, Tab 4 Persona & Sales + Golden Q&A manager)
- `test/streaming-sse.test.ts`, `test/eval-sales-vi.json`

TASK — Execute Phase 5:
1. Create `app/routes/admin_sales.py` implementing all 9 new Admin endpoints (protected by existing `ADMIN_API_KEY` Bearer auth):
   - `GET /api/admin/persona`, `PUT /api/admin/persona`
   - `GET /api/admin/decision-router`, `PUT /api/admin/decision-router`, `POST /api/admin/decision-router/test`
   - `GET /api/admin/golden-qa`, `POST /api/admin/golden-qa`, `PUT /api/admin/golden-qa/{id}`, `DELETE /api/admin/golden-qa/{id}`
2. Update `app/routes/public.py`:
   - Support `POST /api/chat?stream=1` returning FastAPI `StreamingResponse` (`media_type="text/event-stream"`, headers `Cache-Control: no-cache`, `X-Accel-Buffering: no`) emitting `event: status`, `event: delta`, `event: done`. Keep JSON response when `stream` is absent/0.
   - Schedule `update_lead_state()` and `notify_lead_once()` via FastAPI `BackgroundTasks`.
3. Mount `admin_sales` router in `app/main.py`.
4. Upgrade `app/admin/ui.py` to match `src/admin/ui.ts` (adapted for Docker: Decision Router provider options `heuristic` and `typesafe-jev`, no Cloudflare Workers AI Clef option):
   - Tab 1 (Model & Routing): Decision Router settings + Live Test Decision panel + route `tier`/`cacheEligible`/`costInputPer1M`/`costOutputPer1M` fields.
   - Tab 3 (Conversations): Display `sales_stage`, `lead_state`, `tier_used`, `est_cost_usd` + 1-click **"Dạy Bot / Lưu câu mẫu"** action calling `POST /api/admin/golden-qa`.
   - Tab 4 (**Persona & Sales**): Mode toggle (`cost-saver` / `sales-pro`), brand/register/playbook/contacts/golden dialogues/guardrails editor + Golden Q&A CRUD table.
5. Copy `test/eval-sales-vi.json` -> `tests/eval-sales-vi.json`.
6. Create `tests/test_streaming_sse.py` mirroring `test/streaming-sse.test.ts`, and ensure all HTTP route tests for `/api/admin/persona`, `/api/admin/decision-router`, and `/api/admin/golden-qa` (including `401` without Bearer token) are covered in `tests/test_persona.py`, `tests/test_decision_router.py`, and `tests/test_golden_qa_and_memory.py`.

VERIFICATION GATE (must all exit 0 before finishing):
- `uv run ruff check app tests scripts`
- `uv run ruff format --check app tests scripts`
- `uv run pytest -v tests/test_streaming_sse.py`
- `uv run pytest -q` (100% pass across all old + new test suites)
Report total test count and files changed.
```

---

## Prompt 6 — Phase 6: Docs, `.env.example` & Real Docker Container E2E Verification

```text
Finish upgrading `/home/khangnt/project/local-mcp-support-agent-docker` (Phase 6 of `docs/SALES-QUALITY-DOCKER-PLAN.md`).

HARD RULES:
- NEVER modify `/home/khangnt/project/local-mcp-support-agent` (read-only reference).
- Do NOT `git commit`.

TASK — Execute Phase 6:
1. Update `.env.example`:
   - Add `TYPESAFE_API_KEY=` and `OPENROUTER_API_KEY=` with clear comments for the optional `typesafe-jev` Decision Router.
2. Update `README.md` and `docs/SELF-HOST-GUIDE-VI.md`:
   - Document `sales-pro` vs `cost-saver` mode, Persona Studio, Decision Router (`heuristic` / `typesafe-jev`), Golden Q&A ("Dạy Bot"), Lead Memory, Owner Lead Alerts, and SSE streaming (`POST /api/chat?stream=1`).
   - Document the upgrade procedure for existing deployments (automatic SQLite migration `0005_sales_quality.sql` on boot + running `ingest_kb.py` or `POST /api/admin/kb/reindex` to populate `title_folded`/`content_folded` for accent-insensitive Vietnamese FTS5).
3. Update `.agent/STATE.md` and `docs/SALES-QUALITY-DOCKER-PLAN.md` Checkpoint Log with verified results.

VERIFICATION GATE (must all exit 0 before finishing):
1. Static checks & full test suite:
   - `uv run ruff check app tests scripts`
   - `uv run ruff format --check app tests scripts`
   - `uv run pytest -q`
2. Real Docker image build & live container E2E smoke test:
   - `docker build -t local-mcp-support-agent-docker:test .`
   - Start a temporary container with a fresh volume (`ADMIN_API_KEY=test-admin-key`, `SESSION_HMAC_SECRET=test-hmac-secret-32-chars-minimum`):
     - Verify `GET /api/health` -> `200 OK`
     - Verify `GET /admin` -> `200 OK` (contains Persona & Sales tab + Decision Router section)
     - Verify `GET /widget.js` -> `200 OK` (matches synced `static/widget.js`)
     - Verify `GET /api/admin/persona`, `GET /api/admin/decision-router`, `GET /api/admin/golden-qa` -> `401` without Bearer key, `200` with Bearer key
     - Run `docker exec` `uv run python scripts/ingest_kb.py` -> verify `kb_chunks.title_folded` is populated and an accentless Vietnamese FTS5 query matches
     - Verify `POST /api/chat?stream=1` with a valid session token returns `text/event-stream` framing (or graceful fallback response if no live LLM key is set)
   - Stop and remove the temporary test container and volume cleanly.
Report exact pytest count, Docker image size, and smoke test results.
```
