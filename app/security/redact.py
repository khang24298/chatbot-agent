"""Hide keys customers paste into chats (parity with src/security/redact.ts).

Logs, .env files and MCP links end up in support chats. Their keys must not reach the
conversation log, the AI provider or the owner's alerts.
"""

from __future__ import annotations

import re

REDACTED = "[đã ẩn]"

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    # https://host/mcp?key=...
    re.compile(r"([?&]key=)[^\s&#\"'<>\[\]]+", re.IGNORECASE),
    # MCP_LICENSE_KEY=..., MCP_TUNNEL_TOKEN: "..."
    re.compile(
        r"(\bMCP_[A-Z_]*(?:KEY|TOKEN)\s*[=:]\s*[\"']?)[^\s\"'<>\[\]]{8,}",
        re.IGNORECASE | re.ASCII,
    ),
    re.compile(r"(\bBearer\s+)[\w.~+/=-]{12,}", re.IGNORECASE | re.ASCII),
    # Keys sent without a name: license keys and Cloudflare tunnel tokens.
    re.compile(r"()\blmcp_[\w-]{8,}", re.IGNORECASE | re.ASCII),
    re.compile(r"()\beyJ[\w+/=.-]{20,}", re.ASCII),
    # MCP_API_KEY and MCP_URL_API_KEY as setup generates them: 43 mixed characters.
    re.compile(
        r"()(?<![\w-])(?=[\w-]*\d)(?=[\w-]*[A-Z])(?=[\w-]*[a-z])[\w-]{43}(?![\w-])", re.ASCII
    ),
)


def redact_secrets(text: str) -> str:
    """Hide the keys but keep the words around them, so the message still makes sense."""
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub(lambda m: f"{m.group(1)}{REDACTED}", text)
    return text
