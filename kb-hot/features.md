---
id: local-mcp-features
name: Local MCP — Current Feature Matrix & Tools
tags: [features, tools, delegate]
lang: bilingual
audience: all
injectMode: keyword
triggerKeywords: [tính năng, feature, delegate, dashboard, tool, công cụ, lite, profile, agent, khác gì]
cachePolicy: versioned
priority: 30
maxChars: 3500
---
# Local MCP — Current Feature Matrix (Live, v1.2.7)

## Pro-Only Highlights (v1.2.7)
- **Multi-Agent Delegate (Pro-only, off by default):** From Gemini Web or mobile, hand off a written multi-step plan to **6 local coding agents** (`agy` / Antigravity, `codex`, `claude`, and `fcc-agy`, `fcc-codex`, `fcc-claude`) running in the background. Supports `start`, `status` (waits up to 50 s for turn end), `reply` (`needs_input`), `cancel`, `list`, `log`, `check`, token reporting, and crash recovery.
  - *Safety reminder:* Once enabled, the delegated agent runs without per-step approval and is **not** bounded by `MCP_ALLOWED_ROOTS` or `MCP_DENY_PATHS` — use on git-tracked or backed-up projects.
- **Up to 3× Token Savings & Tool Profiles:** Tool schema shrunk from 20.0 KB to 13.2 KB; `MCP_TOOL_PROFILE` supports `full` (18 core tools), `lite` (**7 tools**: `list_directory`, `read_file`, `read_image`, `write_file`, `patch_file`, `find_files`, `grep` — no shell/delegate), and `readonly`. Plain-text directory listings, batched reads in `read_file` (up to 20 files), multi-file `patch_file` (up to 50 files), 16 KB default terminal output cap, and self-healing error hints.
- **Localhost Setup & Control Web Dashboard:** `local-mcp-server setup` opens a bilingual (`VI | EN`) web UI on `http://127.0.0.1:8000` (with `--tui` fallback) for Allowed Roots, deny rules, usage counters, background auto-start, live `/health`, Reload/Restart, and 1-click updates.
- **Full File & Terminal Sandbox:** Allowed Roots, deny list (including `MCP_DATA_DIR`), and secret-file blocking apply to read/write/copy/move/delete (with symlink & subtree checks) plus lexical shell command checks.
- **Broad OS Support + Image Reading + Dedicated HTTPS Domain:** Reads PNG/JPEG/GIF/WebP (Free cannot read images); Windows needs no VC++ Redistributable; Linux runs on **glibc >= 2.28** (Ubuntu 20.04+, Debian 11+, RHEL 8+); dedicated HTTPS domain & 1-command safe `update`.

## Core Tools Baseline (v1.2.7)
- **18 core MCP tools** (19 with Pro `delegate` enabled; legacy `read_multiple_files` and `command_control` kept as hidden aliases). Archive extraction (`zip`/`tar`) runs via terminal, not a separate archive tool.
