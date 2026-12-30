"""Storage layer tests: migrations 0001..0004, FTS5 triggers, KV TTL, Vector cosine + dim safety."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from app.config import DEFAULT_EMBEDDING_MODEL, DEFAULT_EMBEDDING_PROVIDER, parse_config
from app.storage.db import Database
from app.storage.kv_store import RedisKVStore, SQLiteKVStore
from app.storage.vector_store import (
    SQLiteNumpyVectorStore,
    VectorDimensionMismatchError,
    VectorRecord,
)


class _FakeAsyncRedis:
    def __init__(self) -> None:
        self.data: dict[str, tuple[str, int | None]] = {}

    async def get(self, key: str) -> str | None:
        item = self.data.get(key)
        return item[0] if item else None

    async def set(self, key: str, value: str, ex: int | None = None) -> None:
        self.data[key] = (value, ex)

    async def delete(self, key: str) -> None:
        self.data.pop(key, None)

    def pipeline(self, transaction: bool) -> _FakeRedisPipeline:
        assert transaction is True
        return _FakeRedisPipeline(self)


class _FakeRedisPipeline:
    def __init__(self, redis: _FakeAsyncRedis) -> None:
        self._redis = redis
        self._ops: list[Any] = []

    async def __aenter__(self) -> _FakeRedisPipeline:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        self._ops.clear()

    def set(self, key: str, value: int, *, ex: int, nx: bool) -> None:
        assert nx is True

        def _run() -> bool | None:
            if key in self._redis.data:
                return None
            self._redis.data[key] = (str(value), ex)
            return True

        self._ops.append(_run)

    def incr(self, key: str) -> None:
        def _run() -> int:
            value, ex = self._redis.data[key]
            self._redis.data[key] = (str(int(value) + 1), ex)
            return int(value) + 1

        self._ops.append(_run)

    async def execute(self) -> list[Any]:
        return [op() for op in self._ops]


class TestConfigDefaults:
    def test_defaults_use_local_fastembed_and_multilingual_e5_small(self) -> None:
        cfg = parse_config({})
        assert cfg.embedding_provider == DEFAULT_EMBEDDING_PROVIDER == "local"
        assert cfg.embedding_model == DEFAULT_EMBEDDING_MODEL == "intfloat/multilingual-e5-small"
        assert cfg.kv_backend == "sqlite"
        assert cfg.llm_provider == "openai-compatible"
        assert cfg.llm_send_cache_key is False

    def test_supports_openai_compatible_and_gemini_embeddings_and_rejects_invalid(self) -> None:
        cfg_oai = parse_config(
            {"EMBEDDING_PROVIDER": "openai-compatible", "LLM_PROVIDER": "openai"}
        )
        assert cfg_oai.embedding_provider == "openai-compatible"
        assert cfg_oai.llm_send_cache_key is True

        cfg_gem = parse_config({"EMBEDDING_PROVIDER": "gemini", "KV_BACKEND": "redis"})
        assert cfg_gem.embedding_provider == "gemini"
        assert cfg_gem.kv_backend == "redis"

        with pytest.raises(ValueError, match="EMBEDDING_PROVIDER"):
            parse_config({"EMBEDDING_PROVIDER": "workers-ai"})

        with pytest.raises(ValueError, match="LLM_PROVIDER"):
            parse_config({"LLM_PROVIDER": "workers-ai"})


class TestDatabaseMigrationsAndFTS5:
    async def test_applies_migrations_0001_to_0004_in_order_and_is_idempotent(
        self, tmp_path: Path
    ) -> None:
        db_file = tmp_path / "support-agent.db"
        async with Database(db_file) as database:
            applied_first = await database.migrate()
            assert applied_first == [
                "0001_init_support_agent.sql",
                "0002_model_fallback.sql",
                "0003_hot_data.sql",
                "0004_docker_kv_and_vectors.sql",
                "0005_sales_quality.sql",
                "0006_access_control.sql",
                "0007_channels_and_agents.sql",
                "0008_channel_persona.sql",
                "0009_channel_human_takeover.sql",
                "0010_agent_config_and_chat_roles.sql",
                "0011_active_learning.sql",
            ]

            # Second run must be a no-op
            applied_second = await database.migrate()
            assert applied_second == []

            # Verify WAL, foreign_keys, busy_timeout pragmas
            jm = await database.fetchone("PRAGMA journal_mode;")
            fk = await database.fetchone("PRAGMA foreign_keys;")
            bt = await database.fetchone("PRAGMA busy_timeout;")
            assert jm is not None and str(next(iter(jm.values()))).lower() == "wal"
            assert fk is not None and int(next(iter(fk.values()))) == 1
            assert bt is not None and int(next(iter(bt.values()))) == 5000

            # Verify tables from all 4 migrations exist
            tables = await database.fetchall(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            )
            names = {row["name"] for row in tables}
            for expected in (
                "kb_meta",
                "kb_sources",
                "kb_chunks",
                "golden_qa",
                "kb_chunks_fts",
                "semantic_cache_entries",
                "handoff_leads",
                "daily_usage_metrics",
                "llm_route_health",
                "kb_documents",
                "conversations",
                "conversation_messages",
                "hot_data_sources",
                "kv_entries",
                "vector_entries",
            ):
                assert expected in names

    async def test_fts5_triggers_sync_on_insert_update_and_delete(self, db: Database) -> None:
        await db.execute(
            """
            INSERT INTO kb_chunks (
              id, source_id, doc_id, lang, category, title, content, content_hash, token_count, kb_version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "c1",
                "s1",
                "pricing",
                "vi",
                "pricing",
                "Bảng giá Local MCP",
                "Gói Pro có giá 20.000đ mỗi tháng trên một thiết bị.",
                "hash1",
                15,
                "v1",
            ),
            commit=True,
        )

        # Insert trigger populated FTS5
        hits = await db.fetchall(
            """
            SELECT c.id, c.title
            FROM kb_chunks_fts f
            JOIN kb_chunks c ON c.rowid = f.rowid
            WHERE kb_chunks_fts MATCH ?
            """,
            ('"20.000đ"',),
        )
        assert [h["id"] for h in hits] == ["c1"]

        # Update trigger refreshes FTS5
        await db.execute(
            "UPDATE kb_chunks SET content = ? WHERE id = ?",
            ("Dịch vụ cài đặt từ xa 100.000đ một lần.", "c1"),
            commit=True,
        )
        old_hits = await db.fetchall(
            "SELECT rowid FROM kb_chunks_fts WHERE kb_chunks_fts MATCH ?",
            ('"20.000đ"',),
        )
        new_hits = await db.fetchall(
            "SELECT rowid FROM kb_chunks_fts WHERE kb_chunks_fts MATCH ?",
            ('"100.000đ"',),
        )
        assert old_hits == []
        assert len(new_hits) == 1

        # Delete trigger removes from FTS5
        await db.execute("DELETE FROM kb_chunks WHERE id = ?", ("c1",), commit=True)
        after_delete = await db.fetchall(
            "SELECT rowid FROM kb_chunks_fts WHERE kb_chunks_fts MATCH ?",
            ('"100.000đ"',),
        )
        assert after_delete == []


async def _insert_kv(db: Database, key: str, *, commit: bool = False) -> None:
    await db.execute(
        "INSERT INTO kv_entries (namespace, key, value, updated_at) VALUES ('t', ?, 'v', 0)",
        (key,),
        commit=commit,
    )


async def _kv_keys(db: Database) -> list[str]:
    rows = await db.fetchall("SELECT key FROM kv_entries WHERE namespace = 't' ORDER BY key")
    return [str(r["key"]) for r in rows]


class TestDatabaseTransaction:
    async def test_commits_on_success_and_rolls_back_on_error(self, db: Database) -> None:
        async with db.transaction():
            await _insert_kv(db, "ok")
        assert db.conn.in_transaction is False

        with pytest.raises(RuntimeError):
            async with db.transaction():
                await _insert_kv(db, "bad", commit=True)
                await db.commit()
                raise RuntimeError("boom")
        assert db.conn.in_transaction is False
        assert await _kv_keys(db) == ["ok"]

    async def test_other_task_can_neither_commit_nor_lose_writes_mid_transaction(
        self, db: Database
    ) -> None:
        inside = asyncio.Event()
        release = asyncio.Event()

        async def _failing_transaction() -> None:
            async with db.transaction():
                await _insert_kv(db, "half")
                inside.set()
                await release.wait()
                raise RuntimeError("boom")

        tx = asyncio.create_task(_failing_transaction())
        await inside.wait()
        writers = [
            asyncio.create_task(_insert_kv(db, "other", commit=True)),
            asyncio.create_task(db.commit()),
        ]
        await asyncio.sleep(0.02)
        assert not any(w.done() for w in writers)

        release.set()
        with pytest.raises(RuntimeError):
            await tx
        await asyncio.gather(*writers)
        assert await _kv_keys(db) == ["other"]

    async def test_rollback_keeps_an_earlier_uncommitted_write(self, db: Database) -> None:
        await _insert_kv(db, "dangling")
        with pytest.raises(RuntimeError):
            async with db.transaction():
                await _insert_kv(db, "bad")
                raise RuntimeError("boom")
        assert await _kv_keys(db) == ["dangling"]

    async def test_nested_failure_undoes_only_the_inner_block(self, db: Database) -> None:
        async with db.transaction():
            await _insert_kv(db, "outer")
            with pytest.raises(RuntimeError):
                async with db.transaction():
                    await _insert_kv(db, "inner")
                    raise RuntimeError("boom")
            async with db.transaction():
                await _insert_kv(db, "second")
        assert await _kv_keys(db) == ["outer", "second"]

    async def test_cancellation_rolls_back_and_releases_the_connection(self, db: Database) -> None:
        inside = asyncio.Event()

        async def _hang() -> None:
            async with db.transaction():
                await _insert_kv(db, "half")
                inside.set()
                await asyncio.Event().wait()

        task = asyncio.create_task(_hang())
        await inside.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.wait_for(_insert_kv(db, "after", commit=True), timeout=1)
        assert await _kv_keys(db) == ["after"]


class TestKVStore:
    async def test_sqlite_incr_is_atomic_and_restarts_after_expiry(self, db: Database) -> None:
        clock = [1_700_000_000_000]
        kv = SQLiteKVStore(db, now_ms=lambda: clock[0])

        values = await asyncio.gather(*(kv.incr("rl", "k", 60) for _ in range(20)))
        assert sorted(values) == list(range(1, 21))

        # Later increments do not push the expiry back.
        clock[0] += 59_000
        assert await kv.incr("rl", "k", 60) == 21
        clock[0] += 1_000
        assert await kv.incr("rl", "k", 60) == 1
        clock[0] += 59_000
        assert await kv.incr("rl", "k", 60) == 2

    async def test_redis_incr_sets_ttl_once(self) -> None:
        fake_redis = _FakeAsyncRedis()
        kv = RedisKVStore(client=fake_redis)
        assert await kv.incr("rl", "k", 660) == 1
        assert await kv.incr("rl", "k", 5) == 2
        assert fake_redis.data["rl:k"] == ("2", 660)

    async def test_sqlite_kv_put_get_overwrite_namespace_and_ttl_expiry(self, db: Database) -> None:
        clock = [1_700_000_000_000]
        kv = SQLiteKVStore(db, now_ms=lambda: clock[0])

        await kv.put("exact_cache", "k1", "val1", ttl_seconds=60)
        await kv.put("rate_limit", "k1", "99", ttl_seconds=600)
        await kv.put("exact_cache", "forever", "perm", ttl_seconds=None)

        # Namespace isolation
        assert await kv.get("exact_cache", "k1") == "val1"
        assert await kv.get("rate_limit", "k1") == "99"
        assert await kv.get("exact_cache", "forever") == "perm"

        # Atomic overwrite
        await kv.put("exact_cache", "k1", "val2", ttl_seconds=60)
        assert await kv.get("exact_cache", "k1") == "val2"

        # Advance past 60s TTL -> lazy expiry on get
        clock[0] += 61_000
        assert await kv.get("exact_cache", "k1") is None
        assert await kv.get("rate_limit", "k1") == "99"
        assert await kv.get("exact_cache", "forever") == "perm"

        # Bulk cleanup_expired removes remaining expired keys
        await kv.put("exact_cache", "short1", "a", ttl_seconds=10)
        await kv.put("exact_cache", "short2", "b", ttl_seconds=20)
        clock[0] += 30_000
        removed = await kv.cleanup_expired()
        assert removed == 2
        assert await kv.get("exact_cache", "forever") == "perm"

        await kv.delete("exact_cache", "forever")
        assert await kv.get("exact_cache", "forever") is None

    async def test_redis_kv_store_adapter(self) -> None:
        fake_redis = _FakeAsyncRedis()
        kv = RedisKVStore(client=fake_redis)

        await kv.put("rate_limit", "ip:1", "5", ttl_seconds=660)
        assert await kv.get("rate_limit", "ip:1") == "5"
        assert fake_redis.data["rate_limit:ip:1"] == ("5", 660)
        assert await kv.cleanup_expired() == 0

        await kv.delete("rate_limit", "ip:1")
        assert await kv.get("rate_limit", "ip:1") is None


class TestSQLiteNumpyVectorStore:
    async def test_upsert_cosine_search_metadata_filters_and_deletes(
        self, vector_store: SQLiteNumpyVectorStore
    ) -> None:
        await vector_store.upsert(
            "kb",
            [
                VectorRecord(
                    id="v1",
                    values=[1.0, 0.0, 0.0, 0.0],
                    metadata={"lang": "vi", "kb_version": "v1", "category": "pricing"},
                ),
                VectorRecord(
                    id="v2",
                    values=[0.8, 0.6, 0.0, 0.0],
                    metadata={"lang": "vi", "kb_version": "v1", "category": "install"},
                ),
                VectorRecord(
                    id="v3",
                    values=[0.95, 0.31225, 0.0, 0.0],
                    metadata={"lang": "en", "kb_version": "v1", "category": "pricing"},
                ),
                VectorRecord(
                    id="v4",
                    values=[1.0, 0.0, 0.0, 0.0],
                    metadata={"lang": "vi", "kb_version": "v2", "category": "pricing"},
                ),
            ],
        )
        await vector_store.upsert(
            "semcache",
            [
                VectorRecord(
                    id="sc1",
                    values=[1.0, 0.0, 0.0, 0.0],
                    metadata={"lang": "vi", "kb_version": "v1"},
                )
            ],
        )

        assert await vector_store.count("kb") == 4
        assert await vector_store.count("semcache") == 1
        assert await vector_store.count() == 5

        # Unfiltered cosine ranking in kb
        top = await vector_store.query([1.0, 0.0, 0.0, 0.0], namespace="kb", top_k=3)
        assert len(top) == 3
        assert top[0].score == pytest.approx(1.0, abs=1e-5)
        assert {top[0].id, top[1].id} == {"v1", "v4"}
        assert top[2].id == "v3"

        # Filter by lang + kb_version + category
        filtered = await vector_store.query(
            [1.0, 0.0, 0.0, 0.0],
            namespace="kb",
            top_k=5,
            filter={"lang": "vi", "kb_version": "v1", "category": "pricing"},
        )
        assert [m.id for m in filtered] == ["v1"]
        assert filtered[0].metadata["category"] == "pricing"

        # Filter with lang=vi & kb_version=v1 returns v1 before v2
        vi_v1 = await vector_store.query(
            [1.0, 0.0, 0.0, 0.0],
            namespace="kb",
            top_k=5,
            filter={"lang": "vi", "kb_version": "v1"},
        )
        assert [m.id for m in vi_v1] == ["v1", "v2"]
        assert vi_v1[1].score == pytest.approx(0.8, abs=1e-5)

        # Delete by IDs
        deleted_ids = await vector_store.delete_by_ids("kb", ["v1", "v4"])
        assert deleted_ids == 2
        assert await vector_store.count("kb") == 2

        # Delete by namespace does not affect other namespace
        deleted_ns = await vector_store.delete_by_namespace("kb")
        assert deleted_ns == 2
        assert await vector_store.count("kb") == 0
        assert await vector_store.count("semcache") == 1

    async def test_dimension_mismatch_raises_safely_on_upsert_and_query(
        self, vector_store: SQLiteNumpyVectorStore
    ) -> None:
        await vector_store.upsert(
            "kb",
            [VectorRecord(id="a1", values=[1.0, 0.0, 0.0], metadata={"lang": "vi"})],
        )

        # Query with wrong dim
        with pytest.raises(VectorDimensionMismatchError) as exc_info:
            await vector_store.query([1.0, 0.0, 0.0, 0.0], namespace="kb", top_k=3)
        assert exc_info.value.expected_dim == 3
        assert exc_info.value.actual_dim == 4
        assert "reindex" in str(exc_info.value).lower()

        # Upsert with wrong dim into same namespace
        with pytest.raises(VectorDimensionMismatchError) as exc_info2:
            await vector_store.upsert(
                "kb",
                [VectorRecord(id="a2", values=[1.0, 0.0, 0.0, 0.0], metadata={"lang": "vi"})],
            )
        assert exc_info2.value.expected_dim == 3
        assert exc_info2.value.actual_dim == 4

        # After clearing namespace, new dimension succeeds cleanly
        await vector_store.delete_by_namespace("kb")
        count = await vector_store.upsert(
            "kb",
            [VectorRecord(id="a2", values=[1.0, 0.0, 0.0, 0.0], metadata={"lang": "vi"})],
        )
        assert count == 1
