"""HTTP/SSE client for `/api/chat`, shared by every eval runner."""

from __future__ import annotations

import json
import time
from typing import Any

import httpx

# Phrases the server or a provider emits when no real answer was produced.
OUTAGE_PHRASES: tuple[str, ...] = (
    "chưa thể hoàn tất câu trả lời tự động",
    "tạm gián đoạn",
    "hệ thống ai đang bận",
    "tạm thời không phản hồi",
)


def is_outage_reply(reply: str) -> bool:
    lower = reply.lower()
    return any(phrase in lower for phrase in OUTAGE_PHRASES)


async def create_session(client: httpx.AsyncClient, base_url: str) -> str:
    res = await client.post(
        f"{base_url}/api/chat/session",
        json={"lang": "vi"},
        headers={"Origin": base_url},
    )
    res.raise_for_status()
    data = res.json()
    return str(data.get("token") or data.get("sessionToken") or "")


def _to_output(data: dict[str, Any], fallback_reply: str = "") -> dict[str, Any]:
    return {
        "reply": str(data.get("reply") or data.get("answer") or fallback_reply),
        "handoffCard": data.get("handoffCard"),
        "sources": data.get("sources") or [],
        "model": data.get("model"),
        "toolsUsed": data.get("toolsUsed") or [],
    }


async def _read_sse(resp: httpx.Response, t0: float) -> tuple[dict[str, Any], int | None]:
    assembled = ""
    done: dict[str, Any] = {}
    ttft_ms: int | None = None
    event_name = ""
    async for line in resp.aiter_lines():
        if line.startswith("event:"):
            event_name = line[6:].strip()
            continue
        if not line.startswith("data:"):
            continue
        try:
            event = json.loads(line[5:].strip())
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        kind = event.get("type") or event_name
        if kind == "delta":
            chunk = event.get("text") if isinstance(event.get("text"), str) else event.get("delta")
            if isinstance(chunk, str):
                if ttft_ms is None:
                    ttft_ms = int((time.perf_counter() - t0) * 1000)
                assembled += chunk
        elif kind == "done":
            done = event
        elif kind == "error":
            raise RuntimeError(str(event.get("error") or "SSE error event"))
    return _to_output(done, assembled), ttft_ms


async def send_turn(
    client: httpx.AsyncClient,
    base_url: str,
    token: str,
    message: str,
    *,
    stream: bool = False,
    history: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Send one customer message. `history` is omitted from the body when None."""
    body: dict[str, Any] = {"message": message, "lang": "vi"}
    if history is not None:
        body["history"] = history
    headers = {"Authorization": f"Bearer {token}", "Origin": base_url}
    t0 = time.perf_counter()
    if stream:
        headers["Accept"] = "text/event-stream"
        async with client.stream(
            "POST", f"{base_url}/api/chat?stream=1", json=body, headers=headers
        ) as resp:
            resp.raise_for_status()
            output, ttft_ms = await _read_sse(resp, t0)
    else:
        resp = await client.post(f"{base_url}/api/chat", json=body, headers=headers)
        resp.raise_for_status()
        output, ttft_ms = _to_output(resp.json()), None
    latency_ms = int((time.perf_counter() - t0) * 1000)
    return {**output, "latencyMs": latency_ms, "ttftMs": ttft_ms or latency_ms}
