"""SQLite + NumPy cosine similarity vector store with namespace isolation and dim checks."""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import numpy as np

from app.storage.db import Database


class VectorDimensionMismatchError(ValueError):
    """Raised when a vector's dimensionality does not match the namespace's stored dimension."""

    def __init__(self, namespace: str, expected_dim: int, actual_dim: int) -> None:
        self.namespace = namespace
        self.expected_dim = expected_dim
        self.actual_dim = actual_dim
        super().__init__(
            f'Vector dimension mismatch in namespace "{namespace}": '
            f"expected {expected_dim}, got {actual_dim}. "
            "Run POST /api/admin/kb/reindex after changing EMBEDDING_PROVIDER or EMBEDDING_MODEL."
        )


@dataclass(slots=True)
class VectorRecord:
    id: str
    values: Sequence[float] | np.ndarray
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class VectorMatch:
    id: str
    score: float
    metadata: dict[str, Any]


@dataclass(slots=True)
class _NamespaceIndex:
    ids: list[str]
    metadatas: list[dict[str, Any]]
    matrix: np.ndarray  # float32, shape (N, D), L2-normalized rows
    dim: int


class VectorStore(ABC):
    """Abstract vector store supporting namespaces (`kb`, `semcache`) and metadata filters."""

    @abstractmethod
    async def upsert(self, namespace: str, records: Sequence[VectorRecord]) -> int:
        """Insert or update vector records in a namespace."""

    @abstractmethod
    async def delete_by_ids(self, namespace: str, ids: Sequence[str]) -> int:
        """Delete specific vector IDs from a namespace."""

    @abstractmethod
    async def set_metadata(
        self, namespace: str, ids: Sequence[str], patch: Mapping[str, str]
    ) -> None:
        """Merge metadata keys into existing vectors without touching the embeddings."""

    @abstractmethod
    async def delete_by_namespace(self, namespace: str) -> int:
        """Delete all vectors in a namespace."""

    @abstractmethod
    async def query(
        self,
        vector: Sequence[float] | np.ndarray,
        namespace: str,
        top_k: int = 5,
        filter: Mapping[str, Any] | None = None,
    ) -> list[VectorMatch]:
        """Return top-k matches ordered by descending cosine similarity."""

    @abstractmethod
    async def count(self, namespace: str | None = None) -> int:
        """Return number of stored vectors (overall or in a specific namespace)."""


def _normalize_rows(matrix: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    safe_norms = np.where(norms > 0.0, norms, 1.0)
    return matrix / safe_norms


def _normalize_vector(vec: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vec))
    if norm == 0.0:
        return vec
    return vec / norm


def _matches_filter(metadata: Mapping[str, Any], flt: Mapping[str, Any] | None) -> bool:
    if not flt:
        return True
    for key, expected in flt.items():
        if expected is None:
            continue
        actual = metadata.get(key)
        if isinstance(expected, Mapping) and "$in" in expected:
            allowed = expected["$in"]
            if actual not in allowed:
                return False
        elif isinstance(expected, (list, tuple, set, frozenset)):
            if actual not in expected:
                return False
        elif actual != expected:
            return False
    return True


class SQLiteNumpyVectorStore(VectorStore):
    """Stores float32 vector BLOBs + JSON metadata in SQLite and searches in RAM via NumPy."""

    def __init__(self, db: Database) -> None:
        self._db = db
        self._cache: dict[str, _NamespaceIndex] = {}

    def invalidate_cache(self, namespace: str | None = None) -> None:
        if namespace is None:
            self._cache.clear()
        else:
            self._cache.pop(namespace, None)

    async def _get_existing_dim(
        self,
        namespace: str,
        exclude_ids: set[str] | None = None,
    ) -> int | None:
        if exclude_ids:
            placeholders = ",".join("?" for _ in exclude_ids)
            row = await self._db.fetchone(
                f"SELECT dim FROM vector_entries WHERE namespace = ? AND id NOT IN ({placeholders}) LIMIT 1",
                (namespace, *exclude_ids),
            )
        else:
            row = await self._db.fetchone(
                "SELECT dim FROM vector_entries WHERE namespace = ? LIMIT 1",
                (namespace,),
            )
        return int(row["dim"]) if row is not None else None

    async def _load_namespace(self, namespace: str) -> _NamespaceIndex:
        cached = self._cache.get(namespace)
        if cached is not None:
            return cached

        rows = await self._db.fetchall(
            "SELECT id, dim, vector, metadata_json FROM vector_entries WHERE namespace = ?",
            (namespace,),
        )
        if not rows:
            empty = _NamespaceIndex(
                ids=[],
                metadatas=[],
                matrix=np.empty((0, 0), dtype=np.float32),
                dim=0,
            )
            self._cache[namespace] = empty
            return empty

        expected_dim = int(rows[0]["dim"])
        ids: list[str] = []
        metadatas: list[dict[str, Any]] = []
        vectors: list[np.ndarray] = []

        for row in rows:
            row_dim = int(row["dim"])
            if row_dim != expected_dim:
                raise VectorDimensionMismatchError(namespace, expected_dim, row_dim)
            vec = np.frombuffer(row["vector"], dtype=np.float32)
            if vec.shape[0] != expected_dim:
                raise VectorDimensionMismatchError(namespace, expected_dim, int(vec.shape[0]))
            ids.append(str(row["id"]))
            raw_meta = row["metadata_json"]
            metadatas.append(json.loads(raw_meta) if raw_meta else {})
            vectors.append(vec)

        matrix = _normalize_rows(np.vstack(vectors).astype(np.float32, copy=False))
        index = _NamespaceIndex(ids=ids, metadatas=metadatas, matrix=matrix, dim=expected_dim)
        self._cache[namespace] = index
        return index

    async def upsert(self, namespace: str, records: Sequence[VectorRecord]) -> int:
        if not records:
            return 0

        arrays: list[tuple[str, np.ndarray, dict[str, Any]]] = []
        batch_dim: int | None = None
        for rec in records:
            arr = np.asarray(rec.values, dtype=np.float32).reshape(-1)
            if arr.size == 0:
                raise ValueError(f'Vector "{rec.id}" cannot be empty.')
            if batch_dim is None:
                batch_dim = int(arr.size)
            elif int(arr.size) != batch_dim:
                raise VectorDimensionMismatchError(namespace, batch_dim, int(arr.size))
            arrays.append((rec.id, arr, dict(rec.metadata)))

        assert batch_dim is not None
        existing_dim = await self._get_existing_dim(
            namespace, exclude_ids={rec_id for rec_id, _, _ in arrays}
        )
        if existing_dim is not None and existing_dim != batch_dim:
            raise VectorDimensionMismatchError(namespace, existing_dim, batch_dim)

        now_iso = datetime.now(UTC).isoformat()
        rows_to_insert = [
            (
                namespace,
                rec_id,
                batch_dim,
                arr.tobytes(),
                json.dumps(meta, ensure_ascii=False),
                now_iso,
            )
            for rec_id, arr, meta in arrays
        ]
        await self._db.executemany(
            """
            INSERT INTO vector_entries (namespace, id, dim, vector, metadata_json, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(namespace, id) DO UPDATE SET
              dim = excluded.dim,
              vector = excluded.vector,
              metadata_json = excluded.metadata_json,
              updated_at = excluded.updated_at
            """,
            rows_to_insert,
            commit=True,
        )
        self.invalidate_cache(namespace)
        return len(rows_to_insert)

    async def delete_by_ids(self, namespace: str, ids: Sequence[str]) -> int:
        unique_ids = list(dict.fromkeys(ids))
        if not unique_ids:
            return 0
        placeholders = ",".join("?" for _ in unique_ids)
        cursor = await self._db.execute(
            f"DELETE FROM vector_entries WHERE namespace = ? AND id IN ({placeholders})",
            (namespace, *unique_ids),
            commit=True,
        )
        deleted = cursor.rowcount if cursor.rowcount is not None and cursor.rowcount > 0 else 0
        await cursor.close()
        self.invalidate_cache(namespace)
        return deleted

    async def set_metadata(
        self, namespace: str, ids: Sequence[str], patch: Mapping[str, str]
    ) -> None:
        if not ids or not patch:
            return
        assignments = ", ".join("?, ?" for _ in patch)
        values = [item for key, value in patch.items() for item in (f"$.{key}", value)]
        placeholders = ",".join("?" for _ in ids)
        await self._db.execute(
            f"UPDATE vector_entries SET metadata_json = json_set(metadata_json, {assignments}) "
            f"WHERE namespace = ? AND id IN ({placeholders})",
            (*values, namespace, *ids),
            commit=True,
        )
        self.invalidate_cache(namespace)

    async def delete_by_namespace(self, namespace: str) -> int:
        cursor = await self._db.execute(
            "DELETE FROM vector_entries WHERE namespace = ?",
            (namespace,),
            commit=True,
        )
        deleted = cursor.rowcount if cursor.rowcount is not None and cursor.rowcount > 0 else 0
        await cursor.close()
        self.invalidate_cache(namespace)
        return deleted

    async def query(
        self,
        vector: Sequence[float] | np.ndarray,
        namespace: str,
        top_k: int = 5,
        filter: Mapping[str, Any] | None = None,
    ) -> list[VectorMatch]:
        if top_k <= 0:
            return []

        index = await self._load_namespace(namespace)
        if not index.ids:
            return []

        q_arr = np.asarray(vector, dtype=np.float32).reshape(-1)
        if int(q_arr.size) != index.dim:
            raise VectorDimensionMismatchError(namespace, index.dim, int(q_arr.size))

        q_norm = _normalize_vector(q_arr)

        if filter:
            candidate_indices = [
                i for i, meta in enumerate(index.metadatas) if _matches_filter(meta, filter)
            ]
            if not candidate_indices:
                return []
            sub_matrix = index.matrix[candidate_indices]
            scores = sub_matrix @ q_norm
            ranked = sorted(
                zip(candidate_indices, scores.tolist(), strict=True),
                key=lambda item: item[1],
                reverse=True,
            )[:top_k]
            return [
                VectorMatch(
                    id=index.ids[idx],
                    score=float(score),
                    metadata=dict(index.metadatas[idx]),
                )
                for idx, score in ranked
            ]

        scores = index.matrix @ q_norm
        k = min(top_k, len(index.ids))
        top_indices = np.argsort(-scores)[:k]
        return [
            VectorMatch(
                id=index.ids[int(idx)],
                score=float(scores[int(idx)]),
                metadata=dict(index.metadatas[int(idx)]),
            )
            for idx in top_indices
        ]

    async def count(self, namespace: str | None = None) -> int:
        if namespace is None:
            row = await self._db.fetchone("SELECT COUNT(*) AS cnt FROM vector_entries")
        else:
            row = await self._db.fetchone(
                "SELECT COUNT(*) AS cnt FROM vector_entries WHERE namespace = ?",
                (namespace,),
            )
        return int(row["cnt"]) if row is not None else 0
