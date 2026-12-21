# Bookmarks — local-mcp-support-agent-docker

## 00 - Core Specs and Overview
- `BM-001` | `.agent/OVERVIEW.md` | `L1-L15` | `LOCKED` - Repo purpose, key paths, and hard invariants. *Read when:* cold-starting a session.

## 10 - Active Plans and Working Docs
- `BM-100` | `docs/DOCKER-PYTHON-DESIGN.md` | `L1-L165` | `LOCKED` - Approved Cloudflare-to-Python/Docker architecture mapping (with pre-baked `fastembed` ONNX), directory layout, and 1-to-1 test parity matrix. *Read when:* implementing any subsystem.
- `BM-101` | `docs/DOCKER-PYTHON-PLAN.md` | `L1-L90` | `LOCKED` - Approved 7-phase implementation plan and verification checklist (all phases completed). *Read when:* auditing scope.
- `BM-102` | `docs/AGENT-PROMPTS.md` | `L1-L215` | `ARCHIVED` - 5 sequential copy-pasteable prompts with mandatory ruff/pytest/docker verification gates for external coding agents. *Read when:* handing off phases to another agent.
- `BM-103` | `docs/SELF-HOST-GUIDE-VI.md` | `L1-L185` | `ACTIVE` - Vietnamese self-host Docker deployment, configuration, SQLite backup/restore, and embedding reindex guide. *Read when:* updating customer ops docs.

## 20 - Reference and Assets
- `BM-200` | `../local-mcp-support-agent/test/` | `N/A` | `LOCKED` - Read-only reference Vitest suite (10 files, 90+ cases) for 1-to-1 parity verification. *Read when:* porting tests in Phases 2–6.
- `BM-201` | `../local-mcp-support-agent/migrations/` | `N/A` | `LOCKED` - Read-only SQLite + FTS5 schema migrations (`0001..0003`). *Read when:* implementing Phase 1 storage.

## 90 - Archived and Cold Logs
- None yet.
