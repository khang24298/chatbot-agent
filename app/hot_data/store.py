"""SQLite hot_data_sources CRUD, hot_version cache invalidation, and sync runners."""

from __future__ import annotations

import json
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Literal

import httpx

from app.cache.exact_cache import EXACT_CACHE_KV_NAMESPACE
from app.hot_data.parsers import ParseOptions, assert_safe_hot_data_url, truncate_hot_content
from app.hot_data.reader import read_hot_data_from_bytes, read_hot_data_from_url
from app.hot_data.types import (
    DEFAULT_HOT_DATA_VERSION,
    KV_HOT_VERSION_KEY,
    MAX_CRON_HOT_DATA_SYNCS_PER_RUN,
    HotDataSource,
    HotDataSourceConfig,
    HotDataSyncResult,
    UpsertHotDataSourceInput,
)
from app.hot_data.webhook_adapters import (
    normalize_webhook_to_hot_data,
    resolve_webhook_adapter,
)
from app.rag.chunker import sha256_hex
from app.storage.db import Database
from app.storage.kv_store import KVStore

_ISOLATE_CACHE_TTL_MS = 30_000
_isolate_sources_cache: tuple[int, int, list[HotDataSource]] | None = None


def clear_hot_data_isolate_cache() -> None:
    global _isolate_sources_cache
    _isolate_sources_cache = None


def _iso_utc(dt: datetime | None = None) -> str:
    current = dt.astimezone(UTC) if dt is not None else datetime.now(UTC)
    return current.isoformat().replace("+00:00", "Z")


def _safe_parse_str_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [x for x in parsed if isinstance(x, str)]
    except Exception:  # noqa: BLE001
        pass
    return []


def _safe_parse_config(raw: str | None) -> HotDataSourceConfig:
    if not raw:
        return HotDataSourceConfig()
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return HotDataSourceConfig.model_validate(parsed)
    except Exception:  # noqa: BLE001
        pass
    return HotDataSourceConfig()


def _row_to_source(row: dict[str, Any]) -> HotDataSource:
    return HotDataSource(
        id=str(row["id"]),
        name=str(row["name"]),
        input_mode=row.get("input_mode") or "url",
        detected_format=row.get("detected_format") or "text",
        tags=_safe_parse_str_list(row.get("tags_json")),
        lang=row.get("lang") or "bilingual",
        inject_mode=row.get("inject_mode") or "always",
        trigger_keywords=_safe_parse_str_list(row.get("trigger_keywords_json")),
        cache_policy=row.get("cache_policy") or "versioned",
        source_config=_safe_parse_config(row.get("source_config_json")),
        priority=int(row.get("priority", 100)),
        max_chars=int(row.get("max_chars", 4000)),
        refresh_interval_minutes=int(row.get("refresh_interval_minutes", 15)),
        enabled=bool(row.get("enabled", 1)),
        cached_content=str(row.get("cached_content") or ""),
        content_hash=str(row.get("content_hash") or ""),
        row_count=int(row.get("row_count") or 0),
        last_checked_at=row.get("last_checked_at"),
        last_synced_at=row.get("last_synced_at"),
        last_sync_origin=row.get("last_sync_origin"),
        last_error=row.get("last_error"),
        last_error_at=row.get("last_error_at"),
        created_at=str(row.get("created_at") or ""),
        updated_at=str(row.get("updated_at") or ""),
        policy_id=str(row.get("policy_id") or "public"),
    )


def to_hot_data_summary(source: HotDataSource) -> dict[str, Any]:
    return source.to_summary_dict()


async def list_hot_data_sources(
    db: Database,
    *,
    enabled_only: bool = False,
    use_cache: bool = False,
    now_ms: int | None = None,
) -> list[HotDataSource]:
    global _isolate_sources_cache
    current_ms = int(time.time() * 1000) if now_ms is None else now_ms
    db_id = id(db)

    if (
        use_cache
        and _isolate_sources_cache is not None
        and _isolate_sources_cache[0] == db_id
        and current_ms - _isolate_sources_cache[1] < _ISOLATE_CACHE_TTL_MS
    ):
        cached = _isolate_sources_cache[2]
        return [s for s in cached if s.enabled] if enabled_only else list(cached)

    try:
        rows = await db.fetchall("SELECT * FROM hot_data_sources ORDER BY priority ASC, id ASC")
    except Exception as exc:  # noqa: BLE001
        if "no such table" in str(exc).lower():
            return []
        raise

    sources = [_row_to_source(r) for r in rows]
    if use_cache:
        _isolate_sources_cache = (db_id, current_ms, sources)
    return [s for s in sources if s.enabled] if enabled_only else sources


async def get_hot_data_source(db: Database, source_id: str) -> HotDataSource | None:
    row = await db.fetchone("SELECT * FROM hot_data_sources WHERE id = ?", (source_id,))
    return _row_to_source(row) if row is not None else None


async def get_active_hot_version(
    kv: KVStore,
    db: Database,
    fallback: str = DEFAULT_HOT_DATA_VERSION,
) -> str:
    try:
        from_kv = await kv.get(EXACT_CACHE_KV_NAMESPACE, KV_HOT_VERSION_KEY)
        if from_kv and from_kv.strip():
            return from_kv.strip()
    except Exception:  # noqa: BLE001
        pass

    try:
        row = await db.fetchone("SELECT value FROM kb_meta WHERE key = ?", ("hot_version",))
        if row and row.get("value") and str(row["value"]).strip():
            return str(row["value"]).strip()
    except Exception:  # noqa: BLE001
        pass

    return fallback


def compose_cache_version(kb_version: str, hot_version: str) -> str:
    if not hot_version or hot_version == DEFAULT_HOT_DATA_VERSION:
        return kb_version
    return f"{kb_version}:{hot_version}"


async def _store_hot_version(db: Database, now: datetime | None = None) -> tuple[str, bool]:
    """Recompute hot_version into kb_meta. Must run inside the caller's transaction."""
    rows = await db.fetchall(
        """SELECT id, content_hash, tags_json, inject_mode, policy_id
           FROM hot_data_sources
           WHERE enabled = 1 AND content_hash != ''
           ORDER BY id ASC"""
    )

    next_version = DEFAULT_HOT_DATA_VERSION
    if rows:
        seed = "\n".join(
            f"{r['id']}:{r['content_hash']}:{r['inject_mode']}:{r['tags_json']}:{r['policy_id']}"
            for r in rows
        )
        next_version = f"h{sha256_hex(seed)[:11]}"

    prev_row = await db.fetchone("SELECT value FROM kb_meta WHERE key = 'hot_version'")
    prev_version = (
        str(prev_row["value"]).strip()
        if prev_row and prev_row.get("value")
        else DEFAULT_HOT_DATA_VERSION
    )

    if prev_version == next_version:
        return next_version, False

    iso = _iso_utc(now)
    await db.execute(
        """INSERT INTO kb_meta (key, value, updated_at)
           VALUES ('hot_version', ?, ?)
           ON CONFLICT(key) DO UPDATE SET
             value = excluded.value,
             updated_at = excluded.updated_at""",
        (next_version, iso),
    )
    return next_version, True


async def _publish_hot_version(kv: KVStore, version: str, changed: bool) -> None:
    clear_hot_data_isolate_cache()
    if changed:
        await kv.put(EXACT_CACHE_KV_NAMESPACE, KV_HOT_VERSION_KEY, version)


async def recompute_and_bump_hot_version(
    db: Database,
    kv: KVStore,
    now: datetime | None = None,
) -> tuple[str, bool]:
    async with db.transaction():
        version, changed = await _store_hot_version(db, now)
    await _publish_hot_version(kv, version, changed)
    return version, changed


async def _write_and_bump_version(
    db: Database,
    kv: KVStore,
    sql: str,
    params: Sequence[Any],
    now: datetime | None,
) -> str:
    """Change hot data and its version together, so new data never keeps an old cache version."""
    async with db.transaction():
        await db.execute(sql, params)
        version, changed = await _store_hot_version(db, now)
    # Outside the transaction: the KV store may be Redis.
    await _publish_hot_version(kv, version, changed)
    return version


async def upsert_hot_data_source(
    *,
    db: Database,
    kv: KVStore,
    source_id: str,
    data: UpsertHotDataSourceInput,
    now: datetime | None = None,
) -> tuple[HotDataSource, str]:
    iso = _iso_utc(now)

    policy_id = data.policy_id.strip()
    if not policy_id:
        raise ValueError("policyId must not be empty")
    kb_row = await db.fetchone("SELECT 1 FROM knowledge_bases WHERE id = ?", (policy_id,))
    if kb_row is None:
        raise ValueError(f"Unknown policyId: {policy_id}")

    if data.input_mode == "url":
        url = (data.source_config.url or "").strip()
        if not url:
            raise ValueError("sourceConfig.url is required when inputMode is 'url'")
        assert_safe_hot_data_url(url)

    existing = await get_hot_data_source(db, source_id)
    unique_tags = list(dict.fromkeys(t.lower() for t in data.tags))
    unique_keywords = list(dict.fromkeys(k.strip() for k in data.trigger_keywords if k.strip()))

    cached_content = existing.cached_content if existing else ""
    content_hash = existing.content_hash if existing else ""
    detected_format = existing.detected_format if existing else "text"
    row_count = existing.row_count if existing else 0
    last_synced_at = existing.last_synced_at if existing else None
    last_sync_origin = existing.last_sync_origin if existing else None

    if data.inline_content is not None:
        content, _ = truncate_hot_content(data.inline_content, data.max_chars)
        cached_content = content
        content_hash = sha256_hex(content) if content else ""
        detected_format = "markdown"
        row_count = len(content.split("\n")) if content else 0
        last_synced_at = iso
        last_sync_origin = "inline"

    cfg_dict = data.source_config.to_api_dict()
    if data.input_mode == "webhook":
        cfg_dict["webhookEnabled"] = True

    hot_version = await _write_and_bump_version(
        db,
        kv,
        """INSERT INTO hot_data_sources (
             id, name, input_mode, detected_format, tags_json, lang,
             inject_mode, trigger_keywords_json, cache_policy, source_config_json,
             priority, max_chars, refresh_interval_minutes, enabled,
             cached_content, content_hash, row_count,
             last_checked_at, last_synced_at, last_sync_origin,
             last_error, last_error_at, created_at, updated_at, policy_id
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(id) DO UPDATE SET
             name = excluded.name,
             input_mode = excluded.input_mode,
             detected_format = excluded.detected_format,
             tags_json = excluded.tags_json,
             lang = excluded.lang,
             inject_mode = excluded.inject_mode,
             trigger_keywords_json = excluded.trigger_keywords_json,
             cache_policy = excluded.cache_policy,
             source_config_json = excluded.source_config_json,
             priority = excluded.priority,
             max_chars = excluded.max_chars,
             refresh_interval_minutes = excluded.refresh_interval_minutes,
             enabled = excluded.enabled,
             cached_content = excluded.cached_content,
             content_hash = excluded.content_hash,
             row_count = excluded.row_count,
             last_synced_at = excluded.last_synced_at,
             last_sync_origin = excluded.last_sync_origin,
             updated_at = excluded.updated_at,
             policy_id = excluded.policy_id""",
        (
            source_id,
            data.name,
            data.input_mode,
            detected_format,
            json.dumps(unique_tags, ensure_ascii=False),
            data.lang,
            data.inject_mode,
            json.dumps(unique_keywords, ensure_ascii=False),
            data.cache_policy,
            json.dumps(cfg_dict, ensure_ascii=False),
            data.priority,
            data.max_chars,
            data.refresh_interval_minutes,
            1 if data.enabled else 0,
            cached_content,
            content_hash,
            row_count,
            existing.last_checked_at if existing else None,
            last_synced_at,
            last_sync_origin,
            existing.last_error if existing else None,
            existing.last_error_at if existing else None,
            existing.created_at if existing else iso,
            iso,
            policy_id,
        ),
        now,
    )
    updated = await get_hot_data_source(db, source_id)
    assert updated is not None
    return updated, hot_version


async def delete_hot_data_source(
    db: Database,
    kv: KVStore,
    source_id: str,
    now: datetime | None = None,
) -> tuple[bool, str]:
    existing = await get_hot_data_source(db, source_id)
    if existing is None:
        hot_version = await get_active_hot_version(kv, db)
        return False, hot_version

    hot_version = await _write_and_bump_version(
        db, kv, "DELETE FROM hot_data_sources WHERE id = ?", (source_id,), now
    )
    return True, hot_version


async def sync_hot_data_source_from_url(
    *,
    db: Database,
    kv: KVStore,
    source: HotDataSource,
    origin: Literal["cron", "manual"],
    service_account_email: str | None = None,
    private_key_pem: str | None = None,
    api_key: str | None = None,
    timeout_ms: int = 5000,
    http_client: httpx.AsyncClient | None = None,
    now: datetime | None = None,
) -> HotDataSyncResult:
    iso = _iso_utc(now)
    url = (source.source_config.url or "").strip()
    if not url:
        hot_version = await get_active_hot_version(kv, db)
        return HotDataSyncResult(
            id=source.id,
            ok=False,
            changed=False,
            hot_version=hot_version,
            error="Source has no URL configured",
        )

    try:
        parsed = await read_hot_data_from_url(
            url,
            use_service_account=bool(source.source_config.use_service_account),
            service_account_email=service_account_email,
            private_key_pem=private_key_pem,
            api_key=api_key,
            timeout_ms=timeout_ms,
            http_client=http_client,
            parse_options=ParseOptions(
                max_rows=source.source_config.max_rows,
                max_chars=source.max_chars,
                sheet_name=source.source_config.sheet_name,
                json_path=source.source_config.json_path,
            ),
        )

        new_hash = sha256_hex(parsed.content) if parsed.content else ""
        changed = new_hash != source.content_hash

        if not changed:
            await db.execute(
                """UPDATE hot_data_sources
                   SET last_checked_at = ?, last_error = NULL, last_error_at = NULL
                   WHERE id = ?""",
                (iso, source.id),
                commit=True,
            )
            hot_version = await get_active_hot_version(kv, db)
            return HotDataSyncResult(
                id=source.id,
                ok=True,
                changed=False,
                detected_format=parsed.detected_format,
                chars=len(parsed.content),
                row_count=parsed.row_count,
                hot_version=hot_version,
            )

        hot_version = await _write_and_bump_version(
            db,
            kv,
            """UPDATE hot_data_sources
               SET detected_format = ?,
                   cached_content = ?,
                   content_hash = ?,
                   row_count = ?,
                   last_checked_at = ?,
                   last_synced_at = ?,
                   last_sync_origin = ?,
                   last_error = NULL,
                   last_error_at = NULL,
                   updated_at = ?
               WHERE id = ?""",
            (
                parsed.detected_format,
                parsed.content,
                new_hash,
                parsed.row_count,
                iso,
                iso,
                origin,
                iso,
                source.id,
            ),
            now,
        )
        return HotDataSyncResult(
            id=source.id,
            ok=True,
            changed=True,
            detected_format=parsed.detected_format,
            chars=len(parsed.content),
            row_count=parsed.row_count,
            hot_version=hot_version,
        )
    except Exception as exc:  # noqa: BLE001
        msg = str(exc)[:500]
        await db.execute(
            """UPDATE hot_data_sources
               SET last_checked_at = ?, last_error = ?, last_error_at = ?
               WHERE id = ?""",
            (iso, msg, iso, source.id),
            commit=True,
        )
        clear_hot_data_isolate_cache()
        hot_version = await get_active_hot_version(kv, db)
        return HotDataSyncResult(
            id=source.id,
            ok=False,
            changed=False,
            hot_version=hot_version,
            error=msg,
        )


async def apply_uploaded_hot_data(
    *,
    db: Database,
    kv: KVStore,
    source: HotDataSource,
    data: bytes,
    file_name: str | None = None,
    content_type: str | None = None,
    now: datetime | None = None,
) -> HotDataSyncResult:
    iso = _iso_utc(now)
    parsed = read_hot_data_from_bytes(
        data,
        file_name=file_name or source.source_config.file_name,
        content_type=content_type,
        parse_options=ParseOptions(
            max_rows=source.source_config.max_rows,
            max_chars=source.max_chars,
            sheet_name=source.source_config.sheet_name,
            json_path=source.source_config.json_path,
        ),
    )

    new_hash = sha256_hex(parsed.content) if parsed.content else ""
    changed = new_hash != source.content_hash
    cfg_dict = source.source_config.to_api_dict()
    if file_name:
        cfg_dict["fileName"] = file_name

    hot_version = await _write_and_bump_version(
        db,
        kv,
        """UPDATE hot_data_sources
           SET detected_format = ?,
               source_config_json = ?,
               cached_content = ?,
               content_hash = ?,
               row_count = ?,
               last_checked_at = ?,
               last_synced_at = ?,
               last_sync_origin = 'upload',
               last_error = NULL,
               last_error_at = NULL,
               updated_at = ?
           WHERE id = ?""",
        (
            parsed.detected_format,
            json.dumps(cfg_dict, ensure_ascii=False),
            parsed.content,
            new_hash,
            parsed.row_count,
            iso,
            iso,
            iso,
            source.id,
        ),
        now,
    )
    return HotDataSyncResult(
        id=source.id,
        ok=True,
        changed=changed,
        detected_format=parsed.detected_format,
        chars=len(parsed.content),
        row_count=parsed.row_count,
        hot_version=hot_version,
    )


async def apply_webhook_hot_data(
    *,
    db: Database,
    kv: KVStore,
    source: HotDataSource,
    headers: Mapping[str, str],
    raw_body: str,
    parsed_body: Any,
    now: datetime | None = None,
) -> HotDataSyncResult:
    iso = _iso_utc(now)
    adapter = resolve_webhook_adapter(
        source.source_config.webhook_adapter,
        headers,
        parsed_body,
    )
    parsed, update_mode, tags = normalize_webhook_to_hot_data(
        adapter=adapter,
        headers=headers,
        raw_body=raw_body,
        parsed_body=parsed_body,
        parse_options=ParseOptions(
            max_rows=source.source_config.max_rows,
            max_chars=source.max_chars,
            json_path=source.source_config.json_path,
        ),
    )

    effective_mode = update_mode or source.source_config.update_mode or "replace"
    final_content = parsed.content
    if effective_mode == "prepend" and source.cached_content.strip():
        combined = f"{parsed.content}\n\n{source.cached_content}"
        final_content, _ = truncate_hot_content(combined, source.max_chars)

    new_hash = sha256_hex(final_content) if final_content else ""
    next_tags = (
        list(dict.fromkeys(t.strip().lower() for t in tags if t.strip()))
        if tags
        else list(source.tags)
    )
    tags_changed = next_tags != source.tags

    if new_hash == source.content_hash and not tags_changed:
        hot_version = await get_active_hot_version(kv, db)
        return HotDataSyncResult(
            id=source.id,
            ok=True,
            changed=False,
            adapter=adapter.id,
            detected_format=parsed.detected_format,
            chars=len(final_content),
            row_count=parsed.row_count,
            hot_version=hot_version,
        )

    hot_version = await _write_and_bump_version(
        db,
        kv,
        """UPDATE hot_data_sources
           SET detected_format = ?,
               tags_json = ?,
               cached_content = ?,
               content_hash = ?,
               row_count = ?,
               last_checked_at = ?,
               last_synced_at = ?,
               last_sync_origin = ?,
               last_error = NULL,
               last_error_at = NULL,
               updated_at = ?
           WHERE id = ?""",
        (
            parsed.detected_format,
            json.dumps(next_tags, ensure_ascii=False),
            final_content,
            new_hash,
            parsed.row_count,
            iso,
            iso,
            f"webhook:{adapter.id}",
            iso,
            source.id,
        ),
        now,
    )
    return HotDataSyncResult(
        id=source.id,
        ok=True,
        changed=True,
        adapter=adapter.id,
        detected_format=parsed.detected_format,
        chars=len(final_content),
        row_count=parsed.row_count,
        hot_version=hot_version,
    )


async def sync_due_hot_data_sources(
    *,
    db: Database,
    kv: KVStore,
    force_all: bool = False,
    service_account_email: str | None = None,
    private_key_pem: str | None = None,
    api_key: str | None = None,
    timeout_ms: int = 5000,
    http_client: httpx.AsyncClient | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    current = now.astimezone(UTC) if now is not None else datetime.now(UTC)
    now_ms = int(current.timestamp() * 1000)
    all_sources = await list_hot_data_sources(db, enabled_only=True)

    due: list[HotDataSource] = []
    for s in all_sources:
        if s.input_mode != "url" or not s.source_config.url:
            continue
        if force_all:
            due.append(s)
            continue
        if s.refresh_interval_minutes <= 0:
            continue
        if not s.last_checked_at:
            due.append(s)
            continue
        try:
            last_dt = datetime.fromisoformat(s.last_checked_at.replace("Z", "+00:00"))
            last_ms = int(last_dt.timestamp() * 1000)
        except ValueError:
            due.append(s)
            continue
        if now_ms - last_ms >= s.refresh_interval_minutes * 60_000:
            due.append(s)

    due = due[:MAX_CRON_HOT_DATA_SYNCS_PER_RUN]
    results: list[HotDataSyncResult] = []
    for source in due:
        res = await sync_hot_data_source_from_url(
            db=db,
            kv=kv,
            source=source,
            origin="manual" if force_all else "cron",
            service_account_email=service_account_email,
            private_key_pem=private_key_pem,
            api_key=api_key,
            timeout_ms=timeout_ms,
            http_client=http_client,
            now=current,
        )
        results.append(res)

    hot_version = await get_active_hot_version(kv, db)
    return {
        "checked": len(results),
        "updated": sum(1 for r in results if r.ok and r.changed),
        "failed": sum(1 for r in results if not r.ok),
        "hotVersion": hot_version,
        "results": [r.to_api_dict() for r in results],
    }
