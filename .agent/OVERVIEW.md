# Workspace Overview — support-agent-docker

- **Purpose:** Standalone, self-hosted Python + Docker version of **Local MCP Support Agent** for customers running their own VPS/hosting with zero Cloudflare dependency. It started as a port of `/home/khangnt/project/support-agent` and is independent of it since 2026-12-25.
- **Key Paths:**
  - `docs/DOCKER-PYTHON-DESIGN.md` — Architecture mapping (Cloudflare -> FastAPI/SQLite/NumPy/APScheduler/Docker) and 1-to-1 test parity matrix.
  - `docs/DOCKER-PYTHON-PLAN.md` — 7-phase implementation and verification plan.
  - `docs/RELEASE-PLAN-SMB.md` — Active plan: releases 1.1 to 2.0 for small and medium businesses.
  - `docs/CHANNELS.md` — Channels, custom agents and knowledge bases, for developers.
  - `app/` — Python FastAPI application.
  - `widget/` — Source of the website widget; `npm run build --prefix widget` writes `static/widget.js`.
  - `tests/` — Pytest suite that began as a mirror of the Vitest files of the Cloudflare edition.
- **Hard Invariants:**
  - Never modify `/home/khangnt/project/support-agent` (read-only reference only).
  - Zero Cloudflare dependencies (no Wrangler, D1, KV, Vectorize, or Workers AI).
  - Preserve byte-for-byte static prompt prefix stability and the HTTP contract the widget uses.
  - Always operate in Plan Mode before modifying source files; do not `git commit` unless requested.
