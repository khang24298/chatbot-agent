"""Hot-data per-turn resolver (always / keyword / {{hot:tag}} / on-demand catalog)."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence

from app.hot_data.store import list_hot_data_sources
from app.hot_data.types import (
    DEFAULT_HOT_DATA_MAX_TOTAL_CHARS,
    HotDataCatalogEntry,
    HotDataSource,
    ResolvedHotDataContext,
    ResolvedHotDataItem,
)
from app.identity.principal import Principal
from app.llm.types import RetrievedChunk, SupportLang
from app.storage.db import Database

_HOT_MARKER_RE = re.compile(r"\{\{\s*hot:([a-z0-9][a-z0-9:._-]{0,63})\s*\}\}", re.IGNORECASE)


def extract_hot_markers_from_chunks(chunks: Sequence[RetrievedChunk]) -> set[str]:
    """Extract `{{hot:<tag-or-id>}}` references embedded in retrieved RAG chunks."""
    refs: set[str] = set()
    for chunk in chunks:
        for match in _HOT_MARKER_RE.finditer(chunk.content):
            refs.add(match.group(1).lower())
    return refs


def _lang_matches(source_lang: str, turn_lang: SupportLang) -> bool:
    return source_lang == "bilingual" or source_lang == turn_lang


def _query_matches_keywords(normalized_query: str, keywords: Sequence[str]) -> bool:
    if not normalized_query or not keywords:
        return False
    for kw in keywords:
        clean = unicodedata.normalize("NFC", kw).lower().strip()
        if clean and clean in normalized_query:
            return True
    return False


async def get_bypass_hot_data_keywords(
    db: Database,
    lang: SupportLang | None = None,
    principal: Principal | None = None,
) -> list[str]:
    """Return trigger keywords for enabled hot-data sources with cachePolicy='bypass'."""
    if principal is not None and not principal.policy_ids:
        return []
    sources = await list_hot_data_sources(db, enabled_only=True, use_cache=True)
    if principal is not None:
        sources = [s for s in sources if s.policy_id in principal.policy_ids]
    keywords: list[str] = []
    for s in sources:
        if s.cache_policy != "bypass":
            continue
        if lang is not None and not _lang_matches(s.lang, lang):
            continue
        for kw in s.trigger_keywords:
            if kw.strip():
                keywords.append(kw.strip())
    return keywords


async def resolve_hot_data_for_turn(
    *,
    db: Database,
    query: str,
    lang: SupportLang,
    rag_chunks: Sequence[RetrievedChunk] = (),
    max_total_chars: int = DEFAULT_HOT_DATA_MAX_TOTAL_CHARS,
    principal: Principal | None = None,
) -> ResolvedHotDataContext:
    """Resolve hot-data items to inject into `<hot_data_context>` plus `<hot_data_catalog>`."""
    if principal is not None and not principal.policy_ids:
        return ResolvedHotDataContext()
    sources = await list_hot_data_sources(db, enabled_only=True, use_cache=True)
    if principal is not None:
        sources = [s for s in sources if s.policy_id in principal.policy_ids]
    if not sources:
        return ResolvedHotDataContext()

    normalized_query = unicodedata.normalize("NFC", query).lower()
    kb_refs = extract_hot_markers_from_chunks(rag_chunks)

    candidates: list[tuple[int, int, str, HotDataSource, str]] = []
    catalog_candidates: list[HotDataSource] = []

    for source in sources:
        if not _lang_matches(source.lang, lang):
            continue
        if not source.cached_content.strip():
            continue

        matches_kb_ref = source.id.lower() in kb_refs or any(
            t.lower() in kb_refs for t in source.tags
        )

        if source.inject_mode == "always":
            candidates.append((0, source.priority, source.id, source, "always"))
        elif matches_kb_ref:
            candidates.append((1, source.priority, source.id, source, "kb_ref"))
        elif source.inject_mode == "keyword" and _query_matches_keywords(
            normalized_query, source.trigger_keywords
        ):
            candidates.append((2, source.priority, source.id, source, "keyword"))
        else:
            catalog_candidates.append(source)

    candidates.sort(key=lambda item: (item[0], item[1], item[2]))

    items: list[ResolvedHotDataItem] = []
    catalog: list[HotDataCatalogEntry] = []
    total_chars = 0

    for _, _, _, source, reason in candidates:
        content = source.cached_content.strip()
        if total_chars + len(content) <= max_total_chars:
            items.append(
                ResolvedHotDataItem(
                    id=source.id,
                    name=source.name,
                    tags=list(source.tags),
                    updated_at=source.last_synced_at or source.updated_at,
                    content=content,
                    reason=reason,  # type: ignore[arg-type]
                )
            )
            total_chars += len(content)
        else:
            catalog.append(
                HotDataCatalogEntry(
                    id=source.id,
                    name=source.name,
                    tags=list(source.tags),
                )
            )

    for source in catalog_candidates:
        catalog.append(
            HotDataCatalogEntry(
                id=source.id,
                name=source.name,
                tags=list(source.tags),
            )
        )

    return ResolvedHotDataContext(items=items, catalog=catalog, total_chars=total_chars)
