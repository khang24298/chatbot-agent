"""Push local `kb-hot/*.md` live hot-data files to SQLite (`--local`) or Admin API (`--url`).

Zero-vector updates: writes directly to `hot_data_sources`, bumps `hot_version`, and invalidates
exact/semantic response caches without re-embedding static KB files.

Usage:
    uv run python scripts/push_hot_data.py --dry-run
    uv run python scripts/push_hot_data.py --local [--file changelog.md] [--db PATH]
    uv run python scripts/push_hot_data.py --url http://127.0.0.1:8000 [--token TOKEN]
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import load_config  # noqa: E402
from app.hot_data.store import upsert_hot_data_source  # noqa: E402
from app.hot_data.types import (  # noqa: E402
    DEFAULT_HOT_DATA_MAX_CHARS,
    DEFAULT_HOT_DATA_MAX_TOTAL_CHARS,
    UpsertHotDataSourceInput,
    validate_hot_data_id,
)
from app.storage.db import Database  # noqa: E402
from app.storage.kv_store import KVStore, RedisKVStore, SQLiteKVStore  # noqa: E402

_FRONTMATTER_RE = re.compile(r"\A---\s*\r?\n(.*?)\r?\n---\s*(?:\r?\n|\Z)", re.DOTALL)


@dataclass(frozen=True, slots=True)
class ParsedHotDoc:
    path: Path
    source_id: str
    payload: UpsertHotDataSourceInput
    body: str


def _parse_scalar(raw: str) -> Any:
    val = raw.strip()
    if not val:
        return ""
    if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
        return val[1:-1]
    lower = val.lower()
    if lower == "true":
        return True
    if lower == "false":
        return False
    if re.fullmatch(r"-?\d+", val):
        return int(val)
    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        if not inner:
            return []
        items: list[str] = []
        for part in inner.split(","):
            cleaned = part.strip()
            if (cleaned.startswith('"') and cleaned.endswith('"')) or (
                cleaned.startswith("'") and cleaned.endswith("'")
            ):
                cleaned = cleaned[1:-1]
            if cleaned:
                items.append(cleaned)
        return items
    return val


def parse_frontmatter(raw_text: str) -> tuple[dict[str, Any], str]:
    match = _FRONTMATTER_RE.match(raw_text)
    if not match:
        return {}, raw_text.strip()

    meta: dict[str, Any] = {}
    current_list_key: str | None = None
    for line in match.group(1).splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- ") and current_list_key is not None:
            existing = meta.setdefault(current_list_key, [])
            if isinstance(existing, list):
                existing.append(str(_parse_scalar(stripped[2:])))
            continue
        if ":" not in stripped:
            continue
        key, _, rest = stripped.partition(":")
        key = key.strip()
        rest = rest.strip()
        if rest == "":
            meta[key] = []
            current_list_key = key
        else:
            meta[key] = _parse_scalar(rest)
            current_list_key = None

    body = raw_text[match.end() :].strip()
    return meta, body


def parse_hot_file(path: Path) -> ParsedHotDoc:
    raw = path.read_text(encoding="utf-8")
    meta, body = parse_frontmatter(raw)
    if not body:
        raise ValueError(f"{path.name}: empty hot-data body")

    source_id = validate_hot_data_id(str(meta.get("id") or f"local-mcp-{path.stem}"))
    name = str(meta.get("name") or path.stem).strip()
    tags = meta.get("tags") if isinstance(meta.get("tags"), list) else []
    trigger_keywords = (
        meta.get("triggerKeywords") if isinstance(meta.get("triggerKeywords"), list) else []
    )
    max_chars = int(meta.get("maxChars") or DEFAULT_HOT_DATA_MAX_CHARS)
    hard_limit = min(max_chars, DEFAULT_HOT_DATA_MAX_CHARS)
    if len(body) > hard_limit:
        raise ValueError(
            f"{path.name} ({source_id}): body length {len(body)} exceeds budget {hard_limit} chars"
        )

    payload = UpsertHotDataSourceInput.model_validate(
        {
            "name": name,
            "inputMode": "file",
            "tags": [str(t) for t in tags],
            "lang": str(meta.get("lang") or "bilingual"),
            "injectMode": str(meta.get("injectMode") or "keyword"),
            "triggerKeywords": [str(k) for k in trigger_keywords],
            "cachePolicy": str(meta.get("cachePolicy") or "versioned"),
            "sourceConfig": {"fileName": path.name},
            "priority": int(meta.get("priority") or 50),
            "maxChars": max_chars,
            "refreshIntervalMinutes": 0,
            "enabled": bool(meta.get("enabled", True)),
            "inlineContent": body,
        }
    )
    return ParsedHotDoc(path=path, source_id=source_id, payload=payload, body=body)


def load_hot_docs(
    hot_dir: Path,
    *,
    files: Sequence[str] | None = None,
    max_total_chars: int = DEFAULT_HOT_DATA_MAX_TOTAL_CHARS,
) -> list[ParsedHotDoc]:
    if not hot_dir.is_dir():
        raise FileNotFoundError(f"Hot-data directory not found: {hot_dir}")

    all_files = sorted(
        p
        for p in hot_dir.iterdir()
        if p.is_file() and p.suffix.lower() in (".md", ".markdown", ".txt")
    )
    all_docs = [parse_hot_file(p) for p in all_files]

    active_total = sum(len(doc.body) for doc in all_docs if doc.payload.enabled)
    if active_total > max_total_chars:
        raise ValueError(
            f"Total active kb-hot chars ({active_total}) exceeds budget ({max_total_chars})"
        )

    if not files:
        return all_docs

    wanted: set[str] = set()
    for item in files:
        for part in item.split(","):
            cleaned = part.strip().replace("\\", "/").lstrip("./")
            if cleaned.startswith("kb-hot/"):
                cleaned = cleaned[7:]
            if cleaned:
                wanted.add(cleaned.lower())

    selected: list[ParsedHotDoc] = []
    matched: set[str] = set()
    for doc in all_docs:
        tokens = {doc.path.name.lower(), doc.path.stem.lower(), doc.source_id.lower()}
        hit = wanted & tokens
        if hit:
            selected.append(doc)
            matched.update(hit)

    missing = sorted(wanted - matched)
    if missing:
        raise ValueError(f"Requested --file not found in {hot_dir}: {', '.join(missing)}")
    return selected


async def push_hot_data_local(
    docs: Sequence[ParsedHotDoc],
    *,
    db_path: Path | None = None,
) -> tuple[int, str]:
    config = load_config()
    target_db = str(db_path) if db_path is not None else config.database_path
    db = Database(target_db)
    await db.connect()
    await db.migrate()
    kv: KVStore = (
        RedisKVStore(config.redis_url)
        if (config.kv_backend == "redis" and config.redis_url and db_path is None)
        else SQLiteKVStore(db)
    )
    hot_version = "h0"
    try:
        for doc in docs:
            _, hot_version = await upsert_hot_data_source(
                db=db,
                kv=kv,
                source_id=doc.source_id,
                data=doc.payload,
            )
            print(
                f"[Local SQLite] {doc.source_id} ({doc.path.name}, {len(doc.body)} chars) "
                f"-> hotVersion={hot_version}"
            )
        return len(docs), hot_version
    finally:
        await kv.close()
        await db.close()


async def push_hot_data_remote(
    docs: Sequence[ParsedHotDoc],
    *,
    base_url: str,
    token: str,
    http_client: httpx.AsyncClient | None = None,
) -> tuple[int, str]:
    clean_url = base_url.rstrip("/")
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    hot_version = "h0"

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=30.0)
    try:
        for doc in docs:
            body_json = doc.payload.model_dump(by_alias=True, exclude_none=True)
            resp = await client.put(
                f"{clean_url}/api/admin/hot-data/{doc.source_id}",
                headers=headers,
                json=body_json,
            )
            if resp.status_code >= 400:
                raise RuntimeError(
                    f"PUT /api/admin/hot-data/{doc.source_id} failed ({resp.status_code}): {resp.text[:300]}"
                )
            data = resp.json()
            hot_version = str(data.get("hotVersion") or hot_version)
            print(
                f"[Admin API] {doc.source_id} ({doc.path.name}, {len(doc.body)} chars) "
                f"-> hotVersion={hot_version}"
            )
        return len(docs), hot_version
    finally:
        if owns_client:
            await client.aclose()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Push kb-hot/*.md live hot-data files to SQLite or Admin API."
    )
    parser.add_argument(
        "--hot-dir", type=Path, default=ROOT / "kb-hot", help="Directory containing kb-hot/*.md"
    )
    parser.add_argument(
        "--file",
        dest="files",
        action="append",
        help="Push only specific file(s) (repeatable or comma-separated, e.g. changelog.md)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate frontmatter and character budgets without pushing",
    )
    parser.add_argument(
        "--local",
        action="store_true",
        help="Upsert directly into local SQLite database",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        help="Optional SQLite DB path override for --local",
    )
    parser.add_argument(
        "--url",
        type=str,
        default="",
        help="Base URL of running support-agent-docker server (e.g. http://127.0.0.1:8000)",
    )
    parser.add_argument(
        "--token",
        type=str,
        default="",
        help="Admin API bearer token (defaults to ADMIN_API_TOKEN env var)",
    )
    args = parser.parse_args()

    docs = load_hot_docs(args.hot_dir, files=args.files)
    total_chars = sum(len(d.body) for d in docs)

    if args.dry_run or (not args.local and not args.url):
        for doc in docs:
            print(
                f"[DRY-RUN] {doc.source_id} ({doc.path.name}) | mode={doc.payload.inject_mode} | "
                f"tags={','.join(doc.payload.tags)} | chars={len(doc.body)}/{doc.payload.max_chars}"
            )
        print(
            f"Validated {len(docs)} hot-data doc(s), total={total_chars}/{DEFAULT_HOT_DATA_MAX_TOTAL_CHARS} chars."
        )
        return

    if args.local:
        count, hot_version = asyncio.run(push_hot_data_local(docs, db_path=args.db))
        print(f"Done (--local). Pushed {count} source(s), hotVersion={hot_version}")
        return

    token = (args.token or os.environ.get("ADMIN_API_TOKEN") or "").strip()
    if not token:
        raise SystemExit("ADMIN_API_TOKEN env var or --token is required when using --url")
    count, hot_version = asyncio.run(push_hot_data_remote(docs, base_url=args.url, token=token))
    print(f"Done (--url). Pushed {count} source(s), hotVersion={hot_version}")


if __name__ == "__main__":
    main()
