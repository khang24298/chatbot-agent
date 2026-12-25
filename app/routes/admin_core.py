"""Admin UI, metrics, quota, secret vault keys, and model routing routes (11 endpoints)."""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import time
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field, ValidationError

from app.admin.ui import render_admin_page
from app.agent.loop import get_utc_day_key
from app.llm.factory import create_llm_adapter_for_route, is_route_api_key_configured
from app.llm.fallback_router import extract_error_status
from app.llm.openai_codex_auth import is_codex_connected
from app.llm.routing_store import (
    delete_routing_config_override,
    list_route_health,
    load_effective_routing_config,
    reset_route_cooldowns,
    save_routing_config,
)
from app.llm.routing_types import (
    ModelRouteConfig,
    ModelRoutingConfigInput,
    validate_api_key_name,
)
from app.llm.secret_vault import (
    delete_vault_api_key,
    list_api_key_statuses,
    load_vault_key_map,
    upsert_vault_api_key,
)
from app.llm.types import ImageAttachment, LLMMessage, LLMRequest
from app.routes import authorize_admin, get_runtime
from app.routes.admin_codex import codex_connection_for

logger = logging.getLogger(__name__)
router = APIRouter()

# 1x1 transparent PNG used for vision route probe
_PROBE_PNG_BASE64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="


class UpsertKeyBody(BaseModel):
    value: str = Field(..., min_length=1, max_length=2048)


class ResetCooldownBody(BaseModel):
    route_id: str | None = Field(default=None, alias="routeId")


class TestModelRouteBody(BaseModel):
    mode: Literal["text", "vision"] = "text"
    route: ModelRouteConfig | None = None
    route_id: str | None = Field(default=None, alias="routeId")


def _quota_status(pct: float) -> Literal["ok", "warning", "critical"]:
    if pct >= 90.0:
        return "critical"
    if pct >= 75.0:
        return "warning"
    return "ok"


@router.get("/admin", response_class=HTMLResponse)
async def get_admin_ui() -> HTMLResponse:
    return HTMLResponse(
        content=render_admin_page(),
        headers={"Cache-Control": "no-store"},
    )


@router.get("/api/admin/metrics")
async def api_admin_metrics(request: Request, days: int = 14) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "metrics:read")
    if auth_err is not None:
        return auth_err

    bounded_days = max(1, min(90, int(days)))
    rows = await rt.db.fetchall(
        """
        SELECT day, total_requests, l0_hits, l1_hits, llm_calls,
               input_tokens, cached_input_tokens, output_tokens, est_cost_usd
        FROM daily_usage_metrics
        ORDER BY day DESC
        LIMIT ?
        """,
        (bounded_days,),
    )
    lead_row = await rt.db.fetchone("SELECT COUNT(*) AS count FROM handoff_leads")

    total_requests = sum(int(r["total_requests"] or 0) for r in rows)
    l0_hits = sum(int(r["l0_hits"] or 0) for r in rows)
    l1_hits = sum(int(r["l1_hits"] or 0) for r in rows)
    llm_calls = sum(int(r["llm_calls"] or 0) for r in rows)
    input_tokens = sum(int(r["input_tokens"] or 0) for r in rows)
    cached_input_tokens = sum(int(r["cached_input_tokens"] or 0) for r in rows)
    output_tokens = sum(int(r["output_tokens"] or 0) for r in rows)
    est_cost_usd = round(sum(float(r["est_cost_usd"] or 0.0) for r in rows), 6)

    cache_hit_rate = round((l0_hits + l1_hits) / total_requests, 4) if total_requests > 0 else 0.0
    prompt_cache_hit_rate = (
        round(cached_input_tokens / input_tokens, 4) if input_tokens > 0 else 0.0
    )

    return JSONResponse(
        {
            "days": bounded_days,
            "totals": {
                "totalRequests": total_requests,
                "l0Hits": l0_hits,
                "l1Hits": l1_hits,
                "llmCalls": llm_calls,
                "cacheHitRate": cache_hit_rate,
                "promptCacheHitRate": prompt_cache_hit_rate,
                "inputTokens": input_tokens,
                "cachedInputTokens": cached_input_tokens,
                "outputTokens": output_tokens,
                "estCostUsd": est_cost_usd,
            },
            "handoffLeadCount": int(lead_row["count"]) if lead_row else 0,
            "daily": rows,
        }
    )


@router.get("/api/admin/quota")
async def api_admin_quota(request: Request) -> JSONResponse:
    """Self-hosted Docker/SQLite storage, vector, KV, and daily LLM token budget status."""
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "metrics:read")
    if auth_err is not None:
        return auth_err

    today = get_utc_day_key(rt.now_dt())
    rows = await rt.db.fetchall(
        """
        SELECT day, total_requests, l0_hits, l1_hits, llm_calls,
               input_tokens, cached_input_tokens, output_tokens, est_cost_usd
        FROM daily_usage_metrics
        ORDER BY day DESC
        LIMIT 30
        """
    )
    chunk_row = await rt.db.fetchone("SELECT COUNT(*) AS count FROM kb_chunks")
    sem_row = await rt.db.fetchone("SELECT COUNT(*) AS count FROM semantic_cache_entries")
    lead_row = await rt.db.fetchone("SELECT COUNT(*) AS count FROM handoff_leads")
    vec_row = await rt.db.fetchone("SELECT COUNT(*) AS count FROM vector_entries")
    kv_row = await rt.db.fetchone("SELECT COUNT(*) AS count FROM kv_entries")

    today_row = next((r for r in rows if str(r["day"]) == today), None)
    today_requests = int(today_row["total_requests"] or 0) if today_row else 0
    today_tokens = (
        int(today_row["input_tokens"] or 0) + int(today_row["output_tokens"] or 0)
        if today_row
        else 0
    )

    budget_limit = rt.config.daily_token_budget
    budget_pct = round((today_tokens / budget_limit) * 100.0, 2) if budget_limit > 0 else 0.0
    budget_status = _quota_status(budget_pct) if budget_limit > 0 else "ok"

    db_path = rt.config.database_path
    sqlite_db_bytes = 0
    disk_free_bytes = 0
    disk_total_bytes = 0
    if db_path and db_path != ":memory:":
        try:
            if os.path.exists(db_path):
                sqlite_db_bytes = os.path.getsize(db_path)
            parent_dir = os.path.dirname(os.path.abspath(db_path)) or "."
            usage = shutil.disk_usage(parent_dir)
            disk_free_bytes = usage.free
            disk_total_bytes = usage.total
        except OSError:
            pass

    disk_used_pct = (
        round(((disk_total_bytes - disk_free_bytes) / disk_total_bytes) * 100.0, 2)
        if disk_total_bytes > 0
        else 0.0
    )
    disk_status = _quota_status(disk_used_pct) if disk_total_bytes > 0 else "ok"

    kb_chunks = int(chunk_row["count"]) if chunk_row else 0
    sem_entries = int(sem_row["count"]) if sem_row else 0
    handoff_leads = int(lead_row["count"]) if lead_row else 0
    vector_count = int(vec_row["count"]) if vec_row else (kb_chunks + sem_entries)
    kv_entries = int(kv_row["count"]) if kv_row else 0

    alerts: list[str] = []
    if budget_status in ("warning", "critical"):
        alerts.append(f"Daily LLM token budget at {budget_pct}% ({today_tokens}/{budget_limit}).")
    if disk_status in ("warning", "critical"):
        alerts.append(f"Host disk usage at {disk_used_pct}%.")

    return JSONResponse(
        {
            "utcDay": today,
            "runtime": "self-hosted-docker-sqlite",
            "providers": {
                "llm": rt.config.llm_provider,
                "embedding": rt.config.embedding_provider,
                "kvBackend": rt.config.kv_backend,
            },
            "llmTokenBudgetDaily": {
                "used": today_tokens,
                "limit": budget_limit,
                "pct": budget_pct,
                "status": budget_status,
            },
            "storage": {
                "sqliteDbPath": db_path,
                "sqliteDbBytes": sqlite_db_bytes,
                "diskFreeBytes": disk_free_bytes,
                "diskTotalBytes": disk_total_bytes,
                "diskUsedPct": disk_used_pct,
                "diskStatus": disk_status,
                "vectorCount": vector_count,
                "kvEntries": kv_entries,
                "kbChunks": kb_chunks,
                "semanticCacheEntries": sem_entries,
                "handoffLeads": handoff_leads,
            },
            "requestsToday": today_requests,
            "alerts": alerts,
        }
    )


@router.get("/api/admin/keys")
async def api_admin_list_keys(request: Request) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "secrets:read")
    if auth_err is not None:
        return auth_err

    keys = await list_api_key_statuses(rt.db, rt.config)
    return JSONResponse({"keys": [k.to_api_dict() for k in keys]})


@router.put("/api/admin/keys/{name}")
async def api_admin_put_key(request: Request, name: str) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "secrets:write")
    if auth_err is not None:
        return auth_err

    try:
        clean_name = validate_api_key_name(name)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)

    try:
        raw = await request.json()
        parsed = UpsertKeyBody.model_validate(raw)
    except (ValueError, ValidationError):
        return JSONResponse({"error": "Invalid key payload"}, status_code=400)

    try:
        status = await upsert_vault_api_key(
            rt.db,
            rt.config,
            clean_name,
            parsed.value,
            now=rt.now_dt(),
        )
        all_keys = await list_api_key_statuses(rt.db, rt.config)
        return JSONResponse(
            {
                "ok": True,
                "key": status.to_api_dict(),
                "keys": [k.to_api_dict() for k in all_keys],
            }
        )
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@router.delete("/api/admin/keys/{name}")
async def api_admin_delete_key(request: Request, name: str) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "secrets:write")
    if auth_err is not None:
        return auth_err

    try:
        clean_name = validate_api_key_name(name)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)

    res = await delete_vault_api_key(rt.db, rt.config, clean_name, now=rt.now_dt())
    all_keys = await list_api_key_statuses(rt.db, rt.config)
    return JSONResponse(
        {
            "ok": True,
            "deleted": res.deleted,
            "key": res.status.to_api_dict(),
            "keys": [k.to_api_dict() for k in all_keys],
        }
    )


@router.get("/api/admin/models")
async def api_admin_get_models(request: Request) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "models:read")
    if auth_err is not None:
        return auth_err

    effective = await load_effective_routing_config(
        rt.db,
        rt.config,
        bypass_cache=True,
        now=rt.now,
    )
    health = await list_route_health(rt.db)
    # Masked vault values are only for those allowed to see the vault.
    available_keys = (
        await list_api_key_statuses(rt.db, rt.config)
        if request.state.admin_actor.can("secrets:read")
        else []
    )

    return JSONResponse(
        {
            "source": effective.source,
            "config": effective.config.to_api_dict(),
            "health": [h.to_api_dict() for h in health],
            "availableKeyEnvs": [k.to_api_dict() for k in available_keys],
            "codexConnection": await codex_connection_for(request),
        }
    )


@router.put("/api/admin/models")
async def api_admin_put_models(request: Request) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "models:write")
    if auth_err is not None:
        return auth_err

    try:
        raw = await request.json()
        # In a thread: it looks up each baseUrl in DNS.
        parsed = await asyncio.to_thread(ModelRoutingConfigInput.model_validate, raw)
    except (ValueError, ValidationError) as exc:
        return JSONResponse(
            {"error": "Invalid model routing configuration", "detail": str(exc)},
            status_code=400,
        )

    saved = await save_routing_config(rt.db, parsed, now=rt.now_dt())
    vault_keys = await load_vault_key_map(rt.db, rt.config, bypass_cache=True, now=rt.now)
    codex_connected = await is_codex_connected(rt.db, rt.config, now=rt.now)
    warnings: list[str] = []
    for route in saved.routes:
        if not route.enabled or is_route_api_key_configured(
            route, rt.config, vault_keys, codex_connected=codex_connected
        ):
            continue
        if route.provider == "openai-codex":
            warnings.append(f'Route "{route.id}" needs a connected OpenAI / ChatGPT account.')
        else:
            warnings.append(
                f'Route "{route.id}" references unconfigured API key "{route.api_key_env or "default"}".'
            )

    return JSONResponse(
        {
            "ok": True,
            "source": "db",
            "config": saved.to_api_dict(),
            "warnings": warnings,
        }
    )


@router.delete("/api/admin/models")
async def api_admin_delete_models(request: Request) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "models:write")
    if auth_err is not None:
        return auth_err

    await delete_routing_config_override(rt.db)
    effective = await load_effective_routing_config(
        rt.db,
        rt.config,
        bypass_cache=True,
        now=rt.now,
    )
    return JSONResponse(
        {
            "ok": True,
            "source": effective.source,
            "config": effective.config.to_api_dict(),
        }
    )


@router.post("/api/admin/models/reset-cooldown")
async def api_admin_reset_cooldown(request: Request) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "models:write")
    if auth_err is not None:
        return auth_err

    route_id: str | None = None
    try:
        raw = await request.json()
        if isinstance(raw, dict):
            parsed = ResetCooldownBody.model_validate(raw)
            route_id = parsed.route_id
    except (ValueError, ValidationError):
        pass

    await reset_route_cooldowns(rt.db, route_id=route_id, now=rt.now_dt())
    return JSONResponse({"ok": True, "routeId": route_id or "all"})


@router.post("/api/admin/models/test")
async def api_admin_test_model(request: Request) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "models:write")
    if auth_err is not None:
        return auth_err

    try:
        raw = await request.json()
        parsed = TestModelRouteBody.model_validate(raw)
    except (ValueError, ValidationError) as exc:
        return JSONResponse(
            {"error": "Invalid test route payload", "detail": str(exc)},
            status_code=400,
        )

    route = parsed.route
    if route is None and parsed.route_id:
        effective = await load_effective_routing_config(
            rt.db,
            rt.config,
            bypass_cache=True,
            now=rt.now,
        )
        route = next((r for r in effective.config.routes if r.id == parsed.route_id), None)
        if route is None:
            return JSONResponse(
                {"error": f'Route "{parsed.route_id}" not found'},
                status_code=404,
            )
    if route is None:
        return JSONResponse(
            {"error": "Provide either route or routeId"},
            status_code=400,
        )

    vault_keys = await load_vault_key_map(rt.db, rt.config, bypass_cache=True, now=rt.now)
    started = time.monotonic()

    try:
        adapter = create_llm_adapter_for_route(
            route,
            rt.config,
            db=rt.db,
            http_client=rt.http_client,
            vault_keys=vault_keys,
        )
        if parsed.mode == "vision":
            msg = LLMMessage(
                role="user",
                content="Reply with OK if you can see this 1x1 test image.",
                images=[ImageAttachment(mime_type="image/png", data=_PROBE_PNG_BASE64)],
            )
        else:
            msg = LLMMessage(role="user", content="Reply with OK.")

        resp = await adapter.complete(
            LLMRequest(
                model=route.model,
                messages=[msg],
                max_tokens=32,
                temperature=0.0,
                reasoning_effort=route.reasoning_effort,
                timeout_ms=route.timeout_ms or 20_000,
            )
        )
        latency_ms = max(0, int((time.monotonic() - started) * 1000))
        ok = resp.finish_reason != "error" and bool(resp.content.strip())
        return JSONResponse(
            {
                "ok": ok,
                "mode": parsed.mode,
                "routeId": route.id,
                "provider": route.provider,
                "model": route.model,
                "latencyMs": latency_ms,
                "preview": resp.content.strip()[:200],
            }
        )
    except Exception as exc:  # noqa: BLE001
        latency_ms = max(0, int((time.monotonic() - started) * 1000))
        status = extract_error_status(exc)
        return JSONResponse(
            {
                "ok": False,
                "mode": parsed.mode,
                "routeId": route.id,
                "provider": route.provider,
                "model": route.model,
                "latencyMs": latency_ms,
                "status": status,
                "error": str(exc)[:300],
            }
        )
