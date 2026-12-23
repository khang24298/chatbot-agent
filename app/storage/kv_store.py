"""Pluggable KV store: SQLite TTL default + optional Redis backend."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any

from app.storage.db import Database


def _default_now_ms() -> int:
    return int(time.time() * 1000)


class KVStore(ABC):
    """Abstract namespaced key-value store with optional TTL support."""

    @abstractmethod
    async def get(self, namespace: str, key: str) -> str | None:
        """Fetch value for (namespace, key), returning None if missing or expired."""

    @abstractmethod
    async def put(
        self,
        namespace: str,
        key: str,
        value: str,
        ttl_seconds: int | None = None,
    ) -> None:
        """Atomically store value with optional TTL in seconds."""

    @abstractmethod
    async def delete(self, namespace: str, key: str) -> None:
        """Delete key from namespace."""

    async def incr(self, namespace: str, key: str, ttl_seconds: int) -> int:
        """Add 1 to a counter and return the new value; the TTL starts at the first increment.

        This fallback is NOT atomic. Shared backends must override it.
        """
        raw = await self.get(namespace, key)
        try:
            count = int(raw or 0) + 1
        except ValueError:
            count = 1
        await self.put(namespace, key, str(count), ttl_seconds=ttl_seconds)
        return count

    @abstractmethod
    async def cleanup_expired(self) -> int:
        """Purge expired entries and return the number of deleted rows."""


class SQLiteKVStore(KVStore):
    """SQLite-backed KV store using the `kv_entries` table with atomic upsert and TTL."""

    def __init__(
        self,
        db: Database,
        now_ms: Callable[[], int] | None = None,
    ) -> None:
        self._db = db
        self._now_ms = now_ms or _default_now_ms

    async def get(self, namespace: str, key: str) -> str | None:
        row = await self._db.fetchone(
            "SELECT value, expires_at FROM kv_entries WHERE namespace = ? AND key = ?",
            (namespace, key),
        )
        if row is None:
            return None

        expires_at = row["expires_at"]
        if expires_at is not None and int(expires_at) <= self._now_ms():
            await self.delete(namespace, key)
            return None

        return str(row["value"])

    async def put(
        self,
        namespace: str,
        key: str,
        value: str,
        ttl_seconds: int | None = None,
    ) -> None:
        now = self._now_ms()
        expires_at: int | None = None
        if ttl_seconds is not None:
            expires_at = now + int(ttl_seconds * 1000)

        await self._db.execute(
            """
            INSERT INTO kv_entries (namespace, key, value, expires_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(namespace, key) DO UPDATE SET
              value = excluded.value,
              expires_at = excluded.expires_at,
              updated_at = excluded.updated_at
            """,
            (namespace, key, value, expires_at, now),
            commit=True,
        )

    async def delete(self, namespace: str, key: str) -> None:
        await self._db.execute(
            "DELETE FROM kv_entries WHERE namespace = ? AND key = ?",
            (namespace, key),
            commit=True,
        )

    async def incr(self, namespace: str, key: str, ttl_seconds: int) -> int:
        now = self._now_ms()
        async with self._db.transaction():
            row = await self._db.fetchone(
                """
                INSERT INTO kv_entries (namespace, key, value, expires_at, updated_at)
                VALUES (?, ?, '1', ?, ?)
                ON CONFLICT(namespace, key) DO UPDATE SET
                  value = CASE
                    WHEN kv_entries.expires_at <= excluded.updated_at THEN '1'
                    ELSE CAST(CAST(kv_entries.value AS INTEGER) + 1 AS TEXT)
                  END,
                  expires_at = CASE
                    WHEN kv_entries.expires_at > excluded.updated_at THEN kv_entries.expires_at
                    ELSE excluded.expires_at
                  END,
                  updated_at = excluded.updated_at
                RETURNING value
                """,
                (namespace, key, now + int(ttl_seconds * 1000), now),
            )
        assert row is not None
        return int(row["value"])

    async def cleanup_expired(self) -> int:
        now = self._now_ms()
        cursor = await self._db.execute(
            "DELETE FROM kv_entries WHERE expires_at IS NOT NULL AND expires_at <= ?",
            (now,),
            commit=True,
        )
        deleted = cursor.rowcount if cursor.rowcount is not None and cursor.rowcount > 0 else 0
        await cursor.close()
        return deleted

    async def close(self) -> None:
        # Shares the underlying SQLite Database lifecycle.
        return None


class RedisKVStore(KVStore):
    """Optional Redis-backed KV store for multi-worker deployments (`KV_BACKEND=redis`)."""

    def __init__(self, redis_url: str | None = None, client: Any | None = None) -> None:
        if client is not None:
            self._client = client
            return
        if not redis_url:
            raise ValueError("REDIS_URL is required when KV_BACKEND=redis.")
        try:
            import redis.asyncio as aioredis  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "The optional `redis` package is not installed. "
                "Install with `uv sync --extra redis`."
            ) from exc
        self._client = aioredis.from_url(redis_url, decode_responses=True)

    @staticmethod
    def _full_key(namespace: str, key: str) -> str:
        return f"{namespace}:{key}"

    async def get(self, namespace: str, key: str) -> str | None:
        raw = await self._client.get(self._full_key(namespace, key))
        if raw is None:
            return None
        if isinstance(raw, bytes):
            return raw.decode("utf-8")
        return str(raw)

    async def put(
        self,
        namespace: str,
        key: str,
        value: str,
        ttl_seconds: int | None = None,
    ) -> None:
        full_key = self._full_key(namespace, key)
        if ttl_seconds is not None and ttl_seconds > 0:
            await self._client.set(full_key, value, ex=int(ttl_seconds))
        else:
            await self._client.set(full_key, value)

    async def delete(self, namespace: str, key: str) -> None:
        await self._client.delete(self._full_key(namespace, key))

    async def incr(self, namespace: str, key: str, ttl_seconds: int) -> int:
        full_key = self._full_key(namespace, key)
        async with self._client.pipeline(transaction=True) as pipe:
            # SET NX EX rather than EXPIRE NX, which needs Redis 7: sets the TTL only once.
            pipe.set(full_key, 0, ex=max(1, int(ttl_seconds)), nx=True)
            pipe.incr(full_key)
            results = await pipe.execute()
        return int(results[-1])

    async def cleanup_expired(self) -> int:
        # Redis expires keys automatically via native TTL.
        return 0

    async def close(self) -> None:
        close_fn = getattr(self._client, "aclose", None) or getattr(self._client, "close", None)
        if close_fn is not None:
            result = close_fn()
            if hasattr(result, "__await__"):
                await result
