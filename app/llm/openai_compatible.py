"""OpenAI-compatible LLM adapter supporting /v1/chat/completions and /v1/responses."""

from __future__ import annotations

import json
import math
from collections.abc import AsyncIterator, Callable
from typing import Any, Literal

import httpx

from app.config import OpenAIWireApi
from app.llm.types import (
    LLMFinishReason,
    LLMMessage,
    LLMProviderError,
    LLMRequest,
    LLMResponse,
    LLMStreamChunk,
    LLMUsage,
    ToolCall,
    ToolDefinition,
)

DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
OpenAIProviderKind = Literal["openai-compatible", "openai"]


def _to_non_neg_int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    if not math.isfinite(value) or value < 0:
        return 0
    return int(value)


def normalize_openai_usage(raw: dict[str, Any] | None) -> LLMUsage:
    """Parse OpenAI Chat, OpenAI Responses, and DeepSeek cached token usage fields."""
    if not isinstance(raw, dict):
        return LLMUsage()
    input_tokens = _to_non_neg_int(raw.get("prompt_tokens") or raw.get("input_tokens") or 0)
    prompt_details = raw.get("prompt_tokens_details")
    input_details = raw.get("input_tokens_details")
    cached_raw = (
        (prompt_details.get("cached_tokens") if isinstance(prompt_details, dict) else None)
        or raw.get("prompt_cache_hit_tokens")
        or (input_details.get("cached_tokens") if isinstance(input_details, dict) else None)
        or 0
    )
    output_tokens = _to_non_neg_int(raw.get("completion_tokens") or raw.get("output_tokens") or 0)
    return LLMUsage(
        input_tokens=input_tokens,
        cached_input_tokens=_to_non_neg_int(cached_raw),
        output_tokens=output_tokens,
    )


def safe_parse_json_object(raw: str | dict[str, Any] | None) -> tuple[dict[str, Any], str | None]:
    """Parse tool call arguments safely into (dict, raw_arguments)."""
    if isinstance(raw, dict):
        return raw, json.dumps(raw, ensure_ascii=False)
    if not isinstance(raw, str):
        return {}, None
    trimmed = raw.strip()
    if not trimmed:
        return {}, raw
    try:
        value = json.loads(trimmed)
        if isinstance(value, dict):
            return value, raw
        return {}, raw
    except Exception:  # noqa: BLE001
        return {}, raw


def _build_chat_completions_url(base_url: str) -> str:
    cleaned = base_url.rstrip("/")
    if cleaned.endswith("/chat/completions"):
        return cleaned
    return f"{cleaned}/chat/completions"


def _build_responses_url(base_url: str) -> str:
    cleaned = base_url.rstrip("/")
    if cleaned.endswith("/responses"):
        return cleaned
    if cleaned.endswith("/chat/completions"):
        return f"{cleaned[: -len('/chat/completions')]}/responses"
    return f"{cleaned}/responses"


def _serialize_responses_input(messages: list[LLMMessage]) -> tuple[str, list[dict[str, Any]]]:
    system_parts: list[str] = []
    input_items: list[dict[str, Any]] = []

    for msg in messages:
        if msg.role == "system":
            if msg.content.strip():
                system_parts.append(msg.content)
            continue

        if msg.role == "user":
            content: list[dict[str, Any]] = [{"type": "input_text", "text": msg.content}]
            if msg.images:
                for img in msg.images:
                    content.append(
                        {
                            "type": "input_image",
                            "image_url": f"data:{img.mime_type};base64,{img.data}",
                            "detail": "auto",
                        }
                    )
            input_items.append({"type": "message", "role": "user", "content": content})
            continue

        if msg.role == "assistant":
            if msg.content:
                input_items.append(
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": msg.content}],
                    }
                )
            if msg.tool_calls:
                for tc in msg.tool_calls:
                    input_items.append(
                        {
                            "type": "function_call",
                            "call_id": tc.id,
                            "name": tc.name,
                            "arguments": (
                                tc.raw_arguments
                                if tc.raw_arguments is not None
                                else json.dumps(tc.arguments, ensure_ascii=False)
                            ),
                        }
                    )
            continue

        if msg.role == "tool":
            input_items.append(
                {
                    "type": "function_call_output",
                    "call_id": msg.tool_call_id or "",
                    "output": msg.content,
                }
            )

    instructions = "\n\n".join(system_parts) if system_parts else "You are a helpful assistant."
    return instructions, input_items


def _serialize_responses_tools(tools: list[ToolDefinition]) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "name": tool.name,
            "description": tool.description,
            "parameters": tool.parameters,
        }
        for tool in tools
    ]


def _parse_responses_object(
    obj: dict[str, Any],
    fallback_model: str,
    provider: OpenAIProviderKind,
) -> LLMResponse:
    text_parts: list[str] = []
    tool_calls: list[ToolCall] = []

    raw_output = obj.get("output")
    if isinstance(raw_output, list):
        for item in raw_output:
            if not isinstance(item, dict):
                continue
            item_type = item.get("type")
            if item_type == "message" and isinstance(item.get("content"), list):
                for part in item["content"]:
                    if (
                        isinstance(part, dict)
                        and isinstance(part.get("text"), str)
                        and part["text"]
                    ):
                        text_parts.append(part["text"])
            elif item_type == "function_call":
                name = str(item.get("name") or "")
                parsed, raw_args = safe_parse_json_object(item.get("arguments"))
                call_id = str(
                    item.get("call_id")
                    or item.get("id")
                    or f"call_{len(tool_calls)}_{name or 'tool'}"
                )
                tool_calls.append(
                    ToolCall(
                        id=call_id,
                        name=name,
                        arguments=parsed,
                        raw_arguments=raw_args,
                    )
                )

    content = "".join(text_parts) if text_parts else str(obj.get("output_text") or "")
    status = obj.get("status")
    if tool_calls:
        finish_reason: LLMFinishReason = "tool_calls"
    elif status == "incomplete":
        finish_reason = "length"
    elif status == "failed":
        finish_reason = "error"
    else:
        finish_reason = "stop"

    return LLMResponse(
        content=content,
        tool_calls=tool_calls,
        usage=normalize_openai_usage(obj.get("usage")),
        finish_reason=finish_reason,
        provider=provider,
        model=str(obj.get("model") or fallback_model),
    )


def _serialize_chat_messages(messages: list[LLMMessage]) -> list[dict[str, Any]]:
    serialized: list[dict[str, Any]] = []
    for msg in messages:
        if msg.role == "assistant":
            payload: dict[str, Any] = {
                "role": "assistant",
                "content": msg.content if msg.content else (None if msg.tool_calls else ""),
            }
            if msg.tool_calls:
                payload["tool_calls"] = [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.name,
                            "arguments": (
                                tc.raw_arguments
                                if tc.raw_arguments is not None
                                else json.dumps(
                                    tc.arguments, separators=(",", ":"), ensure_ascii=False
                                )
                            ),
                        },
                    }
                    for tc in msg.tool_calls
                ]
            serialized.append(payload)
            continue

        if msg.role == "tool":
            serialized.append(
                {
                    "role": "tool",
                    "tool_call_id": msg.tool_call_id or "",
                    "content": msg.content,
                }
            )
            continue

        if msg.role == "user" and msg.images:
            parts: list[dict[str, Any]] = []
            if msg.content:
                parts.append({"type": "text", "text": msg.content})
            for img in msg.images:
                parts.append(
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:{img.mime_type};base64,{img.data}",
                            "detail": "auto",
                        },
                    }
                )
            serialized.append({"role": "user", "content": parts})
            continue

        serialized.append({"role": msg.role, "content": msg.content})
    return serialized


def _serialize_chat_tools(tools: list[ToolDefinition]) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.parameters,
            },
        }
        for tool in tools
    ]


def _map_finish_reason(raw_reason: str | None, has_tool_calls: bool) -> LLMFinishReason:
    if has_tool_calls or raw_reason in ("tool_calls", "function_call"):
        return "tool_calls"
    if raw_reason == "length":
        return "length"
    if raw_reason == "content_filter":
        return "error"
    return "stop"


def _parse_chat_tool_calls(raw_calls: list[dict[str, Any]] | None) -> list[ToolCall]:
    if not raw_calls:
        return []
    out: list[ToolCall] = []
    for idx, tc in enumerate(raw_calls):
        fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
        name = str(fn.get("name") or "")
        parsed, raw_args = safe_parse_json_object(fn.get("arguments"))
        out.append(
            ToolCall(
                id=str(tc.get("id") or f"call_{idx}_{name or 'tool'}"),
                name=name,
                arguments=parsed,
                raw_arguments=raw_args,
            )
        )
    return out


class OpenAICompatibleAdapter:
    """Adapter for OpenAI-compatible proxies and native OpenAI (Chat + Responses APIs)."""

    def __init__(
        self,
        *,
        kind: OpenAIProviderKind = "openai-compatible",
        base_url: str | None = None,
        api_key: str | None = None,
        send_cache_key: bool | None = None,
        send_stream_options: bool = True,
        wire_api: OpenAIWireApi = "chat",
        extra_headers: dict[str, str] | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._kind: OpenAIProviderKind = kind
        self._wire_api: OpenAIWireApi = wire_api
        resolved_base = base_url or (DEFAULT_OPENAI_BASE_URL if kind == "openai" else None)
        if not resolved_base:
            raise ValueError(
                f"OpenAICompatibleAdapter ({kind}) requires base_url to be configured."
            )
        self._endpoint_url = (
            _build_responses_url(resolved_base)
            if wire_api == "responses"
            else _build_chat_completions_url(resolved_base)
        )
        self._api_key = api_key
        self._send_cache_key = (kind == "openai") if send_cache_key is None else send_cache_key
        self._send_stream_options = send_stream_options
        self._extra_headers = dict(extra_headers or {})
        self._http_client = http_client

    @property
    def kind(self) -> OpenAIProviderKind:
        return self._kind

    def _build_headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", **self._extra_headers}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def _build_chat_payload(self, req: LLMRequest, *, stream: bool) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": req.model,
            "messages": _serialize_chat_messages(req.messages),
            "max_tokens": req.max_tokens,
            "temperature": req.temperature,
            "stream": stream,
        }
        if stream and self._send_stream_options:
            payload["stream_options"] = {"include_usage": True}
        if req.tools:
            payload["tools"] = _serialize_chat_tools(req.tools)
            payload["tool_choice"] = "auto"
        if self._send_cache_key and req.cache_key:
            payload["prompt_cache_key"] = req.cache_key
        return payload

    def _build_responses_payload(self, req: LLMRequest, *, stream: bool) -> dict[str, Any]:
        instructions, input_items = _serialize_responses_input(req.messages)
        payload: dict[str, Any] = {
            "model": req.model,
            "instructions": instructions,
            "input": input_items,
            "store": False,
            "stream": stream,
        }
        if req.tools:
            payload["tools"] = _serialize_responses_tools(req.tools)
            payload["tool_choice"] = "auto"
        if self._send_cache_key and req.cache_key:
            payload["prompt_cache_key"] = req.cache_key
        return payload

    async def complete(self, req: LLMRequest) -> LLMResponse:
        if self._wire_api == "responses":
            return await self._complete_responses(req)

        timeout_s = (req.timeout_ms / 1000.0) if req.timeout_ms else 30.0
        owns_client = self._http_client is None
        client = self._http_client or httpx.AsyncClient(timeout=timeout_s)
        try:
            try:
                response = await client.post(
                    self._endpoint_url,
                    headers=self._build_headers(),
                    json=self._build_chat_payload(req, stream=False),
                    timeout=timeout_s,
                )
            except httpx.TimeoutException as exc:
                raise LLMProviderError(
                    f'LLM provider "{self._kind}" request failed: {exc}',
                    provider=self._kind,
                    model=req.model,
                    code="timeout",
                    retriable=True,
                    cause=exc,
                ) from exc
            except Exception as exc:  # noqa: BLE001
                raise LLMProviderError(
                    f'LLM provider "{self._kind}" request failed: {exc}',
                    provider=self._kind,
                    model=req.model,
                    code="network_error",
                    retriable=True,
                    cause=exc,
                ) from exc

            if response.status_code < 200 or response.status_code >= 300:
                raise LLMProviderError(
                    f'LLM provider "{self._kind}" returned HTTP {response.status_code}: {response.text[:400]}',
                    provider=self._kind,
                    model=req.model,
                    status=response.status_code,
                    retriable=True,
                )

            data = response.json()
            choices = data.get("choices") or []
            choice = choices[0] if choices else {}
            message = choice.get("message") if isinstance(choice, dict) else {}
            message = message if isinstance(message, dict) else {}
            tool_calls = _parse_chat_tool_calls(message.get("tool_calls"))
            return LLMResponse(
                content=str(message.get("content") or ""),
                tool_calls=tool_calls,
                usage=normalize_openai_usage(data.get("usage")),
                finish_reason=_map_finish_reason(choice.get("finish_reason"), bool(tool_calls)),
                provider=self._kind,
                model=str(data.get("model") or req.model),
            )
        finally:
            if owns_client:
                await client.aclose()

    async def _complete_responses(self, req: LLMRequest) -> LLMResponse:
        timeout_s = (req.timeout_ms / 1000.0) if req.timeout_ms else 30.0
        owns_client = self._http_client is None
        client = self._http_client or httpx.AsyncClient(timeout=timeout_s)
        try:
            try:
                async with client.stream(
                    "POST",
                    self._endpoint_url,
                    headers=self._build_headers(),
                    json=self._build_responses_payload(req, stream=True),
                    timeout=timeout_s,
                ) as response:
                    if response.status_code < 200 or response.status_code >= 300:
                        body_bytes = await response.aread()
                        err_text = body_bytes.decode("utf-8", errors="replace")[:400]
                        raise LLMProviderError(
                            f'LLM provider "{self._kind}" (responses) returned HTTP {response.status_code}: {err_text}',
                            provider=self._kind,
                            model=req.model,
                            status=response.status_code,
                            retriable=True,
                        )

                    content_type = response.headers.get("content-type", "").lower()
                    if "application/json" in content_type:
                        raw_bytes = await response.aread()
                        data = json.loads(raw_bytes.decode("utf-8"))
                        return _parse_responses_object(data, req.model, self._kind)

                    content_parts: list[str] = []
                    usage = LLMUsage()
                    finish_reason: LLMFinishReason = "stop"
                    resolved_model = req.model
                    tool_calls: list[ToolCall] = []

                    def on_meta(model_name: str) -> None:
                        nonlocal resolved_model
                        resolved_model = model_name

                    async for chunk in self._iter_responses_sse(response, on_meta=on_meta):
                        if chunk.type == "text" and chunk.delta:
                            content_parts.append(chunk.delta)
                        elif chunk.type == "tool_call" and chunk.tool_call:
                            tool_calls.append(chunk.tool_call)
                        elif chunk.type == "usage" and chunk.usage:
                            usage = chunk.usage
                        elif chunk.type == "done" and chunk.finish_reason:
                            finish_reason = chunk.finish_reason

                    return LLMResponse(
                        content="".join(content_parts),
                        tool_calls=tool_calls,
                        usage=usage,
                        finish_reason="tool_calls" if tool_calls else finish_reason,
                        provider=self._kind,
                        model=resolved_model,
                    )
            except LLMProviderError:
                raise
            except httpx.TimeoutException as exc:
                raise LLMProviderError(
                    f'LLM provider "{self._kind}" (responses) request failed: {exc}',
                    provider=self._kind,
                    model=req.model,
                    code="timeout",
                    retriable=True,
                    cause=exc,
                ) from exc
            except Exception as exc:  # noqa: BLE001
                raise LLMProviderError(
                    f'LLM provider "{self._kind}" (responses) request failed: {exc}',
                    provider=self._kind,
                    model=req.model,
                    code="network_error",
                    retriable=True,
                    cause=exc,
                ) from exc
        finally:
            if owns_client:
                await client.aclose()

    async def _iter_responses_sse(
        self,
        response: httpx.Response,
        *,
        on_meta: Callable[[str], None] | None = None,
    ) -> AsyncIterator[LLMStreamChunk]:
        yielded_text = False
        final_status: str | None = None
        fn_builders: dict[str, dict[str, Any]] = {}
        next_order = 0

        def handle_event(data_str: str) -> list[LLMStreamChunk]:
            nonlocal yielded_text, final_status, next_order
            out: list[LLMStreamChunk] = []
            try:
                evt = json.loads(data_str)
            except Exception:  # noqa: BLE001
                return out
            if not isinstance(evt, dict):
                return out

            resp_obj = evt.get("response")
            if isinstance(resp_obj, dict) and isinstance(resp_obj.get("model"), str) and on_meta:
                on_meta(resp_obj["model"])

            evt_type = evt.get("type")
            if evt_type == "response.output_text.delta":
                delta = evt.get("delta")
                if isinstance(delta, str) and delta:
                    yielded_text = True
                    out.append(LLMStreamChunk(type="text", delta=delta))
            elif evt_type == "response.output_item.added":
                item = evt.get("item")
                if isinstance(item, dict) and item.get("type") == "function_call":
                    key = str(
                        item.get("id")
                        or item.get("call_id")
                        or f"idx_{evt.get('output_index', next_order)}"
                    )
                    if key not in fn_builders:
                        order = evt.get("output_index")
                        if not isinstance(order, int):
                            order = next_order
                            next_order += 1
                        fn_builders[key] = {
                            "order": order,
                            "call_id": str(item.get("call_id") or item.get("id") or key),
                            "name": str(item.get("name") or ""),
                            "raw_arguments": str(item.get("arguments"))
                            if isinstance(item.get("arguments"), str)
                            else "",
                        }
            elif evt_type == "response.function_call_arguments.delta":
                key = str(
                    evt.get("item_id") or evt.get("call_id") or f"idx_{evt.get('output_index', 0)}"
                )
                existing = fn_builders.get(key)
                if existing is None:
                    order = evt.get("output_index")
                    if not isinstance(order, int):
                        order = next_order
                        next_order += 1
                    existing = {
                        "order": order,
                        "call_id": str(evt.get("call_id") or key),
                        "name": str(evt.get("name") or ""),
                        "raw_arguments": "",
                    }
                    fn_builders[key] = existing
                if isinstance(evt.get("delta"), str):
                    existing["raw_arguments"] += evt["delta"]
            elif evt_type == "response.function_call_arguments.done":
                key = str(
                    evt.get("item_id") or evt.get("call_id") or f"idx_{evt.get('output_index', 0)}"
                )
                existing = fn_builders.get(key)
                if existing is None:
                    order = evt.get("output_index")
                    if not isinstance(order, int):
                        order = next_order
                        next_order += 1
                    existing = {
                        "order": order,
                        "call_id": str(evt.get("call_id") or key),
                        "name": str(evt.get("name") or ""),
                        "raw_arguments": "",
                    }
                    fn_builders[key] = existing
                if isinstance(evt.get("arguments"), str):
                    existing["raw_arguments"] = evt["arguments"]
                if evt.get("name"):
                    existing["name"] = str(evt["name"])
            elif evt_type == "response.output_item.done":
                item = evt.get("item")
                if isinstance(item, dict) and item.get("type") == "function_call":
                    key = str(
                        item.get("id")
                        or item.get("call_id")
                        or f"idx_{evt.get('output_index', next_order)}"
                    )
                    existing = fn_builders.get(key)
                    if existing is None:
                        order = evt.get("output_index")
                        if not isinstance(order, int):
                            order = next_order
                            next_order += 1
                        existing = {
                            "order": order,
                            "call_id": str(item.get("call_id") or item.get("id") or key),
                            "name": str(item.get("name") or ""),
                            "raw_arguments": "",
                        }
                        fn_builders[key] = existing
                    if item.get("call_id"):
                        existing["call_id"] = str(item["call_id"])
                    if item.get("name"):
                        existing["name"] = str(item["name"])
                    if isinstance(item.get("arguments"), str) and item["arguments"]:
                        existing["raw_arguments"] = item["arguments"]
            elif evt_type in (
                "response.completed",
                "response.incomplete",
                "response.failed",
            ) and isinstance(resp_obj, dict):
                final_status = resp_obj.get("status") or (
                    "incomplete" if evt_type == "response.incomplete" else None
                )
                if resp_obj.get("usage"):
                    out.append(
                        LLMStreamChunk(
                            type="usage",
                            usage=normalize_openai_usage(resp_obj.get("usage")),
                        )
                    )
                if not yielded_text or not fn_builders:
                    fallback = _parse_responses_object(resp_obj, "", self._kind)
                    if not yielded_text and fallback.content:
                        yielded_text = True
                        out.append(LLMStreamChunk(type="text", delta=fallback.content))
                    if not fn_builders and fallback.tool_calls:
                        for tc in fallback.tool_calls:
                            fn_builders[tc.id] = {
                                "order": next_order,
                                "call_id": tc.id,
                                "name": tc.name,
                                "raw_arguments": (
                                    tc.raw_arguments
                                    if tc.raw_arguments is not None
                                    else json.dumps(tc.arguments, ensure_ascii=False)
                                ),
                            }
                            next_order += 1
            return out

        async for raw_line in response.aiter_lines():
            line = raw_line.strip()
            if not line or not line.startswith("data:"):
                continue
            data_str = line[5:].strip()
            if not data_str or data_str == "[DONE]":
                continue
            for chunk in handle_event(data_str):
                yield chunk

        ordered_builders = sorted(fn_builders.values(), key=lambda b: b["order"])
        ordered_calls: list[ToolCall] = []
        for idx, b in enumerate(ordered_builders):
            parsed, raw_args = safe_parse_json_object(b["raw_arguments"])
            tc = ToolCall(
                id=b["call_id"] or f"call_{idx}_{b['name'] or 'tool'}",
                name=b["name"],
                arguments=parsed,
                raw_arguments=raw_args,
            )
            ordered_calls.append(tc)
            yield LLMStreamChunk(type="tool_call", tool_call=tc)

        if ordered_calls:
            fr: LLMFinishReason = "tool_calls"
        elif final_status == "incomplete":
            fr = "length"
        elif final_status == "failed":
            fr = "error"
        else:
            fr = "stop"
        yield LLMStreamChunk(type="done", finish_reason=fr)

    async def stream(self, req: LLMRequest) -> AsyncIterator[LLMStreamChunk]:
        timeout_s = (req.timeout_ms / 1000.0) if req.timeout_ms else 30.0
        owns_client = self._http_client is None
        client = self._http_client or httpx.AsyncClient(timeout=timeout_s)
        try:
            payload = (
                self._build_responses_payload(req, stream=True)
                if self._wire_api == "responses"
                else self._build_chat_payload(req, stream=True)
            )
            async with client.stream(
                "POST",
                self._endpoint_url,
                headers=self._build_headers(),
                json=payload,
                timeout=timeout_s,
            ) as response:
                if response.status_code < 200 or response.status_code >= 300:
                    body_bytes = await response.aread()
                    err_text = body_bytes.decode("utf-8", errors="replace")[:400]
                    raise RuntimeError(
                        f'LLM provider "{self._kind}" streaming request returned HTTP '
                        f"{response.status_code}: {err_text}"
                    )

                if self._wire_api == "responses":
                    async for chunk in self._iter_responses_sse(response):
                        yield chunk
                    return

                last_finish_reason: str | None = None
                tool_builders: dict[int, dict[str, str]] = {}

                async for raw_line in response.aiter_lines():
                    line = raw_line.strip()
                    if not line or line.startswith(":") or not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if not data_str:
                        continue
                    if data_str == "[DONE]":
                        break

                    try:
                        parsed = json.loads(data_str)
                    except Exception:  # noqa: BLE001
                        continue
                    if not isinstance(parsed, dict):
                        continue

                    if parsed.get("usage"):
                        yield LLMStreamChunk(
                            type="usage",
                            usage=normalize_openai_usage(parsed.get("usage")),
                        )

                    choices = parsed.get("choices") or []
                    if not choices:
                        continue
                    choice = choices[0]
                    if not isinstance(choice, dict):
                        continue

                    if choice.get("finish_reason"):
                        last_finish_reason = str(choice["finish_reason"])

                    delta = choice.get("delta")
                    if not isinstance(delta, dict):
                        continue

                    text_delta = delta.get("content")
                    if isinstance(text_delta, str) and text_delta:
                        yield LLMStreamChunk(type="text", delta=text_delta)

                    delta_calls = delta.get("tool_calls")
                    if isinstance(delta_calls, list):
                        for tc in delta_calls:
                            if not isinstance(tc, dict):
                                continue
                            idx = int(tc.get("index", 0))
                            existing = tool_builders.setdefault(
                                idx, {"id": "", "name": "", "raw_arguments": ""}
                            )
                            if tc.get("id"):
                                existing["id"] = str(tc["id"])
                            fn = tc.get("function")
                            if isinstance(fn, dict):
                                if fn.get("name"):
                                    existing["name"] += str(fn["name"])
                                args_part = fn.get("arguments")
                                if isinstance(args_part, str):
                                    existing["raw_arguments"] += args_part
                                elif isinstance(args_part, dict):
                                    existing["raw_arguments"] = json.dumps(
                                        args_part, ensure_ascii=False
                                    )

                ordered_calls: list[ToolCall] = []
                for idx in sorted(tool_builders.keys()):
                    b = tool_builders[idx]
                    parsed_args, raw_args = safe_parse_json_object(b["raw_arguments"])
                    tc = ToolCall(
                        id=b["id"] or f"call_{idx}_{b['name'] or 'tool'}",
                        name=b["name"],
                        arguments=parsed_args,
                        raw_arguments=raw_args,
                    )
                    ordered_calls.append(tc)
                    yield LLMStreamChunk(type="tool_call", tool_call=tc)

                yield LLMStreamChunk(
                    type="done",
                    finish_reason=_map_finish_reason(last_finish_reason, bool(ordered_calls)),
                )
        finally:
            if owns_client:
                await client.aclose()
