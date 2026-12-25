"""Keep answering when a provider refuses our reasoning setting."""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import replace

from app.llm.types import LLMProviderError, LLMRequest, LLMResponse

logger = logging.getLogger(__name__)

_REJECTION_RE = re.compile(r"reasoning|effort|thinking", re.IGNORECASE)
# (endpoint, model) pairs that refused the setting, so later turns skip the failing call.
_rejected: set[tuple[str, str]] = set()


def clear_rejected_efforts() -> None:
    _rejected.clear()


async def complete_with_effort_fallback(
    call: Callable[[LLMRequest], Awaitable[LLMResponse]],
    req: LLMRequest,
    *,
    scope: str,
) -> LLMResponse:
    """Run `call`; if the provider rejects the effort (HTTP 400/422), try once without it."""
    key = (scope, req.model)
    plain = replace(req, reasoning_effort="default", suggested_effort=None)
    if key in _rejected:
        return await call(plain)
    try:
        return await call(req)
    except LLMProviderError as exc:
        refused = exc.status in (400, 422) and _REJECTION_RE.search(str(exc))
        if not refused or req.reasoning_effort == "default":
            raise
        logger.warning("reasoning effort refused by %s, answering without it: %s", req.model, exc)
        response = await call(plain)
        _rejected.add(key)
        return response
