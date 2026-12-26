# Workspace State — support-agent-docker

- **Updated:** 2026-12-26 (Gemini Web)
- **Status:** `FOUNDATION DONE — READY FOR RELEASE 1.1`
- **Active Goal:** Make the product usable by small and medium businesses other than Local MCP.
- **Active Plan:** `BM-106` (`docs/RELEASE-PLAN-SMB.md`; Q1 to Q3 decided 2026-12-25, section 3 done)

## Locked Decisions (Active Only)
- **D-01:** Standalone repo at `/home/khangnt/project/support-agent-docker`; never modify the Cloudflare edition at `/home/khangnt/project/support-agent` (called `local-mcp-support-agent` in older docs).
- **D-02:** Python 3.12 (`uv`) + FastAPI + Uvicorn + SQLite (WAL + FTS5 + NumPy vector store + TTL KV) + APScheduler; 1-container default via Docker Compose, optional Redis profile.
- **D-03:** Independent of the Cloudflare edition since 2026-12-25 (Q1). Keep the HTTP contract the widget uses; port shared fixes by hand.
- **D-04:** Pre-bake local ONNX embedding (`fastembed`, default `intfloat/multilingual-e5-small`) into Docker image for $0 offline embeddings; keep `openai-compatible` & `gemini` as optional overrides.
- **D-06:** A channel is one file in `app/channels/adapters/`. The agent loop, worker and admin page never name a channel.
- **D-05:** The widget is built from `widget/` into the committed `static/widget.js`; zero Node.js in the Docker image. CI fails when they differ.
- **D-07:** One installation per shop (Q2).
- **D-08:** On a Red flag the bot sends one "please wait" and stops; the shop can change that (Q3). Not built yet.

## Progress
- [x] Initial Python + FastAPI + Docker port (Phases 1–7, base commit `4556d29` mirroring CF `1cffaf0`, 104/104 pytest passing).
- [x] Audited `local-mcp-support-agent` diff `1cffaf0..f75ce2b` (15 commits), approved `docs/SALES-QUALITY-DOCKER-PLAN.md`, and generated 6 per-phase execution prompts at `docs/SALES-QUALITY-PROMPTS.md`.
- [x] **Phase 1:** Migration `0005`, assets sync (`widget.js` + `kb/*.md`), `app/rag/vietnamese.py`, anti-poisoning cache & feedback purge (`ruff` + 114/114 `pytest` passing).
- [x] **Phase 2:** `app/agent/product_facts.py`, Persona Studio (`app/persona/*`), `prompt.py` cache stability, `build_handoff_card`, `get_latest_release` fallback, `resolve_cache_key` (`ruff` + 123/123 `pytest` passing).
- [x] **Phase 3:** Decision Router (`heuristic` + `typesafe-jev`), tiered routing, transient retry & `stream()` in `FallbackRouter` (`ruff` + 137/137 `pytest` passing).
- [x] **Phase 4:** Async Lead Memory, Golden Q&A flywheel (`golden_qa` vector namespace), Handoff Guard & Owner Lead Alert, `agent/loop.py` integration & streaming (`ruff` + 152/152 `pytest` passing).
- [x] **Phase 5:** 9 Admin API endpoints (`app/routes/admin_sales.py`), `POST /api/chat?stream=1` SSE + `BackgroundTasks`, Admin UI 4-tab upgrade (`app/admin/ui.py`), `tests/eval-sales-vi.json` & HTTP/SSE pytest suites (`ruff` + `ruff format` + 159/159 `pytest` passing).
- [x] **Phase 6:** `.env.example`, `README.md`, `docs/SELF-HOST-GUIDE-VI.md` updated; `ruff` + `ruff format` + 159/159 `pytest` passing; Docker image built (`789MB`, `appuser`, zero Node.js) and live container E2E smoke test passed.
- [x] **Sync `896fa17` (2026-12-23):** Ported Pro v1.2.5 features, synced 5 `kb/*.md` docs, bumped `LAST_KNOWN_RELEASE` to `1.2.5` (`2026-12-19`), added admin-editable `productFactsVi`/`productFactsEn`/`lastKnownRelease` overrides (`types.py`, `store.py`, `prompt.py`, `get_latest_release.py`, `loop.py`, `admin_sales.py`, `admin/ui.py`), and updated `tests/test_product_facts.py`.
- [x] **Local Docker UAT + Bug Fixes (2026-12-23):** Fixed Admin-only routing 500 when `.env` default LLM is unconfigured (`app/agent/loop.py`) and Gemini `thoughtSignature` preservation across tool-call turns (`app/llm/types.py`, `app/llm/gemini.py`); `ruff` + `162/162` `pytest` + full live Docker UAT on `gemini-3.5-flash-lite` all passed.

- [x] **Sales behaviour + safety pass (2026-12-23, `ad6a813`):** turn understanding (small model, rules as fallback) and a code-owned policy that picks one action per turn (`app/decision/understanding.py`, `policy.py`, `turn_plan.py`); VAT/contract/SLA are now "unconfirmed, owner must confirm"; verifier (`VERIFIER_MODE=log`), server-side history, `TRUSTED_PROXIES`, atomic rate limit, `db.transaction()`, semantic cache off by default, new suite `evals/sales-behavior/`. Fixes F1-F5, F7, F8 of `docs/CHATBOT-CORE-DESIGN.md`; F6 (real token streaming) is still open. Not yet run against a real model.

- [x] **Voice + access control (2026-12-23, `ad6a813`):** per-turn voice cues and reply clean-up (`app/agent/voice.py`); `Principal` is required by `hybrid_search`; documents are `public`/`internal` (migration `0006`); admin keys with roles `owner`/`editor`/`agent`/`auditor` and an audit log (`app/identity/admin.py`, `authorize_admin`). SSO, groups and an internal chat channel are not built. Not yet run against a real model.

- [x] **Codex, reasoning, web search, decision advice (2026-12-25):** ported from the CF edition: `openai-codex` provider with ChatGPT Device Code sign-in (`app/llm/openai_codex*.py`, `app/routes/admin_codex.py`), effort per route (`app/llm/reasoning.py`), Tavily `web_search` (`app/tools/web_search.py`), tone/depth/search advice from Jev (`app/decision/advice.py`). Clef needs Workers AI and is not ported. Isolation: `app/resilience.py` breakers, `app/llm/effort_fallback.py`, DNS checks off the event loop (`routing_store.py`). Custom agents get `web_search` as an optional tool. Not yet run against real OpenAI, Tavily or Jev.

- [x] **Channels + custom agents (2026-12-24):** ported the Zalo Bot channel and support mode of `af33c9f`/`12adf0f` as adapters (`app/channels/`), custom agents (`app/custom_agents/`, `SupportAgentInput.profile`) and knowledge bases (= document policies, migration `0007`), with the "Bots & Channels" tab. Developer guide: `docs/CHANNELS.md`. Tried with a real model (NVIDIA, text only); not yet with a real Zalo bot. Not ported: v1.2.6 product facts (`626b9d7`).

- [x] **Foundation cleanup (2026-12-25, `chore/foundation-cleanup`):** persona per channel finished (migration `0008`, `app/channels/bot.py`, `GET/PUT /api/admin/channels/{id}/persona`, "Giọng điệu riêng" in Bots & Channels); no default alert address, plus a reminder in `/admin`; `ADMIN_NOTIFY_ON_RATING=all` works; failures on the website are flagged like on channels; widget source and CI added; file approval facts committed. 1037 tests pass, ruff clean, image built and started. Voice settings were not tried with a real model, and the workflow has not run on GitHub yet.
- [x] **KB 3-Tier Volatility Architecture (2026-12-26, `bf59ddd`, `BM-110`/`BM-111`):** Ported CF `af68eb1` to Docker — synced 10 `kb/` + `kb/support/` docs (`{{hot:...}}` bridges, incl. `13-support-dung-hieu-qua.md`) & 3 `kb-hot/` live docs, slimmed `app/agent/product_facts.py` to v1.2.7 (preserving `COMMERCIAL_TERMS_VI/EN`), added `--delta`/`--prune`/`--file`/`--dry-run`/`--db` to `scripts/ingest_kb.py`, added `scripts/push_hot_data.py`, committed `bf59ddd`, and synced `data/support-agent.db` (`kbVersion=e0191e0ab5a7`, `hotVersion=h27372a6d56a`).
- [x] **Multi-Channel Live Admin Reply & Human Takeover (2026-12-26, `BM-112`/`BM-113`):** Ported CF `e46b501` & `634b1fd` generalized under `D-06` — `migrations/0009_channel_human_takeover.sql`, `ChannelAdapter.rich_format`, `to_zalo_markdown` + `ZaloBotAdapter` `parse_mode: "markdown"`, `ChannelWorker` pause gate, `POST /api/admin/conversations/{session_id}/reply` & `/bot-pause` (RBAC `conversations:write`), channel-agnostic Admin UI Takeover Bar + Rich Text Editor + 8s polling, and `tests/test_channel_admin_reply.py`. Verified `ruff check`/`format` clean + `1047/1047` pytest passing (uncommitted).

## Blockers
- None for release 1.1. Q4 to Q6 in the plan are open and block later releases.

## Next Action
Release 1.1, section 4 of the plan.
