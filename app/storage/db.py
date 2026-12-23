"""Async SQLite wrapper with WAL mode, FTS5 support, and ordered idempotent migrations."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterable, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import aiosqlite

DEFAULT_MIGRATIONS_DIR = Path(__file__).resolve().parent.parent.parent / "migrations"


class Database:
    """Managed aiosqlite connection with WAL, busy_timeout, foreign_keys, and auto-migrator."""

    def __init__(
        self,
        path: str | Path = ":memory:",
        migrations_dir: str | Path | None = None,
    ) -> None:
        self.path = str(path)
        self.migrations_dir = Path(migrations_dir) if migrations_dir else DEFAULT_MIGRATIONS_DIR
        self._conn: aiosqlite.Connection | None = None
        # All coroutines share one connection, hence one SQLite transaction.
        self._lock = asyncio.Lock()
        self._tx_owner: asyncio.Task[Any] | None = None
        self._tx_depth = 0

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database is not connected. Call `await db.connect()` first.")
        return self._conn

    async def connect(self) -> None:
        if self._conn is not None:
            return
        if self.path != ":memory:" and not self.path.startswith("file:"):
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        conn = await aiosqlite.connect(self.path)
        conn.row_factory = aiosqlite.Row
        await conn.execute("PRAGMA journal_mode=WAL;")
        await conn.execute("PRAGMA synchronous=NORMAL;")
        await conn.execute("PRAGMA busy_timeout=5000;")
        await conn.execute("PRAGMA foreign_keys=ON;")
        await conn.commit()
        self._conn = conn

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def __aenter__(self) -> Database:
        await self.connect()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.close()

    async def migrate(self, migrations_dir: str | Path | None = None) -> list[str]:
        """Apply SQL migrations in lexicographical order (idempotent)."""
        target_dir = Path(migrations_dir) if migrations_dir else self.migrations_dir
        if not target_dir.is_dir():
            raise FileNotFoundError(f"Migrations directory not found: {target_dir}")

        await self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
              filename TEXT PRIMARY KEY,
              applied_at TEXT NOT NULL
            )
            """
        )
        await self.conn.commit()

        rows = await self.fetchall("SELECT filename FROM schema_migrations")
        already_applied = {str(row["filename"]) for row in rows}

        applied_now: list[str] = []
        sql_files = sorted(target_dir.glob("*.sql"), key=lambda p: p.name)
        for sql_file in sql_files:
            if sql_file.name in already_applied:
                continue
            sql_text = sql_file.read_text(encoding="utf-8")
            await self.conn.executescript(sql_text)
            await self.conn.execute(
                "INSERT INTO schema_migrations (filename, applied_at) VALUES (?, ?)",
                (sql_file.name, datetime.now(UTC).isoformat()),
            )
            await self.conn.commit()
            applied_now.append(sql_file.name)

        return applied_now

    def _in_own_transaction(self) -> bool:
        return self._tx_owner is not None and self._tx_owner is asyncio.current_task()

    @asynccontextmanager
    async def _exclusive(self) -> AsyncIterator[bool]:
        """Hold the connection for one operation; yields True inside the caller's transaction."""
        if self._in_own_transaction():
            yield True
            return
        async with self._lock:
            yield False

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[None]:
        """Run a block atomically: commit on success, roll back on any error.

        Other tasks' statements wait until the block ends, so keep network calls out of it.
        Inside, `commit()` and `commit=True` are deferred to the end of the outermost block.
        Nesting in the same task uses a savepoint: a failed inner block undoes only itself.
        Do not await a child task that uses this Database inside the block: it would deadlock.
        """
        if self._in_own_transaction():
            async with self._savepoint():
                yield
            return

        async with self._lock:
            # Another task may have written without committing yet; our rollback must not drop it.
            await self.conn.commit()
            self._tx_owner = asyncio.current_task()
            try:
                await self.conn.execute("BEGIN IMMEDIATE")
                yield
                await self.conn.commit()
            except BaseException:
                await self.conn.rollback()
                raise
            finally:
                self._tx_owner = None

    @asynccontextmanager
    async def _savepoint(self) -> AsyncIterator[None]:
        self._tx_depth += 1
        name = f"sp_{self._tx_depth}"
        try:
            await self.conn.execute(f"SAVEPOINT {name}")
            try:
                yield
            except BaseException:
                await self.conn.execute(f"ROLLBACK TO {name}")
                await self.conn.execute(f"RELEASE {name}")
                raise
            await self.conn.execute(f"RELEASE {name}")
        finally:
            self._tx_depth -= 1

    async def execute(
        self,
        sql: str,
        params: Sequence[Any] = (),
        *,
        commit: bool = False,
    ) -> aiosqlite.Cursor:
        async with self._exclusive() as in_transaction:
            cursor = await self.conn.execute(sql, params)
            if commit and not in_transaction:
                await self.conn.commit()
            return cursor

    async def executemany(
        self,
        sql: str,
        seq_of_params: Iterable[Sequence[Any]],
        *,
        commit: bool = False,
    ) -> aiosqlite.Cursor:
        async with self._exclusive() as in_transaction:
            cursor = await self.conn.executemany(sql, seq_of_params)
            if commit and not in_transaction:
                await self.conn.commit()
            return cursor

    async def fetchone(
        self,
        sql: str,
        params: Sequence[Any] = (),
    ) -> dict[str, Any] | None:
        async with self._exclusive():
            cursor = await self.conn.execute(sql, params)
            try:
                row = await cursor.fetchone()
                return dict(row) if row is not None else None
            finally:
                await cursor.close()

    async def fetchall(
        self,
        sql: str,
        params: Sequence[Any] = (),
    ) -> list[dict[str, Any]]:
        async with self._exclusive():
            cursor = await self.conn.execute(sql, params)
            try:
                rows = await cursor.fetchall()
                return [dict(row) for row in rows]
            finally:
                await cursor.close()

    async def commit(self) -> None:
        async with self._exclusive() as in_transaction:
            if not in_transaction:
                await self.conn.commit()
