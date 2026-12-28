"""Agent tool: get_hot_data (on-demand live hot-data fetch directly from SQLite)."""

from __future__ import annotations

import unicodedata
from typing import Any

from pydantic import BaseModel, Field, field_validator

from app.hot_data.store import list_hot_data_sources
from app.identity.principal import Principal
from app.storage.db import Database


class GetHotDataArgs(BaseModel):
    tag: str | None = Field(default=None, min_length=1, max_length=64)
    id: str | None = Field(default=None, min_length=1, max_length=64)
    query: str | None = Field(default=None, min_length=1, max_length=200)

    @field_validator("tag", "id", "query", mode="before")
    @classmethod
    def _strip_optional(cls, v: Any) -> Any:
        if isinstance(v, str):
            trimmed = v.strip()
            return trimmed if trimmed else None
        return v


def _filter_lines_by_query(content: str, query: str) -> str:
    q = unicodedata.normalize("NFC", query).lower().strip()
    if not q:
        return content
    lines = content.split("\n")
    if len(lines) <= 6:
        return content

    is_table = lines[0].startswith("|") and len(lines) > 1 and lines[1].startswith("| ---")
    matched = [
        line
        for idx, line in enumerate(lines)
        if (is_table and idx < 2) or q in unicodedata.normalize("NFC", line).lower()
    ]
    if is_table and len(matched) <= 2:
        return content
    if not is_table and not matched:
        return content
    return "\n".join(matched)


async def execute_get_hot_data(
    db: Database,
    args: GetHotDataArgs,
    *,
    principal: Principal | None = None,
) -> dict[str, Any]:
    if principal is not None and not principal.policy_ids:
        sources = []
    else:
        sources = await list_hot_data_sources(db, enabled_only=True, use_cache=True)
        if principal is not None:
            sources = [s for s in sources if s.policy_id in principal.policy_ids]
    available_tags = sorted({tag for s in sources for tag in s.tags})

    tag_filter = args.tag.lower() if args.tag else None
    id_filter = args.id.lower() if args.id else None
    query_filter = unicodedata.normalize("NFC", args.query).lower() if args.query else None

    matched = [s for s in sources if s.cached_content.strip()]

    if id_filter:
        matched = [s for s in matched if s.id.lower() == id_filter]
    elif tag_filter:
        matched = [
            s
            for s in matched
            if any(t.lower() == tag_filter for t in s.tags) or s.id.lower() == tag_filter
        ]
    elif query_filter:
        matched = [
            s
            for s in matched
            if query_filter in unicodedata.normalize("NFC", s.name).lower()
            or any(query_filter in t.lower() for t in s.tags)
            or query_filter in unicodedata.normalize("NFC", s.cached_content).lower()
        ]

    if not matched:
        return {
            "items": [],
            "availableTags": available_tags,
            "note": "No matching live hot-data sources found.",
        }

    return {
        "items": [
            {
                "id": s.id,
                "name": s.name,
                "tags": list(s.tags),
                "updatedAt": s.last_synced_at or s.updated_at,
                "content": (
                    _filter_lines_by_query(s.cached_content, args.query)
                    if args.query
                    else s.cached_content
                ),
            }
            for s in matched[:5]
        ],
        "availableTags": available_tags,
    }
