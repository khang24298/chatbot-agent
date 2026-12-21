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
from app.llm.embeddings import create_embedding_adapter
from app.llm.types import EmbeddingAdapter
from app.security.middleware import verify_admin_auth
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


def check_admin_auth(request: Request, config: AppConfig) -> JSONResponse | None:
    if not config.admin_api_key:
        return JSONResponse({"error": "ADMIN_API_KEY is not configured"}, status_code=503)
    if not verify_admin_auth(request.headers.get("authorization"), config.admin_api_key):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    return None
