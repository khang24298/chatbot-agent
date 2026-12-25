"""ChatGPT-subscription models through the Codex backend (parity with src/llm/openai-codex.ts)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

import httpx

from app.config import AppConfig
from app.llm.effort_fallback import complete_with_effort_fallback
from app.llm.openai_codex_auth import (
    OPENAI_CODEX_ORIGINATOR,
    CodexCredentials,
    CodexReconnectRequired,
    get_codex_access,
    http_client_or_new,
)
from app.llm.openai_compatible import (
    build_responses_payload,
    build_responses_url,
    collect_responses,
    read_responses,
)
from app.llm.reasoning import openai_effort
from app.llm.types import (
    LLMProviderError,
    LLMRequest,
    LLMResponse,
    LLMStreamChunk,
    ProviderKind,
)
from app.storage.db import Database

OPENAI_CODEX_DEFAULT_BASE = "https://chatgpt.com/backend-api/codex"
OPENAI_CODEX_CLIENT_VERSION = "6.20.1"
_KIND = "openai-codex"
_DEFAULT_TIMEOUT_MS = 30_000
# The request timeout limits each wait for data. A stream that keeps sending signs of life but
# never answers is cut off at this multiple of it, so the next route gets its chance.
_TOTAL_TIMEOUT_FACTOR = 3


def normalize_codex_model_id(model: str) -> str:
    trimmed = model.strip()
    return trimmed[len("openai/") :] if trimmed.lower().startswith("openai/") else trimmed


def _headers(creds: CodexCredentials, session_id: str | None = None) -> dict[str, str]:
    headers = {
        "User-Agent": f"{OPENAI_CODEX_ORIGINATOR}/{OPENAI_CODEX_CLIENT_VERSION}",
        "originator": OPENAI_CODEX_ORIGINATOR,
        "version": OPENAI_CODEX_CLIENT_VERSION,
        "Authorization": f"Bearer {creds.access_token}",
        "ChatGPT-Account-ID": creds.account_id,
    }
    if session_id:
        headers["session_id"] = session_id
        headers["Accept"] = "text/event-stream"
    if creds.fedramp:
        headers["X-OpenAI-Fedramp"] = "true"
    return headers


def _provider_error(exc: Exception, model: str) -> LLMProviderError:
    """Every failure leaves this module as an LLMProviderError, which the router can act on."""
    if isinstance(exc, LLMProviderError):
        return exc
    status: int | None = None
    if isinstance(exc, CodexReconnectRequired):
        status, code = 401, "auth_reconnect_required"
    elif isinstance(exc, (httpx.TimeoutException, TimeoutError)):
        code = "timeout"
    else:
        code = "network_error"
    detail = str(exc) or type(exc).__name__
    return LLMProviderError(
        f'LLM provider "{_KIND}" request failed ({code}): {detail}',
        provider=_KIND,
        model=model,
        status=status,
        code=code,
        retriable=status is None,
        cause=exc,
    )


class OpenAICodexAdapter:
    """Sends Responses API requests with the ChatGPT account connected in /admin."""

    def __init__(
        self,
        *,
        db: Database,
        config: AppConfig,
        base_url: str | None = None,
        send_cache_key: bool = True,
        extra_headers: dict[str, str] | None = None,
        http_client: httpx.AsyncClient | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self._db = db
        self._config = config
        self._endpoint_url = build_responses_url(base_url or OPENAI_CODEX_DEFAULT_BASE)
        self._send_cache_key = send_cache_key
        self._extra_headers = dict(extra_headers or {})
        self._http_client = http_client
        self._now = now

    @property
    def kind(self) -> ProviderKind:
        return _KIND

    @asynccontextmanager
    async def _open(self, req: LLMRequest) -> AsyncIterator[httpx.Response]:
        """An OK response, after renewing the sign-in once if OpenAI refused it."""
        timeout_s = (req.timeout_ms or _DEFAULT_TIMEOUT_MS) / 1000
        payload = build_responses_payload(
            req,
            stream=True,
            send_cache_key=self._send_cache_key,
            effort=openai_effort(
                req.model,
                req.reasoning_effort,
                wire_api="responses",
                has_tools=bool(req.tools),
                suggested=req.suggested_effort,
            ),
        )
        session_id = str(uuid.uuid4())
        rejected_token: str | None = None
        async with http_client_or_new(self._http_client, timeout_s) as client:
            while True:
                creds = await get_codex_access(
                    self._db,
                    self._config,
                    rejected_token=rejected_token,
                    http_client=self._http_client,
                    now=self._now,
                )
                async with client.stream(
                    "POST",
                    self._endpoint_url,
                    headers={**self._extra_headers, **_headers(creds, session_id)},
                    json=payload,
                    timeout=timeout_s,
                ) as response:
                    if response.is_success:
                        yield response
                        return
                    if response.status_code == 401 and rejected_token is None:
                        rejected_token = creds.access_token
                        continue
                    detail = (await response.aread()).decode("utf-8", errors="replace")[:400]
                    raise LLMProviderError(
                        f'LLM provider "{_KIND}" returned HTTP {response.status_code}: {detail}',
                        provider=_KIND,
                        model=req.model,
                        status=response.status_code,
                        retriable=response.status_code != 401,
                    )

    async def complete(self, req: LLMRequest) -> LLMResponse:
        req = replace(req, model=normalize_codex_model_id(req.model))
        return await complete_with_effort_fallback(self._complete, req, scope=self._endpoint_url)

    async def _complete(self, req: LLMRequest) -> LLMResponse:
        total_s = (req.timeout_ms or _DEFAULT_TIMEOUT_MS) / 1000 * _TOTAL_TIMEOUT_FACTOR
        try:
            async with asyncio.timeout(total_s), self._open(req) as response:
                return await collect_responses(response, provider=_KIND, model=req.model)
        except Exception as exc:  # noqa: BLE001
            raise _provider_error(exc, req.model) from exc

    async def stream(self, req: LLMRequest) -> AsyncIterator[LLMStreamChunk]:
        req = replace(req, model=normalize_codex_model_id(req.model))
        try:
            async with self._open(req) as response:
                async for chunk in read_responses(response, provider=_KIND, model=req.model):
                    yield chunk
        except Exception as exc:  # noqa: BLE001
            raise _provider_error(exc, req.model) from exc


@dataclass(frozen=True, slots=True)
class CodexModelInfo:
    id: str
    input_modalities: list[str]
    context_window: int | None
    reasoning_efforts: list[str]

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "inputModalities": self.input_modalities,
            "contextWindow": self.context_window,
            "supportedReasoningEfforts": self.reasoning_efforts,
        }


def _parse_model(raw: Any) -> CodexModelInfo | None:
    if not isinstance(raw, dict) or raw.get("visibility") != "list":
        return None
    slug = raw.get("slug")
    if not isinstance(slug, str) or not slug.strip():
        return None
    modalities = raw.get("input_modalities")
    window = raw.get("context_window")
    levels = raw.get("supported_reasoning_levels") or raw.get("supported_reasoning_efforts")
    efforts = [
        level.get("effort")
        for level in (levels if isinstance(levels, list) else [])
        if isinstance(level, dict)
    ]
    return CodexModelInfo(
        id=slug.strip(),
        input_modalities=[m for m in modalities if isinstance(m, str)]
        if isinstance(modalities, list)
        else [],
        context_window=window if type(window) is int and window > 0 else None,
        reasoning_efforts=[e for e in efforts if isinstance(e, str) and e],
    )


async def list_codex_models(
    db: Database,
    config: AppConfig,
    *,
    http_client: httpx.AsyncClient | None = None,
    now: Callable[[], datetime] | None = None,
) -> list[CodexModelInfo]:
    """Models the connected account may use."""
    timeout_s = 15.0
    rejected_token: str | None = None
    async with http_client_or_new(http_client, timeout_s) as client:
        for _ in range(2):
            creds = await get_codex_access(
                db, config, rejected_token=rejected_token, http_client=http_client, now=now
            )
            response = await client.get(
                f"{OPENAI_CODEX_DEFAULT_BASE}/models",
                params={"client_version": OPENAI_CODEX_CLIENT_VERSION},
                headers=_headers(creds),
                timeout=timeout_s,
            )
            if response.status_code != 401:
                break
            rejected_token = creds.access_token
    if not response.is_success:
        raise RuntimeError(
            f"OpenAI Codex model discovery failed (HTTP {response.status_code}): "
            f"{response.text[:300]}"
        )
    data = response.json()
    items = data.get("models") if isinstance(data, dict) else None
    models = [_parse_model(item) for item in items] if isinstance(items, list) else []
    return [m for m in models if m is not None]
