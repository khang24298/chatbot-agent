# Workspace Overview — local-mcp-support-agent-docker

- **Purpose:** Standalone, self-hosted Python + Docker version of **Local MCP Support Agent** for customers running their own VPS/hosting with zero Cloudflare dependency, maintaining 100% API, Admin UI, Widget, and test parity with `/home/khangnt/project/local-mcp-support-agent`.
- **Key Paths:**
  - `docs/DOCKER-PYTHON-DESIGN.md` — Architecture mapping (Cloudflare -> FastAPI/SQLite/NumPy/APScheduler/Docker) and 1-to-1 test parity matrix.
  - `docs/DOCKER-PYTHON-PLAN.md` — 7-phase implementation and verification plan.
  - `app/` — Python FastAPI application (to be created after plan approval).
  - `tests/` — Pytest suite mirroring all 10 Vitest files from `local-mcp-support-agent/test/`.
- **Hard Invariants:**
  - Never modify `/home/khangnt/project/local-mcp-support-agent` (read-only reference only).
  - Zero Cloudflare dependencies (no Wrangler, D1, KV, Vectorize, or Workers AI).
  - Preserve byte-for-byte static prompt prefix stability and all 35 HTTP route contracts.
  - Always operate in Plan Mode before modifying source files; do not `git commit` unless requested.
