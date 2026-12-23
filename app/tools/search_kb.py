"""Agent tool: search_kb (parity with src/tools/search-kb.ts)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.identity import Principal
from app.llm.types import EmbeddingAdapter
from app.rag.retriever import hybrid_search
from app.storage.db import Database
from app.storage.vector_store import VectorStore

SearchKbCategory = Literal[
    "pricing",
    "install",
    "troubleshooting",
    "security",
    "benchmark",
    "faq",
    "general",
]
SearchKbLang = Literal["vi", "en", "bilingual"]


class SearchKbArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(..., min_length=1, max_length=500)
    category: SearchKbCategory | None = None
    lang: SearchKbLang | None = None

    @field_validator("query", mode="before")
    @classmethod
    def _strip_query(cls, v: Any) -> Any:
        return v.strip() if isinstance(v, str) else v


async def execute_search_kb(
    args: SearchKbArgs,
    *,
    db: Database,
    vector_store: VectorStore,
    embeddings: EmbeddingAdapter,
    principal: Principal,
) -> dict[str, Any]:
    result = await hybrid_search(
        db=db,
        vector_store=vector_store,
        embeddings=embeddings,
        principal=principal,
        query=args.query,
        category=args.category,
        lang=args.lang,
    )
    return {
        "count": len(result.chunks),
        "totalTokens": result.total_tokens,
        "ftsCount": result.fts_count,
        "vecCount": result.vec_count,
        "results": [
            {
                "id": ch.id,
                "title": ch.title,
                "category": ch.category,
                "lang": ch.lang,
                "score": ch.score,
                "content": ch.content,
            }
            for ch in result.chunks
        ],
    }
