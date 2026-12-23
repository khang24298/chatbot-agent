"""Hot-Data v2 Admin CRUD, Preview, Sync, Upload & Webhook routes (9 endpoints)."""

from __future__ import annotations

import base64
import json
import logging
import os
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError

from app.config import AppConfig
from app.hot_data.parsers import ParseOptions
from app.hot_data.reader import read_hot_data_from_bytes, read_hot_data_from_url
from app.hot_data.store import (
    apply_uploaded_hot_data,
    apply_webhook_hot_data,
    delete_hot_data_source,
    get_active_hot_version,
    get_hot_data_source,
    list_hot_data_sources,
    sync_due_hot_data_sources,
    sync_hot_data_source_from_url,
    upsert_hot_data_source,
)
from app.hot_data.types import (
    DEFAULT_HOT_DATA_MAX_CHARS,
    UpsertHotDataSourceInput,
    is_valid_hot_data_id,
)
from app.hot_data.webhook_adapters import list_webhook_adapters, verify_webhook_auth
from app.routes import authorize_admin, get_runtime

logger = logging.getLogger(__name__)
router = APIRouter()


class PreviewHotDataBody(BaseModel):
    url: str | None = None
    use_service_account: bool = Field(default=False, alias="useServiceAccount")
    sheet_name: str | None = Field(default=None, alias="sheetName")
    json_path: str | None = Field(default=None, alias="jsonPath")
    file_name: str | None = Field(default=None, alias="fileName")
    content_base64: str | None = Field(default=None, alias="contentBase64")
    inline_content: str | None = Field(default=None, alias="inlineContent")
    max_rows: int | None = Field(default=None, alias="maxRows", ge=1, le=500)
    max_chars: int = Field(default=DEFAULT_HOT_DATA_MAX_CHARS, alias="maxChars", ge=200, le=12_000)


class UploadHotDataBody(BaseModel):
    file_name: str = Field(..., alias="fileName", min_length=1, max_length=255)
    content_base64: str = Field(..., alias="contentBase64", min_length=1)
    content_type: str | None = Field(default=None, alias="contentType")


def _resolve_webhook_secret(config: AppConfig, env_name: str | None) -> str | None:
    if env_name:
        cleaned = env_name.strip()
        if cleaned in config.hot_data_webhook_secrets and config.hot_data_webhook_secrets[cleaned]:
            return config.hot_data_webhook_secrets[cleaned]
        val = os.environ.get(cleaned)
        if val and val.strip():
            return val.strip()
    return config.hot_data_webhook_secrets.get("HOT_DATA_WEBHOOK_SECRET")


@router.get("/api/admin/hot-data")
async def api_admin_list_hot_data(request: Request) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "hot:read")
    if auth_err is not None:
        return auth_err

    sources = await list_hot_data_sources(rt.db, enabled_only=False, use_cache=False)
    hot_version = await get_active_hot_version(rt.kv, rt.db)
    active_always_chars = sum(
        len(s.cached_content)
        for s in sources
        if s.enabled and s.inject_mode == "always" and s.cached_content.strip()
    )
    return JSONResponse(
        {
            "hotVersion": hot_version,
            "maxTotalChars": rt.config.hot_data_max_total_chars,
            "activeAlwaysChars": active_always_chars,
            "webhookAdapters": list_webhook_adapters(),
            "sources": [s.to_summary_dict() for s in sources],
        }
    )


@router.post("/api/admin/hot-data/preview")
async def api_admin_preview_hot_data(request: Request) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "hot:write")
    if auth_err is not None:
        return auth_err

    try:
        raw = await request.json()
        parsed = PreviewHotDataBody.model_validate(raw)
    except (ValueError, ValidationError) as exc:
        return JSONResponse(
            {"error": "Invalid preview payload", "detail": str(exc)}, status_code=400
        )

    opts = ParseOptions(
        max_rows=parsed.max_rows,
        max_chars=parsed.max_chars,
        sheet_name=parsed.sheet_name,
        json_path=parsed.json_path,
    )

    try:
        if parsed.url:
            res = await read_hot_data_from_url(
                parsed.url,
                use_service_account=parsed.use_service_account,
                service_account_email=rt.config.gdrive_service_account_email,
                private_key_pem=rt.config.gdrive_private_key_pem,
                api_key=rt.config.gdrive_api_key,
                timeout_ms=rt.config.hot_data_fetch_timeout_ms,
                parse_options=opts,
                http_client=rt.http_client,
            )
            return JSONResponse(
                {
                    "ok": True,
                    "detectedFormat": res.detected_format,
                    "rowCount": res.row_count,
                    "chars": len(res.content),
                    "truncated": res.truncated,
                    "fetchUrl": res.fetch_url,
                    "normalizedUrl": res.fetch_url,
                    "preview": res.content,
                    "previewMarkdown": res.content,
                }
            )

        if parsed.content_base64 and parsed.file_name:
            try:
                raw_bytes = base64.b64decode(parsed.content_base64)
            except Exception:  # noqa: BLE001
                return JSONResponse({"error": "Invalid base64 content"}, status_code=400)
            res = read_hot_data_from_bytes(
                raw_bytes,
                file_name=parsed.file_name,
                parse_options=opts,
            )
            return JSONResponse(
                {
                    "ok": True,
                    "detectedFormat": res.detected_format,
                    "rowCount": res.row_count,
                    "chars": len(res.content),
                    "truncated": res.truncated,
                    "preview": res.content,
                    "previewMarkdown": res.content,
                }
            )

        if parsed.inline_content is not None:
            res = read_hot_data_from_bytes(
                parsed.inline_content.encode("utf-8"),
                file_name=parsed.file_name,
                parse_options=opts,
            )
            return JSONResponse(
                {
                    "ok": True,
                    "detectedFormat": res.detected_format,
                    "rowCount": res.row_count,
                    "chars": len(res.content),
                    "truncated": res.truncated,
                    "preview": res.content,
                    "previewMarkdown": res.content,
                }
            )

        return JSONResponse(
            {"error": "Provide url, fileName+contentBase64, or inlineContent"},
            status_code=400,
        )
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": str(exc)}, status_code=400)


@router.post("/api/admin/hot-data/sync-all")
async def api_admin_sync_all_hot_data(request: Request) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "hot:write")
    if auth_err is not None:
        return auth_err

    force = True
    try:
        raw = await request.json()
        if isinstance(raw, dict) and isinstance(raw.get("force"), bool):
            force = raw["force"]
    except Exception:  # noqa: BLE001
        pass

    result = await sync_due_hot_data_sources(
        db=rt.db,
        kv=rt.kv,
        force_all=force,
        service_account_email=rt.config.gdrive_service_account_email,
        private_key_pem=rt.config.gdrive_private_key_pem,
        api_key=rt.config.gdrive_api_key,
        timeout_ms=rt.config.hot_data_fetch_timeout_ms,
        http_client=rt.http_client,
        now=rt.now_dt(),
    )
    return JSONResponse(result)


@router.get("/api/admin/hot-data/{source_id}")
async def api_admin_get_hot_data(request: Request, source_id: str) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "hot:read")
    if auth_err is not None:
        return auth_err

    if not is_valid_hot_data_id(source_id):
        return JSONResponse({"error": "Invalid hot-data ID"}, status_code=400)

    source = await get_hot_data_source(rt.db, source_id)
    if source is None:
        return JSONResponse({"error": "Hot-data source not found"}, status_code=404)
    return JSONResponse({"source": source.to_api_dict(), **source.to_api_dict()})


@router.put("/api/admin/hot-data/{source_id}")
async def api_admin_put_hot_data(request: Request, source_id: str) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "hot:write")
    if auth_err is not None:
        return auth_err

    if not is_valid_hot_data_id(source_id):
        return JSONResponse({"error": "Invalid hot-data ID"}, status_code=400)

    try:
        raw = await request.json()
        parsed = UpsertHotDataSourceInput.model_validate(raw)
    except (ValueError, ValidationError) as exc:
        return JSONResponse(
            {"error": "Invalid hot-data payload", "detail": str(exc)}, status_code=400
        )

    try:
        source, hot_version = await upsert_hot_data_source(
            db=rt.db,
            kv=rt.kv,
            source_id=source_id,
            data=parsed,
            now=rt.now_dt(),
        )
        sync_res_dict: dict[str, Any] | None = None
        if parsed.sync_now and source.input_mode == "url" and source.source_config.url:
            sync_res = await sync_hot_data_source_from_url(
                db=rt.db,
                kv=rt.kv,
                source=source,
                origin="manual",
                service_account_email=rt.config.gdrive_service_account_email,
                private_key_pem=rt.config.gdrive_private_key_pem,
                api_key=rt.config.gdrive_api_key,
                timeout_ms=rt.config.hot_data_fetch_timeout_ms,
                http_client=rt.http_client,
                now=rt.now_dt(),
            )
            hot_version = sync_res.hot_version
            sync_res_dict = sync_res.to_api_dict()
            refreshed = await get_hot_data_source(rt.db, source_id)
            if refreshed is not None:
                source = refreshed

        payload: dict[str, Any] = {
            "ok": True,
            "hotVersion": hot_version,
            "source": source.to_api_dict(),
        }
        if sync_res_dict is not None:
            payload["sync"] = sync_res_dict
            if sync_res_dict.get("error"):
                payload["syncError"] = sync_res_dict["error"]
        return JSONResponse(payload)
    except Exception as exc:  # noqa: BLE001
        logger.warning("PUT /api/admin/hot-data/%s failed: %s", source_id, exc)
        return JSONResponse({"error": str(exc)}, status_code=400)


@router.delete("/api/admin/hot-data/{source_id}")
async def api_admin_delete_hot_data(request: Request, source_id: str) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "hot:write")
    if auth_err is not None:
        return auth_err

    if not is_valid_hot_data_id(source_id):
        return JSONResponse({"error": "Invalid hot-data ID"}, status_code=400)

    deleted, hot_version = await delete_hot_data_source(
        rt.db,
        rt.kv,
        source_id,
        now=rt.now_dt(),
    )
    return JSONResponse({"ok": True, "deleted": deleted, "hotVersion": hot_version})


@router.post("/api/admin/hot-data/{source_id}/sync")
async def api_admin_sync_one_hot_data(request: Request, source_id: str) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "hot:write")
    if auth_err is not None:
        return auth_err

    if not is_valid_hot_data_id(source_id):
        return JSONResponse({"error": "Invalid hot-data ID"}, status_code=400)

    source = await get_hot_data_source(rt.db, source_id)
    if source is None:
        return JSONResponse({"error": "Hot-data source not found"}, status_code=404)

    res = await sync_hot_data_source_from_url(
        db=rt.db,
        kv=rt.kv,
        source=source,
        origin="manual",
        service_account_email=rt.config.gdrive_service_account_email,
        private_key_pem=rt.config.gdrive_private_key_pem,
        api_key=rt.config.gdrive_api_key,
        timeout_ms=rt.config.hot_data_fetch_timeout_ms,
        http_client=rt.http_client,
        now=rt.now_dt(),
    )
    return JSONResponse(res.to_api_dict(), status_code=200 if res.ok else 400)


@router.post("/api/admin/hot-data/{source_id}/upload")
async def api_admin_upload_hot_data(request: Request, source_id: str) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "hot:write")
    if auth_err is not None:
        return auth_err

    if not is_valid_hot_data_id(source_id):
        return JSONResponse({"error": "Invalid hot-data ID"}, status_code=400)

    source = await get_hot_data_source(rt.db, source_id)
    if source is None:
        return JSONResponse({"error": "Hot-data source not found"}, status_code=404)

    try:
        raw = await request.json()
        parsed = UploadHotDataBody.model_validate(raw)
    except (ValueError, ValidationError) as exc:
        return JSONResponse(
            {"error": "Invalid upload payload", "detail": str(exc)}, status_code=400
        )

    try:
        raw_bytes = base64.b64decode(parsed.content_base64)
    except Exception:  # noqa: BLE001
        return JSONResponse({"error": "Invalid base64 content"}, status_code=400)

    try:
        res = await apply_uploaded_hot_data(
            db=rt.db,
            kv=rt.kv,
            source=source,
            data=raw_bytes,
            file_name=parsed.file_name,
            content_type=parsed.content_type,
            now=rt.now_dt(),
        )
        return JSONResponse(res.to_api_dict())
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": str(exc)}, status_code=400)


@router.post("/api/hot-data/webhook/{source_id}")
async def api_hot_data_webhook(request: Request, source_id: str) -> JSONResponse:
    rt = get_runtime(request)
    if not is_valid_hot_data_id(source_id):
        return JSONResponse({"error": "Invalid hot-data ID"}, status_code=400)

    source = await get_hot_data_source(rt.db, source_id)
    if source is None:
        return JSONResponse({"error": "Hot-data source not found"}, status_code=404)

    if source.input_mode != "webhook" and not source.source_config.webhook_enabled:
        return JSONResponse(
            {"error": "Webhook push is not enabled for this source"}, status_code=403
        )

    expected_secret = _resolve_webhook_secret(rt.config, source.source_config.webhook_secret_env)
    if not expected_secret:
        return JSONResponse(
            {"error": "Webhook secret is not configured on server"}, status_code=503
        )

    raw_bytes = await request.body()
    raw_body = raw_bytes.decode("utf-8", errors="replace")

    auth_res = verify_webhook_auth(
        headers=request.headers,
        raw_body=raw_body,
        expected_secret=expected_secret,
    )
    if not auth_res.ok:
        return JSONResponse({"error": auth_res.reason or "Unauthorized"}, status_code=401)

    parsed_body: Any = None
    try:
        parsed_body = json.loads(raw_body)
    except ValueError:
        parsed_body = None

    try:
        res = await apply_webhook_hot_data(
            db=rt.db,
            kv=rt.kv,
            source=source,
            headers=request.headers,
            raw_body=raw_body,
            parsed_body=parsed_body,
            now=rt.now_dt(),
        )
        payload = res.to_api_dict()
        payload["authMethod"] = auth_res.method
        payload["adapterUsed"] = res.adapter
        return JSONResponse(payload)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": str(exc)}, status_code=400)
