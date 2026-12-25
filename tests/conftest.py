"""Shared pytest fixtures: in-memory SQLite DB, FakeKVStore, FakeEmbeddingAdapter, factories."""

from __future__ import annotations

import hashlib
import math
import time
from collections.abc import AsyncIterator, Callable

import pytest
import pytest_asyncio

from app.config import AppConfig, parse_config
from app.decision.router import DECISION_BREAKER
from app.llm.effort_fallback import clear_rejected_efforts
from app.llm.secret_vault import clear_vault_cache
from app.llm.types import RetrievedChunk
from app.storage.db import Database
from app.storage.kv_store import KVStore
from app.storage.vector_store import SQLiteNumpyVectorStore
from app.tools.web_search import WEB_SEARCH_BREAKER


class FakeKVStore(KVStore):
    """In-memory deterministic KVStore with injectable clock for unit tests."""

    def __init__(self, now_ms: Callable[[], int] | None = None) -> None:
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self.store: dict[tuple[str, str], tuple[str, int | None]] = {}

    async def get(self, namespace: str, key: str) -> str | None:
        item = self.store.get((namespace, key))
        if item is None:
            return None
        value, expires_at = item
        if expires_at is not None and expires_at <= self._now_ms():
            self.store.pop((namespace, key), None)
            return None
        return value

    async def put(
        self,
        namespace: str,
        key: str,
        value: str,
        ttl_seconds: int | None = None,
    ) -> None:
        expires_at = self._now_ms() + int(ttl_seconds * 1000) if ttl_seconds is not None else None
        self.store[(namespace, key)] = (value, expires_at)

    async def delete(self, namespace: str, key: str) -> None:
        self.store.pop((namespace, key), None)

    async def cleanup_expired(self) -> int:
        now = self._now_ms()
        expired = [k for k, (_, exp) in self.store.items() if exp is not None and exp <= now]
        for k in expired:
            del self.store[k]
        return len(expired)


class FakeEmbeddingAdapter:
    """Deterministic hash-based embedding adapter (no ONNX download needed in unit tests)."""

    def __init__(self, dimensions: int = 8, model: str = "fake-embed-v1") -> None:
        self._provider = "fake"
        self._model = model
        self._dimensions = dimensions

    @property
    def provider(self) -> str:
        return self._provider

    @property
    def model(self) -> str:
        return self._model

    @property
    def dimensions(self) -> int:
        return self._dimensions

    def _vectorize(self, text: str) -> list[float]:
        digest = hashlib.sha256(text.encode("utf-8")).digest()
        raw = [((digest[i % len(digest)] / 127.5) - 1.0) for i in range(self._dimensions)]
        norm = math.sqrt(sum(v * v for v in raw)) or 1.0
        return [v / norm for v in raw]

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._vectorize(t) for t in texts]

    async def embed_one(self, text: str) -> list[float]:
        return self._vectorize(text)


def make_test_config(**overrides: str | None) -> AppConfig:
    """Factory for AppConfig with safe test defaults."""
    base: dict[str, str | None] = {
        "DATABASE_PATH": ":memory:",
        "LLM_PROVIDER": "openai-compatible",
        "LLM_BASE_URL": "https://mock.local/v1",
        "LLM_API_KEY": "nvapi-env-secret-123456",
        "LLM_MODEL": "test-model",
        "ADMIN_API_KEY": "super-secret-admin-key",
        "SESSION_HMAC_SECRET": "test-hmac-secret-value",
        "SECRETS_ENCRYPTION_KEY": "test-vault-encryption-key",
        "ALLOWED_ORIGINS": "https://local-mcp.vietclans.org,http://localhost:3000",
        "RATE_LIMIT_PER_10_MIN": "15",
        "RATE_LIMIT_PER_DAY": "40",
        "DAILY_TOKEN_BUDGET": "10000",
        "TURN_UNDERSTANDING_LLM": "false",
    }
    base.update(overrides)
    return parse_config(base)


def make_retrieved_chunk(
    *,
    chunk_id: str = "chunk_1",
    source_id: str = "src_1",
    doc_id: str = "pricing",
    lang: str = "vi",
    category: str = "pricing",
    title: str = "Bảng giá",
    content: str = "Pro 20.000đ/tháng/máy.",
    score: float = 0.92,
    token_count: int = 12,
) -> RetrievedChunk:
    return RetrievedChunk(
        id=chunk_id,
        source_id=source_id,
        doc_id=doc_id,
        lang=lang,
        category=category,
        title=title,
        content=content,
        score=score,
        token_count=token_count,
    )


@pytest.fixture(autouse=True)
def _no_real_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    """Checking a baseUrl looks up its host; tests must not depend on the network."""
    monkeypatch.setattr("app.llm.routing_types._default_dns_resolver", lambda _: ["93.184.216.34"])


@pytest.fixture(autouse=True)
def _reset_process_state() -> None:
    """These live for the whole process, so one test's outage must not reach the next."""
    DECISION_BREAKER.reset()
    WEB_SEARCH_BREAKER.reset()
    clear_rejected_efforts()
    clear_vault_cache()


@pytest_asyncio.fixture
async def db() -> AsyncIterator[Database]:
    """In-memory SQLite Database with migrations 0001..0004 applied."""
    database = Database(":memory:")
    await database.connect()
    await database.migrate()
    try:
        yield database
    finally:
        await database.close()


@pytest.fixture
def fake_kv() -> FakeKVStore:
    return FakeKVStore()


@pytest.fixture
def fake_embeddings() -> FakeEmbeddingAdapter:
    return FakeEmbeddingAdapter(dimensions=8)


@pytest_asyncio.fixture
async def vector_store(db: Database) -> SQLiteNumpyVectorStore:
    return SQLiteNumpyVectorStore(db)
