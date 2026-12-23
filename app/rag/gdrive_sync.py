"""Incremental Google Drive folder delta sync (parity with src/rag/gdrive-sync.ts)."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import quote, urlencode

import httpx

from app.identity import PUBLIC_POLICY
from app.llm.types import EmbeddingAdapter
from app.rag.chunker import ChunkOptions, KbChunk, chunk_markdown_document, sha256_hex
from app.rag.gdrive_auth import GDriveAuthCredential, GDriveAuthMode, resolve_gdrive_auth
from app.rag.kb_admin import publish_kb_version, sync_vector_policies, version_hash
from app.rag.retriever import KB_VECTOR_NAMESPACE
from app.rag.vietnamese import fold_vietnamese
from app.storage.db import Database
from app.storage.kv_store import KVStore
from app.storage.vector_store import VectorRecord, VectorStore

GDRIVE_API_BASE = "https://www.googleapis.com/drive/v3"
GOOGLE_DOC_MIME = "application/vnd.google-apps.document"
GDRIVE_PROVIDER = "gdrive"

_VECTOR_BATCH = 100
_SUPPORTED_EXT_RE = re.compile(r"\.(md|markdown|txt)$", re.IGNORECASE)


@dataclass(slots=True)
class GDriveFile:
    id: str
    name: str
    mime_type: str
    modified_time: str | None = None
    md5_checksum: str | None = None
    trashed: bool = False


@dataclass(slots=True)
class GDriveSyncError:
    file_id: str
    name: str
    error: str


@dataclass(slots=True)
class GDriveSyncResult:
    kb_version: str
    previous_kb_version: str | None
    version_changed: bool
    auth_mode: GDriveAuthMode
    total_drive_files: int
    added: list[str] = field(default_factory=list)
    modified: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    chunks_upserted: int = 0
    vectors_deleted: int = 0
    synced_at: str = ""
    errors: list[GDriveSyncError] = field(default_factory=list)


def compute_kb_version(content_hashes: Sequence[str]) -> str:
    """Deterministic order-independent 12-char KB version from active source hashes."""
    sorted_hashes = sorted(h for h in content_hashes if h)
    if not sorted_hashes:
        return sha256_hex("empty-kb")[:12]
    return sha256_hex("\n".join(sorted_hashes))[:12]


def is_supported_drive_file(file: GDriveFile) -> bool:
    if file.trashed:
        return False
    if file.mime_type in (
        GOOGLE_DOC_MIME,
        "text/markdown",
        "text/x-markdown",
        "text/plain",
    ):
        return True
    return bool(_SUPPORTED_EXT_RE.search(file.name))


def _build_drive_url(
    path: str,
    params: dict[str, str],
    auth: GDriveAuthCredential,
) -> str:
    merged = {**params, **auth.query_params}
    return f"{GDRIVE_API_BASE}{path}?{urlencode(merged)}"


async def list_drive_folder_files(
    folder_id: str,
    auth: GDriveAuthCredential,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> list[GDriveFile]:
    escaped_folder = folder_id.replace("'", "\\'")
    query = f"'{escaped_folder}' in parents and trashed = false"
    all_files: list[GDriveFile] = []
    page_token: str | None = None

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=20.0)
    try:
        while True:
            params: dict[str, str] = {
                "q": query,
                "fields": "nextPageToken,files(id,name,mimeType,modifiedTime,md5Checksum,trashed)",
                "pageSize": "100",
                "supportsAllDrives": "true",
                "includeItemsFromAllDrives": "true",
            }
            if page_token:
                params["pageToken"] = page_token

            url = _build_drive_url("/files", params, auth)
            resp = await client.get(url, headers=auth.headers)
            if resp.status_code < 200 or resp.status_code >= 300:
                raise RuntimeError(
                    f"Google Drive files.list failed with HTTP {resp.status_code}: {resp.text[:400]}"
                )

            data = resp.json()
            for raw in data.get("files") or []:
                gf = GDriveFile(
                    id=str(raw["id"]),
                    name=str(raw["name"]),
                    mime_type=str(raw["mimeType"]),
                    modified_time=raw.get("modifiedTime"),
                    md5_checksum=raw.get("md5Checksum"),
                    trashed=bool(raw.get("trashed", False)),
                )
                if is_supported_drive_file(gf):
                    all_files.append(gf)

            page_token = data.get("nextPageToken")
            if not page_token:
                break
    finally:
        if owns_client:
            await client.aclose()

    return all_files


async def fetch_drive_file_content(
    file: GDriveFile,
    auth: GDriveAuthCredential,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> tuple[str, str]:
    """Export Google Docs as text/markdown (fallback text/plain) or download via alt=media."""
    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=20.0)
    encoded_id = quote(file.id, safe="")

    try:
        if file.mime_type == GOOGLE_DOC_MIME:
            md_url = _build_drive_url(
                f"/files/{encoded_id}/export", {"mimeType": "text/markdown"}, auth
            )
            md_resp = await client.get(md_url, headers=auth.headers)
            if 200 <= md_resp.status_code < 300 and md_resp.text.strip():
                return md_resp.text, "text/markdown"

            txt_url = _build_drive_url(
                f"/files/{encoded_id}/export", {"mimeType": "text/plain"}, auth
            )
            txt_resp = await client.get(txt_url, headers=auth.headers)
            if txt_resp.status_code < 200 or txt_resp.status_code >= 300:
                raise RuntimeError(
                    f'Google Docs export failed for "{file.name}" ({file.id}): '
                    f"HTTP {txt_resp.status_code} {txt_resp.text[:400]}"
                )
            return txt_resp.text, "text/plain"

        media_url = _build_drive_url(
            f"/files/{encoded_id}", {"alt": "media", "supportsAllDrives": "true"}, auth
        )
        media_resp = await client.get(media_url, headers=auth.headers)
        if media_resp.status_code < 200 or media_resp.status_code >= 300:
            raise RuntimeError(
                f'Google Drive download failed for "{file.name}" ({file.id}): '
                f"HTTP {media_resp.status_code} {media_resp.text[:400]}"
            )
        return media_resp.text, file.mime_type
    finally:
        if owns_client:
            await client.aclose()


async def _get_meta_value(db: Database, key: str) -> str | None:
    row = await db.fetchone("SELECT value FROM kb_meta WHERE key = ?", (key,))
    return str(row["value"]) if row and row.get("value") is not None else None


async def _set_meta_value(db: Database, key: str, value: str, updated_at: str) -> None:
    await db.execute(
        """
        INSERT INTO kb_meta (key, value, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
        """,
        (key, value, updated_at),
        commit=True,
    )


async def _get_chunk_ids_for_source(db: Database, source_id: str) -> list[str]:
    rows = await db.fetchall("SELECT id FROM kb_chunks WHERE source_id = ?", (source_id,))
    return [str(r["id"]) for r in rows]


async def _source_policy(db: Database, source_id: str) -> str:
    """A re-sync never widens access: keep the current policy, or the one it had before vanishing."""
    row = await db.fetchone(
        """
        SELECT policy_id FROM kb_sources WHERE source_id = ?
        UNION ALL
        SELECT policy_id FROM kb_retained_policies WHERE source_id = ?
        """,
        (source_id, source_id),
    )
    return str(row["policy_id"]) if row else PUBLIC_POLICY


async def _replace_source_chunks(db: Database, source_id: str, chunks: Sequence[KbChunk]) -> None:
    """Swap a source's chunks. Must run inside the caller's transaction."""
    policy = await _source_policy(db, source_id)
    await db.execute("DELETE FROM kb_chunks WHERE source_id = ?", (source_id,))
    if chunks:
        await db.executemany(
            """
            INSERT INTO kb_chunks (
              id, source_id, doc_id, lang, category, title, content, title_folded, content_folded, content_hash, token_count, kb_version, policy_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    ch.id,
                    ch.source_id,
                    ch.doc_id,
                    ch.lang,
                    ch.category,
                    ch.title,
                    ch.content,
                    fold_vietnamese(ch.title),
                    fold_vietnamese(ch.content),
                    ch.content_hash,
                    ch.token_count,
                    ch.kb_version,
                    policy,
                )
                for ch in chunks
            ],
        )


async def sync_google_drive_kb(
    db: Database,
    kv: KVStore,
    vector_store: VectorStore,
    embeddings: EmbeddingAdapter,
    *,
    folder_id: str,
    service_account_email: str | None = None,
    private_key_pem: str | None = None,
    api_key: str | None = None,
    force: bool = False,
    http_client: httpx.AsyncClient | None = None,
    now: Callable[[], datetime] | None = None,
    namespace: str = KB_VECTOR_NAMESPACE,
) -> GDriveSyncResult:
    """Run incremental Google Drive folder delta sync."""
    clean_folder_id = (folder_id or "").strip()
    if not clean_folder_id:
        raise ValueError("GDRIVE_FOLDER_ID is required to run Google Drive KB sync.")

    now_dt = now() if now else datetime.now(UTC)
    synced_at = now_dt.isoformat().replace("+00:00", "Z")

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=20.0)

    try:
        auth = await resolve_gdrive_auth(
            service_account_email=service_account_email,
            private_key_pem=private_key_pem,
            api_key=api_key,
            http_client=client,
            now_ms=lambda: int(now_dt.timestamp() * 1000),
        )

        previous_kb_version = await _get_meta_value(db, "kb_version")
        drive_files = await list_drive_folder_files(clean_folder_id, auth, http_client=client)

        existing_rows = await db.fetchall(
            """
            SELECT source_id, provider, name, mime_type, lang, category,
                   modified_time, content_hash, chunk_count, synced_at
            FROM kb_sources
            WHERE provider = ?
            """,
            (GDRIVE_PROVIDER,),
        )
        existing_by_id = {str(row["source_id"]): row for row in existing_rows}

        seen_ids: set[str] = set()
        added: list[str] = []
        modified: list[str] = []
        deleted: list[str] = []
        skipped: list[str] = []
        errors: list[GDriveSyncError] = []
        chunks_upserted = 0
        vectors_deleted = 0
        any_content_changed = False

        for gf in drive_files:
            seen_ids.add(gf.id)
            existing = existing_by_id.get(gf.id)

            if (
                not force
                and existing is not None
                and gf.modified_time
                and existing.get("modified_time") == gf.modified_time
            ):
                skipped.append(gf.id)
                continue

            try:
                content, _ = await fetch_drive_file_content(gf, auth, http_client=client)
                doc_hash = sha256_hex(content.replace("\r\n", "\n").replace("\r", "\n"))

                if not force and existing is not None and existing.get("content_hash") == doc_hash:
                    await db.execute(
                        """
                        UPDATE kb_sources
                        SET name = ?, mime_type = ?, modified_time = ?, synced_at = ?
                        WHERE source_id = ?
                        """,
                        (gf.name, gf.mime_type, gf.modified_time, synced_at, gf.id),
                        commit=True,
                    )
                    skipped.append(gf.id)
                    continue

                old_chunk_ids = await _get_chunk_ids_for_source(db, gf.id) if existing else []
                chunked = chunk_markdown_document(
                    content,
                    source_id=gf.id,
                    name=gf.name,
                    options=ChunkOptions(kb_version=previous_kb_version or "syncing"),
                )

                policy = await _source_policy(db, gf.id)
                if chunked.chunks:
                    vectors = await embeddings.embed(
                        [f"{c.title}\n\n{c.content}" for c in chunked.chunks]
                    )
                    if len(vectors) != len(chunked.chunks):
                        raise RuntimeError(
                            f'Embedding count mismatch for "{gf.name}": '
                            f"got {len(vectors)} for {len(chunked.chunks)} chunks."
                        )
                    records = [
                        VectorRecord(
                            id=chunk.id,
                            values=vectors[idx],
                            metadata={
                                "source_id": chunk.source_id,
                                "doc_id": chunk.doc_id,
                                "lang": chunk.lang,
                                "category": chunk.category,
                                "title": chunk.title,
                                "policy_id": policy,
                            },
                        )
                        for idx, chunk in enumerate(chunked.chunks)
                    ]
                    for i in range(0, len(records), _VECTOR_BATCH):
                        await vector_store.upsert(namespace, records[i : i + _VECTOR_BATCH])

                new_id_set = {c.id for c in chunked.chunks}
                stale_ids = [cid for cid in old_chunk_ids if cid not in new_id_set]
                if stale_ids:
                    for i in range(0, len(stale_ids), _VECTOR_BATCH):
                        await vector_store.delete_by_ids(
                            namespace, stale_ids[i : i + _VECTOR_BATCH]
                        )
                    vectors_deleted += len(stale_ids)

                async with db.transaction():
                    policy = await _source_policy(db, gf.id)
                    await _replace_source_chunks(db, gf.id, chunked.chunks)
                    await db.execute(
                        """
                        INSERT INTO kb_sources (
                          source_id, provider, name, mime_type, lang, category,
                          modified_time, content_hash, chunk_count, synced_at, policy_id
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(source_id) DO UPDATE SET
                          name = excluded.name,
                          mime_type = excluded.mime_type,
                          lang = excluded.lang,
                          category = excluded.category,
                          modified_time = excluded.modified_time,
                          content_hash = excluded.content_hash,
                          chunk_count = excluded.chunk_count,
                          synced_at = excluded.synced_at
                        """,
                        (
                            gf.id,
                            GDRIVE_PROVIDER,
                            gf.name,
                            gf.mime_type,
                            chunked.metadata.lang,
                            chunked.metadata.category,
                            gf.modified_time,
                            doc_hash,
                            len(chunked.chunks),
                            synced_at,
                            policy,
                        ),
                    )
                    await db.execute(
                        "DELETE FROM kb_retained_policies WHERE source_id = ?", (gf.id,)
                    )
                await sync_vector_policies(db, vector_store, gf.id, namespace)

                chunks_upserted += len(chunked.chunks)
                any_content_changed = True
                if existing is not None:
                    modified.append(gf.id)
                else:
                    added.append(gf.id)
            except Exception as exc:  # noqa: BLE001
                errors.append(GDriveSyncError(file_id=gf.id, name=gf.name, error=str(exc)))

        # Delete orphaned Drive sources
        for source_id, row in existing_by_id.items():
            if source_id in seen_ids:
                continue
            try:
                orphan_ids = await _get_chunk_ids_for_source(db, source_id)
                if orphan_ids:
                    for i in range(0, len(orphan_ids), _VECTOR_BATCH):
                        await vector_store.delete_by_ids(
                            namespace, orphan_ids[i : i + _VECTOR_BATCH]
                        )
                    vectors_deleted += len(orphan_ids)
                async with db.transaction():
                    await db.execute(
                        """
                        INSERT OR REPLACE INTO kb_retained_policies (source_id, policy_id)
                        SELECT source_id, policy_id FROM kb_sources
                        WHERE source_id = ? AND policy_id != ?
                        """,
                        (source_id, PUBLIC_POLICY),
                    )
                    await db.execute("DELETE FROM kb_chunks WHERE source_id = ?", (source_id,))
                    await db.execute("DELETE FROM kb_sources WHERE source_id = ?", (source_id,))
                deleted.append(source_id)
                any_content_changed = True
            except Exception as exc:  # noqa: BLE001
                errors.append(
                    GDriveSyncError(
                        file_id=source_id,
                        name=str(row.get("name") or source_id),
                        error=str(exc),
                    )
                )

        kb_version = previous_kb_version
        version_changed = False

        if any_content_changed or not kb_version:
            async with db.transaction():
                active_rows = await db.fetchall(
                    "SELECT content_hash, policy_id FROM kb_sources ORDER BY source_id ASC"
                )
                recomputed = compute_kb_version([version_hash(r) for r in active_rows])
                if recomputed != previous_kb_version:
                    kb_version = recomputed
                    version_changed = True
                    await db.execute(
                        "UPDATE kb_chunks SET kb_version = ? WHERE kb_version != ?",
                        (kb_version, kb_version),
                    )
                    await _set_meta_value(db, "kb_version", kb_version, synced_at)
            if version_changed:
                await publish_kb_version(db, kv)

        final_kb_version = kb_version or compute_kb_version([])
        if errors:
            status = f"partial:{len(errors)}_errors"
        elif any_content_changed:
            status = "ok:updated"
        else:
            status = "ok:unchanged"

        await _set_meta_value(db, "last_sync_at", synced_at, synced_at)
        await _set_meta_value(db, "last_sync_status", status, synced_at)

        return GDriveSyncResult(
            kb_version=final_kb_version,
            previous_kb_version=previous_kb_version,
            version_changed=version_changed,
            auth_mode=auth.mode,
            total_drive_files=len(drive_files),
            added=added,
            modified=modified,
            deleted=deleted,
            skipped=skipped,
            chunks_upserted=chunks_upserted,
            vectors_deleted=vectors_deleted,
            synced_at=synced_at,
            errors=errors,
        )
    finally:
        if owns_client:
            await client.aclose()
