"""Clean untrusted text (tool output, chat history, tool errors) before the model reads it."""

from __future__ import annotations

import json
import logging
import math
import re
import unicodedata
from collections.abc import Mapping, Sequence, Set
from dataclasses import dataclass
from typing import Any

from app.agent.prompt import _sanitize_untrusted_block

logger = logging.getLogger(__name__)

MAX_TOOL_OUTPUT_CHARS = 12_000
MAX_TOOL_STRING_CHARS = 8_000
_MAX_KEY_CHARS = 120
_MAX_DEPTH = 8
_TRUNCATED_MARK = "… [truncated]"

# Tags the shared helper does not cover, plus tags left open ("</user_message" at the end).
_PROMPT_TAGS = (
    "hot_data_context|hot_data_catalog|hot_item|knowledge_context|chunk|golden_examples|example|"
    "customer_memory|sales_guidance|turn_action|voice|tool_hint|user_message|response_lang"
)
_PROMPT_TAG_RE = re.compile(rf"<\s*(?:(/)\s*)?({_PROMPT_TAGS})\b[^<>]*>?", re.IGNORECASE)

# Invisible characters that can split a tag or reorder text on screen.
_INVISIBLE_RE = re.compile("[\u200b\u2060\ufeff\u202a-\u202e\u2066-\u2069]")


def _strip_control(text: str) -> str:
    visible = _INVISIBLE_RE.sub("", text)
    return "".join(c for c in visible if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cs"))


def _clean_text(text: str) -> str:
    known = _sanitize_untrusted_block(_strip_control(text))
    return _PROMPT_TAG_RE.sub(lambda m: f"[{m.group(1) or ''}{m.group(2).lower()}]", known)


def sanitize_history_text(text: str) -> str:
    """Neutralise prompt delimiter tags and control characters in a past chat message."""
    return _clean_text(text)


@dataclass(frozen=True, slots=True)
class _Limits:
    string_chars: int
    items: int


# Tried in order until the JSON fits, so small outputs are never cut.
_LIMIT_STEPS: tuple[_Limits, ...] = (
    _Limits(MAX_TOOL_STRING_CHARS, 1_000),
    _Limits(4_000, 100),
    _Limits(2_000, 50),
    _Limits(1_000, 30),
    _Limits(500, 20),
    _Limits(200, 10),
    _Limits(100, 5),
)


class _Cleaner:
    def __init__(self, limits: _Limits) -> None:
        self._limits = limits
        self.truncated = False

    def _cut(self, text: str, limit: int) -> str:
        if len(text) <= limit:
            return text
        self.truncated = True
        return text[:limit] + _TRUNCATED_MARK

    def clean(self, value: Any, depth: int = 0) -> Any:
        if value is None or isinstance(value, (bool, int)):
            return value
        if isinstance(value, float):
            return value if math.isfinite(value) else None  # NaN is not valid JSON.
        if isinstance(value, (Mapping, Set)) or (
            isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray))
        ):
            if depth >= _MAX_DEPTH:
                self.truncated = True
                return _TRUNCATED_MARK
            items = list(value.items()) if isinstance(value, Mapping) else list(value)
            if len(items) > self._limits.items:
                self.truncated = True
                items = items[: self._limits.items]
            if isinstance(value, Mapping):
                return {
                    self._cut(_clean_text(str(k)), _MAX_KEY_CHARS): self.clean(v, depth + 1)
                    for k, v in items
                }
            return [self.clean(item, depth + 1) for item in items]
        return self._cut(_clean_text(str(value)), self._limits.string_chars)


def sanitize_tool_output(output: Mapping[str, Any]) -> str:
    """Return tool output as valid JSON for the model: cleaned and at most ~12k characters."""
    for limits in _LIMIT_STEPS:
        cleaner = _Cleaner(limits)
        cleaned = cleaner.clean(output)
        if cleaner.truncated:
            cleaned["_truncated"] = True
        encoded = json.dumps(cleaned, ensure_ascii=False)
        if len(encoded) <= MAX_TOOL_OUTPUT_CHARS:
            return encoded
    # Quotes and backslashes double when encoded again, so keep well below the cap.
    preview = encoded[: MAX_TOOL_OUTPUT_CHARS // 3] + _TRUNCATED_MARK
    return json.dumps({"_truncated": True, "preview": preview}, ensure_ascii=False)


def safe_tool_error(tool_name: str, exc: BaseException) -> dict[str, Any]:
    """Generic error for the model. The real detail goes to the log only."""
    safe_name = " ".join(_clean_text(tool_name).split())[:80]
    logger.warning("tool %s failed: %s: %s", safe_name, type(exc).__name__, exc)
    if isinstance(exc, TimeoutError):
        code, message = "tool_timeout", "The tool took too long to respond."
    else:
        code, message = "tool_failed", "The tool could not complete this request."
    return {"error": message, "error_code": code, "tool": safe_name}
