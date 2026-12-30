"""FastAPI entrypoint, lifespan (migrations + APScheduler cron), and app factory."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import FastAPI

from app.channels.registry import ChannelRegistry, discover_adapters
from app.channels.worker import ChannelWorker
from app.config import AppConfig, load_config
from app.hot_data.store import sync_due_hot_data_sources
from app.learning.proactive import run_channel_proactive_sweep
from app.learning.synthesizer import check_and_run_daily_learning
from app.llm.types import EmbeddingAdapter
from app.rag.gdrive_sync import sync_google_drive_kb
from app.routes import AgentDepsFactory, AppRuntime
from app.routes.admin_access import router as admin_access_router
from app.routes.admin_bots import router as admin_bots_router
from app.routes.admin_codex import router as admin_codex_router
from app.routes.admin_conversations import router as admin_conversations_router
from app.routes.admin_core import router as admin_core_router
from app.routes.admin_kb import router as admin_kb_router
from app.routes.admin_learning import router as admin_learning_router
from app.routes.admin_roles import router as admin_roles_router
from app.routes.admin_sales import router as admin_sales_router
from app.routes.channels import router as channels_router
from app.routes.hot_data import router as hot_data_router
from app.routes.public import router as public_router
from app.security.middleware import AdminAuditMiddleware, StrictCORSMiddleware
from app.storage.db import Database
from app.storage.kv_store import KVStore, RedisKVStore, SQLiteKVStore
from app.storage.vector_store import SQLiteNumpyVectorStore, VectorStore

logger = logging.getLogger(__name__)


async def run_scheduled_sync(rt: AppRuntime) -> dict[str, Any]:
    """Periodic cron job: GDrive KB sync + Hot-Data link sync (max 10) + expired KV cleanup."""
    summary: dict[str, Any] = {
        "gdrive": "skipped",
        "hotData": None,
        "kvCleaned": 0,
    }

    if rt.config.gdrive_folder_id:
        try:
            res = await sync_google_drive_kb(
                rt.db,
                rt.kv,
                rt.vector_store,
                rt.get_embeddings(),
                folder_id=rt.config.gdrive_folder_id,
                service_account_email=rt.config.gdrive_service_account_email,
                private_key_pem=rt.config.gdrive_private_key_pem,
                api_key=rt.config.gdrive_api_key,
                force=False,
                http_client=rt.http_client,
                now=rt.now,
            )
            summary["gdrive"] = {
                "kbVersion": res.kb_version,
                "versionChanged": res.version_changed,
                "chunksUpserted": res.chunks_upserted,
            }
        except Exception as exc:  # noqa: BLE001
            logger.warning("cron: GDrive sync failed: %s", exc)
            summary["gdrive"] = {"error": str(exc)}

    try:
        summary["hotData"] = await sync_due_hot_data_sources(
            db=rt.db,
            kv=rt.kv,
            force_all=False,
            service_account_email=rt.config.gdrive_service_account_email,
            private_key_pem=rt.config.gdrive_private_key_pem,
            api_key=rt.config.gdrive_api_key,
            timeout_ms=rt.config.hot_data_fetch_timeout_ms,
            http_client=rt.http_client,
            now=rt.now_dt(),
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("cron: Hot-Data sync failed: %s", exc)
        summary["hotData"] = {"error": str(exc)}

    try:
        summary["kvCleaned"] = await rt.kv.cleanup_expired()
    except Exception as exc:  # noqa: BLE001
        logger.warning("cron: KV cleanup failed: %s", exc)

    return summary


async def run_scheduled_proactive_sweep(
    rt: AppRuntime,
    worker: ChannelWorker,
) -> dict[str, Any]:
    """Periodic 5-minute cron job: channel-agnostic proactive follow-up sweep."""
    try:
        return await run_channel_proactive_sweep(rt, worker=worker, now=rt.now_dt())
    except Exception as exc:  # noqa: BLE001
        logger.warning("Proactive channel sweep failed: %s", exc)
        return {"scanned": 0, "sent": 0, "skipped": 0, "errors": 1, "error": str(exc)}


def create_app(
    *,
    config: AppConfig | None = None,
    db: Database | None = None,
    kv: KVStore | None = None,
    vector_store: VectorStore | None = None,
    embeddings: EmbeddingAdapter | None = None,
    http_client: httpx.AsyncClient | None = None,
    agent_deps_factory: AgentDepsFactory | None = None,
    now: Callable[[], datetime] | None = None,
    enable_scheduler: bool = True,
    static_dir: Path | None = None,
    channel_registry: ChannelRegistry | None = None,
) -> FastAPI:
    cfg = config or load_config()
    owns_db = db is None
    owns_kv = kv is None
    database = db or Database(cfg.database_path)
    if kv is not None:
        kv_store: KVStore = kv
    elif cfg.kv_backend == "redis" and cfg.redis_url:
        kv_store = RedisKVStore(cfg.redis_url)
    else:
        kv_store = SQLiteKVStore(database)
    vec_store = vector_store or SQLiteNumpyVectorStore(database)

    runtime = AppRuntime(
        config=cfg,
        db=database,
        kv=kv_store,
        vector_store=vec_store,
        embeddings=embeddings,
        http_client=http_client,
        agent_deps_factory=agent_deps_factory,
        now=now,
        static_dir=static_dir or (Path(__file__).resolve().parents[1] / "static"),
    )

    channel_worker = ChannelWorker(runtime, channel_registry or discover_adapters())

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if owns_db:
            await database.connect()
            await database.migrate()

        scheduler: AsyncIOScheduler | None = None
        if enable_scheduler:
            scheduler = AsyncIOScheduler()
            if cfg.cron_interval_minutes > 0:
                scheduler.add_job(
                    run_scheduled_sync,
                    "interval",
                    minutes=cfg.cron_interval_minutes,
                    args=[runtime],
                    id="periodic_sync",
                    replace_existing=True,
                    max_instances=1,
                )
            scheduler.add_job(
                check_and_run_daily_learning,
                "interval",
                hours=1,
                args=[runtime],
                id="active_learning_daily",
                replace_existing=True,
                max_instances=1,
            )
            scheduler.add_job(
                run_scheduled_proactive_sweep,
                "interval",
                minutes=5,
                args=[runtime, channel_worker],
                id="proactive_channel_sweep",
                replace_existing=True,
                max_instances=1,
            )
            scheduler.start()
            logger.info(
                "APScheduler started: periodic_sync=%dm, active_learning_daily=1h, proactive_sweep=5m.",
                cfg.cron_interval_minutes,
            )

        try:
            yield
        finally:
            if scheduler is not None:
                scheduler.shutdown(wait=False)
            if owns_kv:
                await kv_store.close()
            if owns_db:
                await database.close()

    app = FastAPI(
        title="Local MCP Support Agent",
        version="1.0.0",
        lifespan=lifespan,
    )
    app.state.runtime = runtime
    app.state.channel_worker = channel_worker

    app.add_middleware(AdminAuditMiddleware)
    app.add_middleware(StrictCORSMiddleware, allowed_origins=cfg.allowed_origins)

    app.include_router(public_router)
    app.include_router(admin_access_router)
    app.include_router(admin_core_router)
    app.include_router(admin_codex_router)
    app.include_router(admin_kb_router)
    app.include_router(admin_conversations_router)
    app.include_router(admin_sales_router)
    app.include_router(hot_data_router)
    app.include_router(admin_bots_router)
    app.include_router(admin_roles_router)
    app.include_router(admin_learning_router)
    app.include_router(channels_router)

    return app


app = create_app()
