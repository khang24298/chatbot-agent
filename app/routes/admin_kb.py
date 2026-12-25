"""Admin Knowledge Base routes (7 endpoints)."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from app.cache.exact_cache import get_active_kb_version
from app.rag.gdrive_sync import sync_google_drive_kb
from app.rag.kb_admin import (
    UnknownKnowledgeBase,
    UpsertKbDocInput,
    delete_kb_doc,
    get_kb_doc,
    list_kb_docs,
    sync_vector_policies,
    upsert_kb_doc,
    validate_kb_source_id,
)
from app.rag.retriever import KB_VECTOR_NAMESPACE
from app.routes import authorize_admin, get_runtime
from app.storage.vector_store import VectorRecord

logger = logging.getLogger(__name__)
router = APIRouter()


@router.post("/api/admin/kb/sync")
async def api_admin_kb_sync(request: Request) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "kb:write")
    if auth_err is not None:
        return auth_err

    if not rt.config.gdrive_folder_id:
        return JSONResponse(
            {"error": "GDRIVE_FOLDER_ID is not configured"},
            status_code=400,
        )

    force = False
    try:
        body = await request.json()
        if isinstance(body, dict) and body.get("force") is True:
            force = True
    except Exception:  # noqa: BLE001
        pass

    try:
        result = await sync_google_drive_kb(
            rt.db,
            rt.kv,
            rt.vector_store,
            rt.get_embeddings(),
            folder_id=rt.config.gdrive_folder_id,
            service_account_email=rt.config.gdrive_service_account_email,
            private_key_pem=rt.config.gdrive_private_key_pem,
            api_key=rt.config.gdrive_api_key,
            force=force,
            http_client=rt.http_client,
            now=rt.now,
        )
        return JSONResponse(
            {
                "kbVersion": result.kb_version,
                "previousKbVersion": result.previous_kb_version,
                "versionChanged": result.version_changed,
                "authMode": result.auth_mode,
                "totalDriveFiles": result.total_drive_files,
                "added": result.added,
                "modified": result.modified,
                "deleted": result.deleted,
                "skipped": result.skipped,
                "chunksUpserted": result.chunks_upserted,
                "vectorsDeleted": result.vectors_deleted,
                "syncedAt": result.synced_at,
                "errors": [
                    {"fileId": e.file_id, "name": e.name, "error": e.error} for e in result.errors
                ],
            }
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("/api/admin/kb/sync failed: %s", exc)
        return JSONResponse({"error": str(exc)}, status_code=500)


@router.post("/api/admin/kb/reindex")
async def api_admin_kb_reindex(request: Request) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "kb:write")
    if auth_err is not None:
        return auth_err

    try:
        rows = await rt.db.fetchall(
            """
            SELECT id, source_id, doc_id, lang, category, title, content, policy_id
            FROM kb_chunks
            ORDER BY id ASC
            """
        )
        if not rows:
            return JSONResponse({"indexed": 0, "batches": 0, "message": "No chunks in kb_chunks"})

        embeddings = rt.get_embeddings()
        batch_size = 50
        indexed = 0
        batches = 0

        for i in range(0, len(rows), batch_size):
            batch = rows[i : i + batch_size]
            vectors = await embeddings.embed(
                [f"{row['title']}\n\n{row['content']}" for row in batch]
            )
            records = [
                VectorRecord(
                    id=str(row["id"]),
                    values=vectors[idx],
                    metadata={
                        "source_id": str(row["source_id"]),
                        "doc_id": str(row["doc_id"]),
                        "lang": str(row["lang"]),
                        "category": str(row["category"]),
                        "title": str(row["title"]),
                        "policy_id": str(row["policy_id"]),
                    },
                )
                for idx, row in enumerate(batch)
            ]
            await rt.vector_store.upsert(KB_VECTOR_NAMESPACE, records)
            # Policies may have changed while embedding.
            for source_id in {str(row["source_id"]) for row in batch}:
                await sync_vector_policies(rt.db, rt.vector_store, source_id)
            indexed += len(batch)
            batches += 1

        return JSONResponse({"indexed": indexed, "batches": batches})
    except Exception as exc:  # noqa: BLE001
        logger.warning("/api/admin/kb/reindex failed: %s", exc)
        return JSONResponse({"error": str(exc)}, status_code=500)


@router.get("/api/admin/kb/status")
async def api_admin_kb_status(request: Request) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "kb:read")
    if auth_err is not None:
        return auth_err

    kb_version = await get_active_kb_version(rt.kv, rt.db)
    meta_rows = await rt.db.fetchall("SELECT key, value, updated_at FROM kb_meta")
    source_rows = await rt.db.fetchall(
        """
        SELECT source_id, provider, name, lang, category, modified_time, chunk_count, synced_at,
               policy_id AS accessPolicy
        FROM kb_sources
        ORDER BY synced_at DESC
        """
    )
    chunk_row = await rt.db.fetchone("SELECT COUNT(*) AS count FROM kb_chunks")
    sem_row = await rt.db.fetchone("SELECT COUNT(*) AS count FROM semantic_cache_entries")

    meta: dict[str, dict[str, Any]] = {
        str(r["key"]): {"value": r["value"], "updatedAt": r["updated_at"]} for r in meta_rows
    }

    return JSONResponse(
        {
            "kbVersion": kb_version,
            "chunkCount": int(chunk_row["count"]) if chunk_row else 0,
            "semanticCacheCount": int(sem_row["count"]) if sem_row else 0,
            "meta": meta,
            "sources": source_rows,
        }
    )


@router.get("/api/admin/kb/docs")
async def api_admin_list_kb_docs(request: Request) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "kb:read")
    if auth_err is not None:
        return auth_err

    kb_version = await get_active_kb_version(rt.kv, rt.db)
    docs = await list_kb_docs(rt.db)
    return JSONResponse(
        {
            "kbVersion": kb_version,
            "docs": [d.to_api_dict() for d in docs],
        }
    )


@router.get("/api/admin/kb/docs/{source_id}")
async def api_admin_get_kb_doc(request: Request, source_id: str) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "kb:read")
    if auth_err is not None:
        return auth_err

    try:
        clean_id = validate_kb_source_id(source_id)
    except ValueError:
        return JSONResponse({"error": "Invalid sourceId format"}, status_code=400)

    doc = await get_kb_doc(rt.db, clean_id)
    if doc is None:
        return JSONResponse({"error": "Document not found"}, status_code=404)
    return JSONResponse(doc.to_api_dict())


@router.put("/api/admin/kb/docs/{source_id}")
async def api_admin_put_kb_doc(request: Request, source_id: str) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "kb:write")
    if auth_err is not None:
        return auth_err

    try:
        clean_id = validate_kb_source_id(source_id)
    except ValueError:
        return JSONResponse(
            {"error": "Invalid sourceId (use letters, digits, ., _, :, -)"},
            status_code=400,
        )

    try:
        raw = await request.json()
        parsed = UpsertKbDocInput.model_validate(raw)
    except (ValueError, ValidationError) as exc:
        return JSONResponse(
            {"error": "Invalid KB document payload", "detail": str(exc)}, status_code=400
        )

    try:
        res = await upsert_kb_doc(
            rt.db,
            rt.kv,
            rt.vector_store,
            rt.get_embeddings(),
            source_id=clean_id,
            name=parsed.name,
            lang=parsed.lang,
            category=parsed.category,
            content=parsed.content,
            access_policy=parsed.access_policy,
            now=rt.now_dt(),
        )
        return JSONResponse({"ok": True, **res.to_api_dict()})
    except UnknownKnowledgeBase as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except Exception as exc:  # noqa: BLE001
        logger.warning("PUT /api/admin/kb/docs failed: %s", exc)
        return JSONResponse({"error": str(exc)}, status_code=500)


@router.delete("/api/admin/kb/docs/{source_id}")
async def api_admin_delete_kb_doc(request: Request, source_id: str) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "kb:write")
    if auth_err is not None:
        return auth_err

    try:
        clean_id = validate_kb_source_id(source_id)
    except ValueError:
        return JSONResponse({"error": "Invalid sourceId format"}, status_code=400)

    try:
        res = await delete_kb_doc(
            rt.db,
            rt.kv,
            rt.vector_store,
            source_id=clean_id,
            now=rt.now_dt(),
        )
        return JSONResponse({"ok": True, **res.to_api_dict()})
    except Exception as exc:  # noqa: BLE001
        logger.warning("DELETE /api/admin/kb/docs failed: %s", exc)
        return JSONResponse({"error": str(exc)}, status_code=500)
