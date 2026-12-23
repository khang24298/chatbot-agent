"""Shared FastAPI route state and helpers."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from fastapi import Request
from fastapi.responses import JSONResponse

from app.agent.loop import SupportAgentDeps, create_support_agent_deps
from app.config import AppConfig
from app.identity.admin import ENV_OWNER, Permission, authenticate_admin_key
from app.llm.embeddings import create_embedding_adapter
from app.llm.types import EmbeddingAdapter
from app.security.middleware import extract_bearer_token, verify_admin_auth
from app.storage.db import Database
from app.storage.kv_store import KVStore
from app.storage.vector_store import VectorStore

AgentDepsFactory = Callable[
    [AppConfig, Database, KVStore, VectorStore, Callable[[Awaitable[Any]], None]],
    SupportAgentDeps,
]


@dataclass
class AppRuntime:
    config: AppConfig
    db: Database
    kv: KVStore
    vector_store: VectorStore
    embeddings: EmbeddingAdapter | None = None
    http_client: httpx.AsyncClient | None = None
    agent_deps_factory: AgentDepsFactory | None = None
    now: Callable[[], datetime] | None = None
    static_dir: Path = field(default_factory=lambda: Path(__file__).resolve().parents[2] / "static")
    _bg_tasks: set[asyncio.Task[Any]] = field(default_factory=set)

    def now_dt(self) -> datetime:
        return self.now() if self.now is not None else datetime.now(UTC)

    def now_ms(self) -> int:
        return int(self.now_dt().timestamp() * 1000)

    def get_embeddings(self) -> EmbeddingAdapter:
        if self.embeddings is None:
            self.embeddings = create_embedding_adapter(
                self.config,
                http_client=self.http_client,
            )
        return self.embeddings

    def schedule_background(self, coro: Awaitable[Any]) -> None:
        async def _safe() -> None:
            with contextlib.suppress(Exception):
                await coro

        task = asyncio.create_task(_safe())
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    def build_agent_deps(self) -> SupportAgentDeps:
        if self.agent_deps_factory is not None:
            return self.agent_deps_factory(
                self.config,
                self.db,
                self.kv,
                self.vector_store,
                self.schedule_background,
            )
        return create_support_agent_deps(
            db=self.db,
            kv=self.kv,
            vector_store=self.vector_store,
            config=self.config,
            embeddings=self.get_embeddings(),
            wait_until=self.schedule_background,
            http_client=self.http_client,
            now=self.now,
        )


def get_runtime(request: Request) -> AppRuntime:
    return request.app.state.runtime


async def authorize_admin(
    request: Request, permission: Permission, *, audit_read: bool = False
) -> JSONResponse | None:
    """The one gate for /api/admin/*: identify the caller and require `permission`.

    Writes are audited, allowed or denied; `audit_read` also records a read of personal data.
    On success the caller is in `request.state.admin_actor`.
    """
    rt = get_runtime(request)
    if not rt.config.admin_api_key:
        return JSONResponse({"error": "ADMIN_API_KEY is not configured"}, status_code=503)

    header = request.headers.get("authorization")
    if verify_admin_auth(header, rt.config.admin_api_key):
        actor = ENV_OWNER
    else:
        token = extract_bearer_token(header)
        found = await authenticate_admin_key(rt.db, token, now=rt.now_dt()) if token else None
        if found is None:
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        actor = found

    request.state.admin_actor = actor
    request.state.admin_audit = audit_read or request.method not in ("GET", "HEAD", "OPTIONS")
    if not actor.can(permission):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    return None


def set_audit_target(request: Request, target: str) -> None:
    """Name what was acted on when the request path alone does not."""
    request.state.admin_audit_target = target
