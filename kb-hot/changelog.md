---
id: local-mcp-changelog
name: Local MCP — Latest Releases & Changelog
tags: [changelog, version, release]
lang: bilingual
audience: all
injectMode: keyword
triggerKeywords: [changelog, bản mới, phiên bản, version, cập nhật, update, v1.2, mới nhất, release]
cachePolicy: versioned
priority: 20
maxChars: 3500
---
# Local MCP — Latest Releases & Changelog (Live)

- **Latest release: Pro v1.2.7 (2026-12-25):**
  - **Tool consolidation (20 → 18 core tools, 19 with `delegate`):** Merged `read_multiple_files` into `read_file` (`files`/`paths` batch) and `command_control` into `command_status` (`input`/`close_stdin`/`terminate`), keeping hidden backward-compatible aliases.
  - **Tool profiles (`MCP_TOOL_PROFILE`):** `full` (default), `lite` (7 file/search/image tools, no shell/delegate), `readonly` to save tokens; tool definitions shrunk from 20.0 KB to 13.2 KB.
  - **Leaner outputs & fewer failed calls:** `list_directory` and `directory_tree` return plain text; `run_command`/`command_status` default cap is 16 KB (adjustable via `max_output_chars`); `delegate` status waits up to 50 s (`MCP_DELEGATE_STATUS_WAIT_MS`) instead of returning every progress line; local usage counters in Setup Web UI.
  - **Broader OS compatibility:** Linux prebuilt now starts on **glibc >= 2.28** (Ubuntu 20.04+, Debian 11+, RHEL 8+); Windows binary no longer needs Visual C++ Redistributable.
  - **Safer `.env` & cross-platform fixes:** Broken `.env` line skips only that line with a warning; missing/unreadable `.env` in `stdio` returns `CONFIG_ERROR` instead of opening Home; supports UTF-16/BOM `.env`; fixed accented/emoji `run_command` hang, Windows folder lock, macOS case-insensitive deny bypass, Wayland screenshots, `pwsh` ANSI codes, and Python heredoc division.
- **Pro v1.2.6 (2026-12-22):** Localhost Setup & Control Web Dashboard (`http://127.0.0.1:8000`, VI/EN, `--tui` fallback), Multi-Agent Delegate (6 agents: `agy`, `codex`, `claude`, `fcc-*`), and safe in-place `update` preserving `.env` keys.
- **Pro v1.2.5 (2026-12-19):** Launched Pro-only background `delegate`, up to 3× token efficiency, and full file + terminal lexical sandbox hardening.
