---
id: local-mcp-known-issues
name: Local MCP — Active Known Issues & Hotfixes
tags: [known-issues, hotfix, troubleshooting]
lang: bilingual
audience: all
injectMode: keyword
triggerKeywords: [lỗi, error, bug, không chạy, hỏng, workaround, hotfix, sau khi cập nhật, crash, không thấy tool, CONFIG_ERROR]
cachePolicy: versioned
priority: 40
maxChars: 3500
---
# Local MCP — Active Known Issues & Quick Workarounds (Live, v1.2.7)

- **`CONFIG_ERROR` in `stdio` mode after updating to v1.2.7:** If `--env-file` points to a missing or unreadable `.env`, v1.2.7 intentionally blocks tools instead of silently opening your Home folder. Fix the `--env-file` path (or run `setup --env-file <path>`) and restart the AI app. Without `--env-file`, stdio loads `.env` next to the executable.
- **Gemini Web/App does not show updated tools after v1.2.7 (18 core tools / `lite` profile / `delegate`):** Remove the custom app in Gemini Connected Apps, re-add the exact same `https://<domain>/?key=...` URL, and open a new chat so Gemini refreshes the tool schema.
- **Auto-start service missing `brew`/`cargo`/`~/.local/bin` in `PATH`:** In v1.2.7, toggle background auto-start off and back on in `local-mcp-server setup` to apply the updated `PATH`.
- **Custom `.env` flags missing after `local-mcp-server update`:** `update` preserves core keys (`MCP_LICENSE_KEY`, `MCP_URL_API_KEY`, `MCP_TUNNEL*`, `MCP_ALLOWED_ROOTS`, `PORT`, `MCP_DELEGATE_*`), while manually added advanced flags (`MCP_STATELESS`, `MCP_LOG_*`, `MCP_TLS_*`) can be copied back from the newest `.env.bak-*` backup file.
- **macOS blank screenshots right after updating binary:** Toggle Screen Recording permission off and back on for Local MCP / Terminal in **System Settings → Privacy & Security → Screen Recording**, then restart the server.
- **`Session not found` (HTTP 404) after server restart:** Start a new chat session; if it recurs often, add `MCP_STATELESS=true` to `.env` and restart.
