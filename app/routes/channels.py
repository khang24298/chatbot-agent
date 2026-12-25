"""Webhook that chat channels call, and the lifetime of the worker that answers."""

from __future__ import annotations

import contextlib
import logging
from collections.abc import AsyncIterator

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response

from app.channels.base import WebhookRejected, WebhookRequest
from app.channels.store import get_connection
from app.channels.worker import ChannelWorker
from app.routes import get_runtime

logger = logging.getLogger(__name__)

# Channels send links to pictures, not the pictures.
MAX_WEBHOOK_BYTES = 1_000_000


@contextlib.asynccontextmanager
async def _run_worker(app: FastAPI) -> AsyncIterator[None]:
    worker: ChannelWorker = app.state.channel_worker
    worker.start()
    try:
        yield
    finally:
        await worker.stop()


router = APIRouter(lifespan=_run_worker)


def get_worker(request: Request) -> ChannelWorker:
    return request.app.state.channel_worker


async def _read_body(request: Request) -> bytes | None:
    body = bytearray()
    async for part in request.stream():
        body += part
        if len(body) > MAX_WEBHOOK_BYTES:
            return None
    return bytes(body)


# GET is for channels that check the address before they use it.
@router.api_route("/api/channels/{connection_id}/webhook", methods=["GET", "POST"])
async def channel_webhook(request: Request, connection_id: str) -> Response:
    rt, worker = get_runtime(request), get_worker(request)
    connection = await get_connection(rt.db, connection_id)
    adapter = worker.registry.get(connection.adapter) if connection else None
    if connection is None or adapter is None:
        return JSONResponse({"error": "Not found"}, status_code=404)
    if not connection.enabled:
        return JSONResponse({"error": "Channel is disabled"}, status_code=503)

    body = await _read_body(request)
    if body is None:
        return JSONResponse({"error": "Payload too large"}, status_code=413)
    try:
        result = adapter.receive(
            worker.context_for(connection),
            WebhookRequest(
                method=request.method,
                headers={name.lower(): value for name, value in request.headers.items()},
                query=dict(request.query_params),
                body=body,
            ),
        )
    except WebhookRejected as exc:
        return JSONResponse({"error": str(exc)}, status_code=exc.status)
    except Exception:  # noqa: BLE001
        # Not confirmed, so the channel delivers the event again.
        logger.exception("channels: webhook of %s failed", connection_id)
        return JSONResponse({"error": "Internal error"}, status_code=500)

    # Stored before the channel gets its answer: from here on the message cannot be lost.
    await worker.receive(connection, result.messages, public_url=str(request.base_url).rstrip("/"))
    if isinstance(result.body, str):
        return PlainTextResponse(result.body)
    return JSONResponse(result.body)
