# Workspace State — local-mcp-support-agent-docker

- **Updated:** 2026-12-21 (Gemini via Khang Desktop Local MCP)
- **Status:** `COMPLETED & VERIFIED`
- **Active Goal:** Port `local-mcp-support-agent` (Cloudflare Workers) to standalone Python 3.12 + FastAPI + Docker with 100% API, Widget, Admin UI, and test parity.
- **Active Plan:** `BM-101` (`docs/DOCKER-PYTHON-PLAN.md`, COMPLETED)

## Locked Decisions (Active Only)
- **D-01:** Standalone repo at `/home/khangnt/project/local-mcp-support-agent-docker`; never modify `/home/khangnt/project/local-mcp-support-agent`.
- **D-02:** Python 3.12 (`uv`) + FastAPI + Uvicorn + SQLite (WAL + FTS5 + NumPy vector store + TTL KV) + APScheduler; 1-container default via Docker Compose, optional Redis profile.
- **D-03:** 100% test parity: port all 10 Vitest files (90+ cases) from `local-mcp-support-agent/test/` into `tests/test_*.py` and verify live Docker container.
- **D-04:** Pre-bake local ONNX embedding (`fastembed`, default `intfloat/multilingual-e5-small`, registered via `Xenova/multilingual-e5-small` int8 quantized 384-dim) into Docker image for $0 offline embeddings; keep `openai-compatible` & `gemini` as optional overrides.
- **D-05:** Copy prebuilt `dist/widget.js` into `static/widget.js` (zero Node.js in Docker image).

## Progress
- [x] Audited `local-mcp-support-agent` (`1cffaf0`) and finalized `docs/DOCKER-PYTHON-DESIGN.md` & `docs/DOCKER-PYTHON-PLAN.md`.
- [x] **Phase 1 — Scaffold, Assets & Storage Layer:** `pyproject.toml`, `.gitignore`, `.env.example`, `app/config.py`, `migrations/0001..0004`, `static/widget.js`, `kb/*.md`, `app/storage/{db,kv_store,vector_store}.py`, `tests/conftest.py`, `tests/test_storage.py`.
- [x] **Phase 2 — Security, Secret Vault & Prompt Stability:** `app/security/middleware.py`, `app/llm/{types,routing_types,secret_vault}.py`, `app/hot_data/types.py`, `app/agent/prompt.py`, plus 1-to-1 tests.
- [x] **Phase 3 — RAG Pipeline, Cache Layers (L0/L1) & Google Drive Sync:** `app/rag/{chunker,retriever,kb_admin,gdrive_auth,gdrive_sync}.py`, `app/cache/{exact_cache,semantic_cache}.py`, plus 1-to-1 tests.
- [x] **Phase 4 — Pluggable LLM Adapters, Local ONNX Embeddings & Model Fallback Router:** `app/llm/{openai_compatible,gemini,embeddings,factory,routing_store,fallback_router}.py`, plus `test_llm_adapters.py`.
- [x] **Phase 5 — Hot-Data v2, 5 Agentic Tools, Agent Loop, Conversations & Alerts:** `app/hot_data/*`, `app/tools/*`, `app/agent/loop.py`, `app/conversations/store.py`, `app/notify/email.py`.
- [x] **Phase 6 — FastAPI Routes (35 Endpoints), Admin Console UI, Cron & Integration Tests:** `app/routes/*`, `app/admin/ui.py`, `app/main.py`, `scripts/{ingest_kb,sync_assets_from_cf}.py`.
- [x] **Phase 7 — Dockerization, Pre-Baked ONNX Model & Real Container E2E Verify:** `Dockerfile`, `.dockerignore`, `docker-compose.yml`, `setup.sh`, `README.md`, `docs/SELF-HOST-GUIDE-VI.md`. Verified: `ruff check` (0 errors), `ruff format --check` (69/69), `pytest` (104/104 passed), `docker build` (788MB disk / 219MB content, zero Node.js, non-root `appuser`), live container smoke tests (all 200 OK) + real ONNX `ingest_kb.py` (6 files, 22 chunks, 22 vectors, `kbVersion=6e066fa3d011`).

## Blockers
- None.

## Next Action
All 7 phases are `COMPLETED & VERIFIED`. Ready for initial `git commit` or customer deployment via `./setup.sh`.
