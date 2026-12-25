"""Loading customers' pictures. Shared by adapters."""

from __future__ import annotations

import base64
from collections.abc import Mapping
from typing import Literal

import httpx

from app.llm.types import ImageAttachment

# Enough for a full-size screenshot; the picture goes to the model as base64.
MAX_IMAGE_BYTES = 4_000_000
IMAGE_TIMEOUT_SECONDS = 10.0


def _detect_type(data: bytes) -> Literal["image/jpeg", "image/png", "image/webp"] | None:
    """By content: the server's Content-Type is not always right."""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG"):
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


async def download_image(
    http: httpx.AsyncClient, url: str, headers: Mapping[str, str] | None = None
) -> ImageAttachment:
    """Raises ValueError or httpx.HTTPError when there is no picture the model can read."""
    if not url.startswith("https://"):
        raise ValueError("image: not an https address")
    data = bytearray()
    async with http.stream(
        "GET", url, headers=dict(headers or {}), timeout=IMAGE_TIMEOUT_SECONDS
    ) as response:
        if response.status_code != 200:
            raise ValueError(f"image: HTTP {response.status_code}")
        async for part in response.aiter_bytes():
            data += part
            if len(data) > MAX_IMAGE_BYTES:
                raise ValueError("image: too large")
    mime_type = _detect_type(bytes(data))
    if mime_type is None:
        raise ValueError("image: unknown format")
    return ImageAttachment(mime_type=mime_type, data=base64.b64encode(data).decode("ascii"))
