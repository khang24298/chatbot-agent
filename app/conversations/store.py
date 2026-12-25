"""Conversations & feedback store (parity with src/conversations/store.ts)."""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.cache.answer_version import resolve_answer_cache_version
from app.cache.exact_cache import delete_exact_cache
from app.cache.semantic_cache import purge_semantic_cache_by_query
from app.llm.types import SupportLang
from app.storage.db import Database
from app.storage.kv_store import KVStore
from app.storage.vector_store import VectorStore

logger = logging.getLogger(__name__)

ConversationStatus = Literal["open", "flagged", "resolved"]
MessageRating = Literal["up", "down"]


def _iso_utc(dt: datetime) -> str:
    # Fixed width: without it "00Z" sorts after "00.001000Z" and text ordering breaks.
    return dt.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


class ChatFeedbackRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    message_id: str = Field(..., alias="messageId", min_length=1, max_length=128)
    rating: MessageRating
    note: str | None = Field(default=None, max_length=600)

    @field_validator("message_id", mode="before")
    @classmethod
    def _strip_msg_id(cls, v: Any) -> Any:
        return v.strip() if isinstance(v, str) else v

    @field_validator("note", mode="before")
    @classmethod
    def _clean_note(cls, v: Any) -> Any:
        if isinstance(v, str):
            trimmed = v.strip()
            return trimmed if trimmed else None
        return v


class AdminPatchConversationRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    status: ConversationStatus | None = None
    flagged: bool | None = None
    admin_notes: str | None = Field(default=None, alias="adminNotes", max_length=2000)

    @field_validator("admin_notes", mode="before")
    @classmethod
    def _strip_notes(cls, v: Any) -> Any:
        return v.strip() if isinstance(v, str) else v

    @model_validator(mode="after")
    def _require_any_field(self) -> AdminPatchConversationRequest:
        if self.status is None and self.flagged is None and self.admin_notes is None:
            raise ValueError("At least one field (status, flagged, adminNotes) must be provided.")
        return self


@dataclass(slots=True)
class FeedbackOutcome:
    ok: bool
    flagged: bool = False
    should_notify: bool = False
    already_notified: bool = False
    not_found: bool = False
    forbidden: bool = False
    session_id: str | None = None
    lang: str | None = None
    user_question: str | None = None
    assistant_answer: str | None = None
    model: str | None = None
    provider: str | None = None


@dataclass(slots=True)
class CachePurgeResult:
    exact_key: str
    semantic_deleted_ids: list[str]


@dataclass(slots=True)
class StoredMessage:
    role: Literal["user", "assistant"]
    content: str


async def get_recent_history(
    db: Database,
    session_id: str,
    limit: int,
) -> list[StoredMessage]:
    """Last `limit` non-empty messages of a session, oldest first; empty if the DB fails."""
    if not session_id or limit <= 0:
        return []
    try:
        # rowid is insertion order: unlike created_at it never ties and keeps each turn together.
        rows = await db.fetchall(
            """SELECT role, content, image_count
               FROM conversation_messages
               WHERE session_id = ?
                 AND role IN ('user', 'assistant')
                 AND (TRIM(content, ' ' || char(9, 10, 13)) != ''
                      OR (role = 'user' AND image_count > 0))
               ORDER BY rowid DESC
               LIMIT ?""",
            (session_id, limit),
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("conversations: failed to load history: %s", exc)
        return []
    return [
        StoredMessage(
            role=row["role"],
            content=str(row["content"]).strip() or _image_placeholder(int(row["image_count"])),
        )
        for row in reversed(rows)
    ]


def _image_placeholder(image_count: int) -> str:
    return f"[{image_count} image(s)]"


async def record_conversation_turn(
    db: Database,
    *,
    session_id: str,
    lang: SupportLang,
    user_message_id: str,
    assistant_message_id: str,
    user_content: str,
    image_count: int,
    assistant_content: str,
    layer: str,
    provider: str | None = None,
    model: str | None = None,
    fallback_used: bool = False,
    sources: list[str] | None = None,
    tools_used: list[str] | None = None,
    decision_json: str | None = None,
    tier_used: str | None = None,
    est_cost_usd: float | None = None,
    sales_stage: str | None = None,
    lead_state_json: str | None = None,
    now: datetime | None = None,
) -> None:
    current = now if now is not None else datetime.now(UTC)
    user_iso = _iso_utc(current)
    assistant_iso = _iso_utc(current + timedelta(milliseconds=1))
    preview = user_content.strip()[:300] or (
        _image_placeholder(image_count) if image_count > 0 else ""
    )

    try:
        async with db.transaction():
            await db.execute(
                """INSERT INTO conversations
                     (session_id, lang, status, flagged, message_count, last_user_message,
                      last_model, last_provider, created_at, updated_at, sales_stage, lead_state_json)
                   VALUES (?, ?, 'open', 0, 2, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(session_id) DO UPDATE SET
                     lang = excluded.lang,
                     message_count = message_count + 2,
                     last_user_message = excluded.last_user_message,
                     last_model = COALESCE(excluded.last_model, conversations.last_model),
                     last_provider = COALESCE(excluded.last_provider, conversations.last_provider),
                     sales_stage = COALESCE(excluded.sales_stage, conversations.sales_stage),
                     lead_state_json = COALESCE(excluded.lead_state_json, conversations.lead_state_json),
                     updated_at = excluded.updated_at""",
                (
                    session_id,
                    lang,
                    preview,
                    model,
                    provider,
                    user_iso,
                    assistant_iso,
                    sales_stage,
                    lead_state_json,
                ),
            )

            await db.execute(
                """INSERT OR IGNORE INTO conversation_messages
                     (id, session_id, role, content, has_images, image_count, created_at)
                   VALUES (?, ?, 'user', ?, ?, ?, ?)""",
                (
                    user_message_id,
                    session_id,
                    user_content[:4000],
                    1 if image_count > 0 else 0,
                    image_count,
                    user_iso,
                ),
            )

            await db.execute(
                """INSERT OR IGNORE INTO conversation_messages
                     (id, session_id, role, content, has_images, image_count, layer, provider, model,
                      fallback_used, sources_json, tools_used_json, created_at,
                      decision_json, tier_used, est_cost_usd)
                   VALUES (?, ?, 'assistant', ?, 0, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    assistant_message_id,
                    session_id,
                    assistant_content[:8000],
                    layer,
                    provider,
                    model,
                    1 if fallback_used else 0,
                    json.dumps(sources or [], ensure_ascii=False),
                    json.dumps(tools_used or [], ensure_ascii=False),
                    assistant_iso,
                    decision_json,
                    tier_used,
                    est_cost_usd,
                ),
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("conversations: failed to record turn: %s", exc)


async def record_message_feedback(
    db: Database,
    *,
    session_id: str,
    message_id: str,
    rating: MessageRating,
    note: str | None = None,
    notify_on_rating: Literal["down", "all"] = "down",
    now: datetime | None = None,
) -> FeedbackOutcome:
    async with db.transaction():
        msg = await db.fetchone(
            """SELECT id, session_id, role, content, provider, model, rating, rated_at, created_at
               FROM conversation_messages
               WHERE id = ?""",
            (message_id,),
        )
        if msg is None:
            return FeedbackOutcome(ok=False, not_found=True)
        if msg["session_id"] != session_id:
            return FeedbackOutcome(ok=False, forbidden=True)

        iso = _iso_utc(now if now is not None else datetime.now(UTC))
        was_already_down = msg.get("rating") == "down"

        await db.execute(
            """UPDATE conversation_messages
               SET rating = ?, feedback_note = COALESCE(?, feedback_note), rated_at = ?
               WHERE id = ?""",
            (rating, note, iso, message_id),
        )

        should_flag = rating == "down" or notify_on_rating == "all"
        conv = await db.fetchone(
            """SELECT session_id, lang, last_user_message, notified_at
               FROM conversations
               WHERE session_id = ?""",
            (session_id,),
        )

        if should_flag:
            reason = (
                note.strip()
                if note and note.strip()
                else (
                    "User rated response negatively (thumbs down)"
                    if rating == "down"
                    else "User rated response"
                )
            )
            await db.execute(
                """UPDATE conversations
                   SET flagged = 1,
                       status = 'flagged',
                       flag_reason = ?,
                       last_rating = ?,
                       updated_at = ?
                   WHERE session_id = ?""",
                (reason, rating, iso, session_id),
            )
        else:
            await db.execute(
                """UPDATE conversations
                   SET last_rating = ?, updated_at = ?
                   WHERE session_id = ?""",
                (rating, iso, session_id),
            )

        prev_user_msg = await db.fetchone(
            """SELECT content FROM conversation_messages
               WHERE session_id = ? AND role = 'user' AND created_at <= ?
               ORDER BY created_at DESC
               LIMIT 1""",
            (session_id, msg["created_at"]),
        )

    already_notified = was_already_down and not note
    return FeedbackOutcome(
        ok=True,
        flagged=should_flag,
        should_notify=should_flag and not already_notified,
        already_notified=already_notified,
        session_id=session_id,
        lang=str(conv["lang"]) if conv and conv.get("lang") else "vi",
        user_question=str(
            (prev_user_msg or {}).get("content") or (conv or {}).get("last_user_message") or ""
        ),
        assistant_answer=str(msg.get("content") or ""),
        model=msg.get("model"),
        provider=msg.get("provider"),
    )


async def mark_conversation_notified(
    db: Database,
    session_id: str,
    now: datetime | None = None,
) -> None:
    try:
        iso = _iso_utc(now if now is not None else datetime.now(UTC))
        await db.execute(
            "UPDATE conversations SET notified_at = ? WHERE session_id = ?",
            (iso, session_id),
            commit=True,
        )
    except Exception:  # noqa: BLE001
        pass


async def purge_caches_on_negative_feedback(
    db: Database,
    kv: KVStore,
    vector_store: VectorStore,
    *,
    lang: SupportLang,
    user_question: str,
    web_search: bool = False,
) -> CachePurgeResult:
    """Auto-purge L0 Exact Cache (KV) and L1 Semantic Cache (SQLite + VectorStore) on thumbs-down.

    `web_search` must be what the chat path used (see `resolve_web_search_key`).
    """
    question = user_question.strip()
    if not question:
        return CachePurgeResult(exact_key="", semantic_deleted_ids=[])

    cache_version = await resolve_answer_cache_version(kv, db, web_search=web_search)

    async def _purge_exact() -> str:
        try:
            res = await delete_exact_cache(
                kv,
                kb_version=cache_version,
                lang=lang,
                query=question,
            )
            return res.key
        except Exception:  # noqa: BLE001
            return ""

    async def _purge_semantic() -> list[str]:
        try:
            return await purge_semantic_cache_by_query(
                db,
                vector_store,
                kb_version=cache_version,
                lang=lang,
                query=question,
            )
        except Exception:  # noqa: BLE001
            return []

    exact_key, sem_ids = await asyncio.gather(_purge_exact(), _purge_semantic())
    return CachePurgeResult(exact_key=exact_key, semantic_deleted_ids=sem_ids)


def _map_conversation_row(row: dict[str, Any]) -> dict[str, Any]:
    raw_status = row.get("status")
    status = raw_status if raw_status in ("flagged", "resolved") else "open"
    raw_rating = row.get("last_rating")
    last_rating = raw_rating if raw_rating in ("up", "down") else None
    lead_state: dict[str, Any] | None = None
    raw_lead = row.get("lead_state_json")
    if isinstance(raw_lead, str) and raw_lead.strip():
        try:
            parsed_lead = json.loads(raw_lead)
            if isinstance(parsed_lead, dict):
                lead_state = parsed_lead
        except Exception:  # noqa: BLE001
            lead_state = None
    return {
        "sessionId": row["session_id"],
        "lang": row["lang"],
        "status": status,
        "flagged": bool(row.get("flagged")),
        "flagReason": row.get("flag_reason"),
        "lastRating": last_rating,
        "messageCount": int(row.get("message_count") or 0),
        "lastUserMessage": row.get("last_user_message"),
        "lastModel": row.get("last_model"),
        "lastProvider": row.get("last_provider"),
        "salesStage": row.get("sales_stage"),
        "leadState": lead_state,
        "adminNotes": row.get("admin_notes"),
        "notifiedAt": row.get("notified_at"),
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }


async def list_conversations_for_admin(
    db: Database,
    *,
    status: str = "all",
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    clamped_limit = min(100, max(1, limit))
    clamped_offset = max(0, offset)

    if status == "flagged":
        where = "WHERE flagged = 1 OR status = 'flagged'"
    elif status == "open":
        where = "WHERE status = 'open'"
    elif status == "resolved":
        where = "WHERE status = 'resolved'"
    else:
        where = ""

    count_row = await db.fetchone(f"SELECT COUNT(*) AS count FROM conversations {where}")
    flagged_row = await db.fetchone(
        "SELECT COUNT(*) AS count FROM conversations WHERE flagged = 1 OR status = 'flagged'"
    )
    rows = await db.fetchall(
        f"""SELECT session_id, lang, status, flagged, flag_reason, last_rating, message_count,
                   last_user_message, last_model, last_provider, sales_stage, lead_state_json,
                   admin_notes, notified_at, created_at, updated_at
            FROM conversations
            {where}
            ORDER BY flagged DESC, updated_at DESC
            LIMIT ? OFFSET ?""",
        (clamped_limit, clamped_offset),
    )

    return {
        "total": int((count_row or {}).get("count") or 0),
        "flaggedCount": int((flagged_row or {}).get("count") or 0),
        "conversations": [_map_conversation_row(r) for r in rows],
    }


async def get_conversation_detail_for_admin(
    db: Database,
    session_id: str,
) -> dict[str, Any] | None:
    conv_row = await db.fetchone(
        """SELECT session_id, lang, status, flagged, flag_reason, last_rating, message_count,
                  last_user_message, last_model, last_provider, sales_stage, lead_state_json,
                  admin_notes, notified_at, created_at, updated_at
           FROM conversations
           WHERE session_id = ?""",
        (session_id,),
    )
    if conv_row is None:
        return None

    msg_rows = await db.fetchall(
        """SELECT id, session_id, role, content, has_images, image_count, layer, provider, model,
                  fallback_used, sources_json, tools_used_json, decision_json, tier_used,
                  est_cost_usd, rating, feedback_note, rated_at, created_at
           FROM conversation_messages
           WHERE session_id = ?
           ORDER BY created_at ASC""",
        (session_id,),
    )

    messages: list[dict[str, Any]] = []
    for m in msg_rows:
        try:
            sources = json.loads(m["sources_json"]) if m.get("sources_json") else []
        except Exception:  # noqa: BLE001
            sources = []
        try:
            tools_used = json.loads(m["tools_used_json"]) if m.get("tools_used_json") else []
        except Exception:  # noqa: BLE001
            tools_used = []
        decision_obj: dict[str, Any] | None = None
        if m.get("decision_json"):
            try:
                parsed_dec = json.loads(m["decision_json"])
                if isinstance(parsed_dec, dict):
                    decision_obj = parsed_dec
            except Exception:  # noqa: BLE001
                decision_obj = None
        raw_rating = m.get("rating")
        est_cost = m.get("est_cost_usd")
        messages.append(
            {
                "id": m["id"],
                "sessionId": m["session_id"],
                "role": "assistant" if m.get("role") == "assistant" else "user",
                "content": m["content"],
                "hasImages": bool(m.get("has_images")),
                "imageCount": int(m.get("image_count") or 0),
                "layer": m.get("layer"),
                "provider": m.get("provider"),
                "model": m.get("model"),
                "fallbackUsed": bool(m.get("fallback_used")),
                "sources": sources if isinstance(sources, list) else [],
                "toolsUsed": tools_used if isinstance(tools_used, list) else [],
                "decision": decision_obj,
                "tierUsed": m.get("tier_used"),
                "estCostUsd": float(est_cost) if est_cost is not None else None,
                "rating": raw_rating if raw_rating in ("up", "down") else None,
                "feedbackNote": m.get("feedback_note"),
                "ratedAt": m.get("rated_at"),
                "createdAt": m["created_at"],
            }
        )

    return {
        "conversation": _map_conversation_row(conv_row),
        "messages": messages,
    }


async def patch_conversation_for_admin(
    db: Database,
    session_id: str,
    patch: AdminPatchConversationRequest,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    async with db.transaction():
        existing = await db.fetchone(
            "SELECT session_id, status, flagged, admin_notes FROM conversations WHERE session_id = ?",
            (session_id,),
        )
        if existing is None:
            return None

        next_status: str = patch.status or str(existing["status"])
        next_flagged: bool = (
            patch.flagged if patch.flagged is not None else bool(existing["flagged"])
        )

        if patch.status == "resolved":
            next_flagged = False
        elif patch.status == "flagged":
            next_flagged = True
        elif patch.flagged is False and next_status == "flagged":
            next_status = "open"
        elif patch.flagged is True and next_status == "open":
            next_status = "flagged"

        next_notes = (
            patch.admin_notes if patch.admin_notes is not None else existing.get("admin_notes")
        )
        iso = _iso_utc(now if now is not None else datetime.now(UTC))

        await db.execute(
            """UPDATE conversations
               SET status = ?, flagged = ?, admin_notes = ?, updated_at = ?
               WHERE session_id = ?""",
            (next_status, 1 if next_flagged else 0, next_notes, iso, session_id),
        )

    detail = await get_conversation_detail_for_admin(db, session_id)
    return detail["conversation"] if detail else None
