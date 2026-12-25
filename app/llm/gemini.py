"""Google AI Studio Gemini REST API adapter (parity with src/llm/gemini.ts)."""

from __future__ import annotations

import json
import math
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import quote

import httpx

from app.llm.effort_fallback import complete_with_effort_fallback
from app.llm.reasoning import gemini_thinking, with_thinking_room
from app.llm.types import (
    LLMFinishReason,
    LLMMessage,
    LLMProviderError,
    LLMRequest,
    LLMResponse,
    LLMStreamChunk,
    LLMUsage,
    ProviderKind,
    ToolCall,
    ToolDefinition,
)

DEFAULT_GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"


def _to_non_neg_int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    if not math.isfinite(value) or value < 0:
        return 0
    return int(value)


def normalize_gemini_usage(meta: dict[str, Any] | None) -> LLMUsage:
    if not isinstance(meta, dict):
        return LLMUsage()
    cand = _to_non_neg_int(meta.get("candidatesTokenCount") or 0)
    thoughts = _to_non_neg_int(meta.get("thoughtsTokenCount") or 0)
    return LLMUsage(
        input_tokens=_to_non_neg_int(meta.get("promptTokenCount") or 0),
        cached_input_tokens=_to_non_neg_int(meta.get("cachedContentTokenCount") or 0),
        output_tokens=cand + thoughts,
    )


def _sanitize_schema_for_gemini(schema: Any) -> Any:
    if isinstance(schema, list):
        return [_sanitize_schema_for_gemini(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    return {
        k: _sanitize_schema_for_gemini(v)
        for k, v in schema.items()
        if k not in ("$schema", "additionalProperties")
    }


def _parse_tool_response_payload(content: str) -> dict[str, Any]:
    trimmed = content.strip()
    if not trimmed:
        return {"result": ""}
    try:
        parsed = json.loads(trimmed)
        if isinstance(parsed, dict):
            return parsed
        return {"result": parsed}
    except Exception:  # noqa: BLE001
        return {"result": content}


def _build_gemini_contents(
    messages: list[LLMMessage],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    system_parts: list[dict[str, Any]] = []
    contents: list[dict[str, Any]] = []
    tool_name_by_call_id: dict[str, str] = {}

    def push_content(role: str, parts: list[dict[str, Any]]) -> None:
        if not parts:
            return
        if contents and contents[-1]["role"] == role:
            contents[-1]["parts"].extend(parts)
            return
        contents.append({"role": role, "parts": parts})

    for msg in messages:
        if msg.role == "system":
            if msg.content:
                system_parts.append({"text": msg.content})
            continue

        if msg.role == "user":
            parts: list[dict[str, Any]] = []
            if msg.content or not msg.images:
                parts.append({"text": msg.content})
            if msg.images:
                for img in msg.images:
                    parts.append(
                        {
                            "inlineData": {
                                "mimeType": img.mime_type,
                                "data": img.data,
                            }
                        }
                    )
            push_content("user", parts)
            continue

        if msg.role == "assistant":
            parts = []
            if msg.content:
                parts.append({"text": msg.content})
            if msg.tool_calls:
                for tc in msg.tool_calls:
                    tool_name_by_call_id[tc.id] = tc.name
                    fc_part: dict[str, Any] = {
                        "functionCall": {
                            "name": tc.name,
                            "args": tc.arguments or {},
                        }
                    }
                    if tc.thought_signature:
                        fc_part["thoughtSignature"] = tc.thought_signature
                    parts.append(fc_part)
            push_content("model", parts)
            continue

        if msg.role == "tool":
            resolved_name = (
                msg.tool_name
                or (tool_name_by_call_id.get(msg.tool_call_id) if msg.tool_call_id else None)
                or "tool"
            )
            push_content(
                "user",
                [
                    {
                        "functionResponse": {
                            "name": resolved_name,
                            "response": _parse_tool_response_payload(msg.content),
                        }
                    }
                ],
            )

    return system_parts, contents


def _serialize_gemini_tools(tools: list[ToolDefinition]) -> list[dict[str, Any]]:
    return [
        {
            "functionDeclarations": [
                {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": _sanitize_schema_for_gemini(tool.parameters),
                }
                for tool in tools
            ]
        }
    ]


def _map_gemini_finish_reason(raw_reason: str | None, has_tool_calls: bool) -> LLMFinishReason:
    if has_tool_calls:
        return "tool_calls"
    if raw_reason == "MAX_TOKENS":
        return "length"
    if raw_reason in (
        "SAFETY",
        "RECITATION",
        "BLOCKLIST",
        "PROHIBITED_CONTENT",
        "MALFORMED_FUNCTION_CALL",
    ):
        return "error"
    return "stop"


def _extract_parts(
    parts: list[dict[str, Any]] | None,
    tool_call_offset: int = 0,
) -> tuple[str, list[ToolCall]]:
    text_chunks: list[str] = []
    tool_calls: list[ToolCall] = []
    if not parts:
        return "", tool_calls

    for part in parts:
        if not isinstance(part, dict):
            continue
        if part.get("thought"):
            continue
        if isinstance(part.get("text"), str):
            text_chunks.append(part["text"])
        fc = part.get("functionCall")
        if isinstance(fc, dict) and fc.get("name"):
            name = str(fc["name"])
            raw_args = fc.get("args")
            args = raw_args if isinstance(raw_args, dict) else {}
            call_idx = tool_call_offset + len(tool_calls)
            raw_sig = part.get("thoughtSignature") or part.get("thought_signature")
            thought_sig = str(raw_sig) if isinstance(raw_sig, str) and raw_sig else None
            tool_calls.append(
                ToolCall(
                    id=str(fc.get("id") or f"gemini_call_{call_idx}_{name}"),
                    name=name,
                    arguments=args,
                    raw_arguments=json.dumps(args, separators=(",", ":"), ensure_ascii=False),
                    thought_signature=thought_sig,
                )
            )

    return "".join(text_chunks), tool_calls


class GeminiAdapter:
    """Google AI Studio Gemini REST API adapter."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str | None = None,
        cached_content_name: str | None = None,
        cached_content_by_key: dict[str, str] | None = None,
        extra_headers: dict[str, str] | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        if not api_key:
            raise ValueError("GeminiAdapter requires api_key to be configured.")
        self._api_key = api_key
        self._base_url = (base_url or DEFAULT_GEMINI_BASE_URL).rstrip("/")
        self._cached_content_name = cached_content_name
        self._cached_content_by_key = dict(cached_content_by_key or {})
        self._extra_headers = dict(extra_headers or {})
        self._http_client = http_client

    @property
    def kind(self) -> ProviderKind:
        return "gemini"

    def _resolve_cached_content(self, cache_key: str | None) -> str | None:
        if cache_key and cache_key in self._cached_content_by_key:
            return self._cached_content_by_key[cache_key]
        return self._cached_content_name

    def _build_endpoint(self, model: str, *, streaming: bool) -> str:
        clean_model = model[7:] if model.startswith("models/") else model
        method = "streamGenerateContent?alt=sse" if streaming else "generateContent"
        return f"{self._base_url}/models/{quote(clean_model, safe='')}:{method}"

    def _build_payload(self, req: LLMRequest) -> dict[str, Any]:
        system_parts, contents = _build_gemini_contents(req.messages)
        explicit_cached = self._resolve_cached_content(req.cache_key)

        thinking = gemini_thinking(req.model, req.reasoning_effort, req.suggested_effort)

        payload: dict[str, Any] = {
            "contents": contents,
            "generationConfig": {
                "maxOutputTokens": with_thinking_room(
                    req.max_tokens, thinking.effort if thinking else None
                ),
                "temperature": req.temperature,
            },
        }
        if thinking:
            payload["generationConfig"]["thinkingConfig"] = thinking.fields
        if explicit_cached:
            payload["cachedContent"] = explicit_cached
        else:
            if system_parts:
                payload["systemInstruction"] = {"parts": system_parts}
            if req.tools:
                payload["tools"] = _serialize_gemini_tools(req.tools)
        return payload

    def _build_headers(self) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "x-goog-api-key": self._api_key,
            **self._extra_headers,
        }

    async def complete(self, req: LLMRequest) -> LLMResponse:
        return await complete_with_effort_fallback(self._complete, req, scope=self._base_url)

    async def _complete(self, req: LLMRequest) -> LLMResponse:
        timeout_s = (req.timeout_ms / 1000.0) if req.timeout_ms else 30.0
        owns_client = self._http_client is None
        client = self._http_client or httpx.AsyncClient(timeout=timeout_s)
        try:
            try:
                response = await client.post(
                    self._build_endpoint(req.model, streaming=False),
                    headers=self._build_headers(),
                    json=self._build_payload(req),
                    timeout=timeout_s,
                )
            except httpx.TimeoutException as exc:
                raise LLMProviderError(
                    f'LLM provider "gemini" request failed: {exc}',
                    provider="gemini",
                    model=req.model,
                    code="timeout",
                    retriable=True,
                    cause=exc,
                ) from exc
            except Exception as exc:  # noqa: BLE001
                raise LLMProviderError(
                    f'LLM provider "gemini" request failed: {exc}',
                    provider="gemini",
                    model=req.model,
                    code="network_error",
                    retriable=True,
                    cause=exc,
                ) from exc

            if response.status_code < 200 or response.status_code >= 300:
                raise LLMProviderError(
                    f'LLM provider "gemini" returned HTTP {response.status_code}: {response.text[:400]}',
                    provider="gemini",
                    model=req.model,
                    status=response.status_code,
                    retriable=True,
                )

            data = response.json()
            candidates = data.get("candidates") or []
            candidate = candidates[0] if candidates else {}
            parts = (
                (candidate.get("content") or {}).get("parts")
                if isinstance(candidate, dict)
                else None
            )
            text, tool_calls = _extract_parts(parts)
            return LLMResponse(
                content=text,
                tool_calls=tool_calls,
                usage=normalize_gemini_usage(data.get("usageMetadata")),
                finish_reason=_map_gemini_finish_reason(
                    candidate.get("finishReason") if isinstance(candidate, dict) else None,
                    bool(tool_calls),
                ),
                provider="gemini",
                model=str(data.get("modelVersion") or req.model),
            )
        finally:
            if owns_client:
                await client.aclose()

    async def stream(self, req: LLMRequest) -> AsyncIterator[LLMStreamChunk]:
        timeout_s = (req.timeout_ms / 1000.0) if req.timeout_ms else 30.0
        owns_client = self._http_client is None
        client = self._http_client or httpx.AsyncClient(timeout=timeout_s)
        try:
            async with client.stream(
                "POST",
                self._endpoint_url_stream(req.model),
                headers=self._build_headers(),
                json=self._build_payload(req),
                timeout=timeout_s,
            ) as response:
                if response.status_code < 200 or response.status_code >= 300:
                    body_bytes = await response.aread()
                    err_text = body_bytes.decode("utf-8", errors="replace")[:400]
                    raise RuntimeError(
                        f'LLM provider "gemini" streaming request returned HTTP '
                        f"{response.status_code}: {err_text}"
                    )

                tool_call_count = 0
                last_finish_reason: str | None = None
                last_usage: LLMUsage | None = None

                async for raw_line in response.aiter_lines():
                    line = raw_line.strip()
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if not data_str or data_str == "[DONE]":
                        continue
                    try:
                        payload = json.loads(data_str)
                    except Exception:  # noqa: BLE001
                        continue
                    if not isinstance(payload, dict):
                        continue

                    if payload.get("usageMetadata"):
                        last_usage = normalize_gemini_usage(payload.get("usageMetadata"))

                    candidates = payload.get("candidates") or []
                    if not candidates or not isinstance(candidates[0], dict):
                        continue
                    candidate = candidates[0]
                    if candidate.get("finishReason"):
                        last_finish_reason = str(candidate["finishReason"])

                    parts = (candidate.get("content") or {}).get("parts")
                    text, tool_calls = _extract_parts(parts, tool_call_offset=tool_call_count)
                    if text:
                        yield LLMStreamChunk(type="text", delta=text)
                    for tc in tool_calls:
                        tool_call_count += 1
                        yield LLMStreamChunk(type="tool_call", tool_call=tc)

                if last_usage is not None:
                    yield LLMStreamChunk(type="usage", usage=last_usage)
                yield LLMStreamChunk(
                    type="done",
                    finish_reason=_map_gemini_finish_reason(
                        last_finish_reason, tool_call_count > 0
                    ),
                )
        finally:
            if owns_client:
                await client.aclose()

    def _endpoint_url_stream(self, model: str) -> str:
        return self._build_endpoint(model, streaming=True)
