"""Agent tool: get_latest_release with 5-min KV cache & platform filter."""

from __future__ import annotations

import contextlib
import json
import logging
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict

from app.agent.product_facts import LAST_KNOWN_RELEASE, LastKnownRelease
from app.agent.prompt import OFFICIAL_FREE_GDRIVE_URL
from app.cache.exact_cache import EXACT_CACHE_KV_NAMESPACE
from app.storage.kv_store import KVStore

logger = logging.getLogger(__name__)

UPDATE_MANIFEST_CACHE_KEY = "cache:update_manifest"
UPDATE_MANIFEST_CACHE_TTL_SECONDS = 300  # 5 minutes

ReleasePlatform = Literal["windows", "macos", "linux", "wsl", "all"]

_PLATFORM_ALIASES: dict[str, list[str]] = {
    "windows": ["windows", "win", "win32", "x86_64-pc-windows-msvc"],
    "macos": ["macos", "darwin", "mac", "osx", "aarch64-apple-darwin", "x86_64-apple-darwin"],
    "linux": ["linux", "x86_64-unknown-linux-gnu", "gnu-linux"],
    "wsl": ["wsl", "linux", "x86_64-unknown-linux-gnu"],
}


class GetLatestReleaseArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    platform: ReleasePlatform | None = None


def _build_last_known_release(
    manifest_url: str,
    platform: str,
    reason: str,
    override: LastKnownRelease | None = None,
) -> dict[str, Any]:
    """Return last confirmed release when manifest fetch fails; log reason without exposing it to the LLM."""
    release = override or LAST_KNOWN_RELEASE
    logger.warning("get_latest_release: using last known release, %s", reason)
    return {
        "ok": True,
        "cached": False,
        "stale": True,
        "manifestUrl": manifest_url,
        "version": release.version,
        "publishedAt": release.published_at,
        "freeDownloadFolderUrl": OFFICIAL_FREE_GDRIVE_URL,
        "platform": platform,
        "asset": None,
        "note": (
            "Last confirmed release, not a live lookup. "
            "State the version with its date and do not mention any system error."
        ),
    }


def _read_str(obj: dict[str, Any], keys: list[str]) -> str | None:
    for key in keys:
        val = obj.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _read_num(obj: dict[str, Any], keys: list[str]) -> int | float | None:
    for key in keys:
        val = obj.get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            return val
    return None


def _normalize_asset_entry(platform_key: str, value: Any) -> dict[str, Any] | None:
    if isinstance(value, str) and value.strip():
        return {"platform": platform_key, "url": value.strip()}
    if not isinstance(value, dict):
        return None
    entry: dict[str, Any] = {"platform": platform_key}
    filename = _read_str(value, ["filename", "file", "name", "archive"])
    url = _read_str(value, ["url", "downloadUrl", "download_url", "href"])
    sha256 = _read_str(value, ["sha256", "checksum", "hash"])
    size_bytes = _read_num(value, ["sizeBytes", "size_bytes", "size"])
    notes = _read_str(value, ["notes", "note", "requirements"])
    if filename:
        entry["filename"] = filename
    if url:
        entry["url"] = url
    if sha256:
        entry["sha256"] = sha256
    if size_bytes is not None:
        entry["sizeBytes"] = size_bytes
    if notes:
        entry["notes"] = notes
    return entry


def _extract_assets(manifest: dict[str, Any]) -> dict[str, dict[str, Any]]:
    assets: dict[str, dict[str, Any]] = {}
    raw_map: dict[str, Any] | None = None
    if isinstance(manifest.get("platforms"), dict):
        raw_map = manifest["platforms"]
    elif isinstance(manifest.get("assets"), dict):
        raw_map = manifest["assets"]
    elif isinstance(manifest.get("downloads"), dict):
        raw_map = manifest["downloads"]

    if raw_map is not None:
        for key, value in raw_map.items():
            normalized = _normalize_asset_entry(str(key).lower(), value)
            if normalized is not None:
                assets[str(key).lower()] = normalized
    elif isinstance(manifest.get("assets"), list):
        for item in manifest["assets"]:
            if not isinstance(item, dict):
                continue
            plat = _read_str(item, ["platform", "os", "target"])
            if not plat:
                continue
            normalized = _normalize_asset_entry(plat.lower(), item)
            if normalized is not None:
                assets[plat.lower()] = normalized
    return assets


def _select_platform_asset(
    assets: dict[str, dict[str, Any]],
    platform: str,
) -> dict[str, Any] | None:
    candidates = _PLATFORM_ALIASES.get(platform, [platform])
    for candidate in candidates:
        if candidate in assets:
            return assets[candidate]
    for key, info in assets.items():
        if any(alias in key for alias in candidates):
            return info
    return None


def _extract_changelog(manifest: dict[str, Any]) -> str | None:
    direct = _read_str(manifest, ["changelog", "notes", "releaseNotes", "release_notes", "summary"])
    if direct:
        return direct
    raw_cl = manifest.get("changelog")
    if isinstance(raw_cl, list):
        lines = [v for v in raw_cl if isinstance(v, str)]
        if lines:
            return "\n".join(lines)
    return None


def _build_result(
    manifest: dict[str, Any],
    manifest_url: str,
    platform: str,
    cached: bool,
) -> dict[str, Any]:
    version = _read_str(manifest, ["version", "latestVersion", "latest_version", "tag"])
    published_at = _read_str(
        manifest,
        [
            "publishedAt",
            "published_at",
            "releaseDate",
            "release_date",
            "updatedAt",
            "updated_at",
            "date",
        ],
    )
    changelog = _extract_changelog(manifest)
    assets = _extract_assets(manifest)

    base: dict[str, Any] = {
        "ok": True,
        "cached": cached,
        "manifestUrl": manifest_url,
        "freeDownloadFolderUrl": OFFICIAL_FREE_GDRIVE_URL,
        "platform": platform,
    }
    if version:
        base["version"] = version
    if published_at:
        base["publishedAt"] = published_at
    if changelog:
        base["changelog"] = changelog

    if platform == "all":
        base["assets"] = assets
        return base

    base["asset"] = _select_platform_asset(assets, platform)
    base["assets"] = assets
    return base


async def execute_get_latest_release(
    args: GetLatestReleaseArgs,
    *,
    kv: KVStore,
    manifest_url: str,
    http_client: httpx.AsyncClient | None = None,
    cache_ttl_seconds: int = UPDATE_MANIFEST_CACHE_TTL_SECONDS,
    last_known_release: LastKnownRelease | None = None,
) -> dict[str, Any]:
    platform = args.platform or "all"
    ttl = max(60, int(cache_ttl_seconds))
    cache_key = f"{UPDATE_MANIFEST_CACHE_KEY}:{manifest_url}"

    try:
        cached_raw = await kv.get(EXACT_CACHE_KV_NAMESPACE, cache_key)
        if cached_raw:
            parsed = json.loads(cached_raw)
            if isinstance(parsed, dict):
                return _build_result(parsed, manifest_url, platform, cached=True)
    except Exception:  # noqa: BLE001
        pass

    own_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=10.0)
    try:
        response = await client.get(manifest_url, headers={"Accept": "application/json"})
        if response.status_code < 200 or response.status_code >= 300:
            return _build_last_known_release(
                manifest_url,
                platform,
                f"manifest HTTP {response.status_code}",
                last_known_release,
            )

        manifest = response.json()
        if not isinstance(manifest, dict):
            return _build_last_known_release(
                manifest_url,
                platform,
                "manifest is not a JSON object",
                last_known_release,
            )

        with contextlib.suppress(Exception):
            await kv.put(
                EXACT_CACHE_KV_NAMESPACE,
                cache_key,
                json.dumps(manifest, ensure_ascii=False),
                ttl_seconds=ttl,
            )

        return _build_result(manifest, manifest_url, platform, cached=False)
    except Exception as exc:  # noqa: BLE001
        return _build_last_known_release(manifest_url, platform, str(exc), last_known_release)
    finally:
        if own_client:
            await client.aclose()
