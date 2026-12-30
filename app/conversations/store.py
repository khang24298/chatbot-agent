"""Conversations & feedback store (parity with src/conversations/store.ts)."""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.cache.answer_version import resolve_answer_cache_version
from app.cache.exact_cache import delete_exact_cache
from app.cache.semantic_cache import purge_semantic_cache_by_query
from app.learning.signals import record_learning_signal
from app.llm.types import SupportLang
from app.persona.types import AgentPersonaConfig
from app.rag.vietnamese import fold_vietnamese
from app.storage.db import Database
from app.storage.kv_store import KVStore
from app.storage.vector_store import VectorStore

logger = logging.getLogger(__name__)

ConversationStatus = Literal["open", "flagged", "resolved"]
MessageRating = Literal["up", "down"]

MAX_CUSTOMER_NAME_CHARS = 100

# A chat outside the website keeps one row for good, so a new message reopens it.
_REOPENED_STATUS = (
    "CASE WHEN conversations.status = 'resolved' THEN 'open' ELSE conversations.status END"
)


def iso_utc(dt: datetime) -> str:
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


@dataclass(frozen=True, slots=True)
class ConversationOrigin:
    """Where a conversation takes place and who answers it. The default is the website widget."""

    # Adapter type, kept with the conversation after its connection is deleted.
    channel: str = "website"
    connection_id: str = "website"
    # As the channel reports it; the website knows no names.
    customer_name: str | None = None
    # None is the default bot.
    agent_id: str | None = None
    # External channel user ID (Zalo/Telegram/Messenger); None on anonymous website.
    external_user_id: str | None = None
    # Effective chat role ID for this turn.
    role_id: str | None = None

    def columns(
        self,
    ) -> tuple[str, str, str | None, str | None, str | None, str | None, str | None]:
        name = " ".join((self.customer_name or "").split())[:MAX_CUSTOMER_NAME_CHARS] or None
        folded = fold_vietnamese(name) if name else None
        ext_uid = (self.external_user_id or "").strip() or None
        return (
            self.channel,
            self.connection_id,
            name,
            folded,
            self.agent_id,
            ext_uid,
            self.role_id,
        )


WEBSITE_ORIGIN = ConversationOrigin()

_ORIGIN_COLUMNS = (
    "channel, connection_id, customer_name, customer_search, agent_id, "
    "external_user_id, last_role_id"
)
# A message without a name keeps the one we know.
_ORIGIN_UPDATE = """customer_name = COALESCE(excluded.customer_name, conversations.customer_name),
                     customer_search = COALESCE(excluded.customer_search, conversations.customer_search),
                     agent_id = excluded.agent_id,
                     external_user_id = COALESCE(excluded.external_user_id, conversations.external_user_id),
                     last_role_id = COALESCE(excluded.last_role_id, conversations.last_role_id)"""


@dataclass(slots=True)
class StoredMessage:
    role: Literal["user", "assistant"]
    content: str


async def get_recent_history(
    db: Database,
    session_id: str,
    limit: int,
    *,
    since: datetime | None = None,
    agent_id: str | None = None,
    policy_scope: str | None = None,
) -> list[StoredMessage]:
    """Last `limit` non-empty messages of a session, oldest first; empty if the DB fails.

    Only the messages of this agent's time (None: the default bot): after a switch, the new agent
    must not take over the voice and claims of the one before. When `policy_scope` is given,
    messages recorded under a different scope are excluded to prevent role-downgrade leaks, while
    legacy pre-0010 rows (NULL policy_scope) remain readable.
    """
    if not session_id or limit <= 0:
        return []
    scope_clause = ""
    params: list[Any] = [session_id, agent_id, iso_utc(since) if since else ""]
    if policy_scope is not None:
        scope_clause = "AND (policy_scope = ? OR policy_scope IS NULL)"
        params.append(policy_scope)
    params.append(limit)
    try:
        # rowid is insertion order: unlike created_at it never ties and keeps each turn together.
        rows = await db.fetchall(
            f"""SELECT role, content, image_count
                FROM conversation_messages
                WHERE session_id = ?
                  AND agent_id IS ?
                  AND created_at >= ?
                  {scope_clause}
                  AND role IN ('user', 'assistant')
                  AND (TRIM(content, ' ' || char(9, 10, 13)) != ''
                       OR (role = 'user' AND image_count > 0))
                ORDER BY rowid DESC
                LIMIT ?""",
            params,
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
    origin: ConversationOrigin = WEBSITE_ORIGIN,
    role_id: str | None = None,
    policy_scope: str | None = None,
    now: datetime | None = None,
) -> None:
    current = now if now is not None else datetime.now(UTC)
    user_iso = iso_utc(current)
    assistant_iso = iso_utc(current + timedelta(milliseconds=1))
    preview = user_content.strip()[:300] or (
        _image_placeholder(image_count) if image_count > 0 else ""
    )
    effective_role_id = role_id if role_id is not None else origin.role_id
    effective_origin = (
        origin
        if origin.role_id == effective_role_id
        else ConversationOrigin(
            channel=origin.channel,
            connection_id=origin.connection_id,
            customer_name=origin.customer_name,
            agent_id=origin.agent_id,
            external_user_id=origin.external_user_id,
            role_id=effective_role_id,
        )
    )

    try:
        async with db.transaction():
            await db.execute(
                f"""INSERT INTO conversations
                     (session_id, lang, status, flagged, message_count, last_user_message,
                      last_model, last_provider, created_at, updated_at, sales_stage, lead_state_json,
                      {_ORIGIN_COLUMNS})
                   VALUES (?, ?, 'open', 0, 2, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(session_id) DO UPDATE SET
                     lang = excluded.lang,
                     message_count = message_count + 2,
                     last_user_message = excluded.last_user_message,
                     last_model = COALESCE(excluded.last_model, conversations.last_model),
                     last_provider = COALESCE(excluded.last_provider, conversations.last_provider),
                     sales_stage = COALESCE(excluded.sales_stage, conversations.sales_stage),
                     lead_state_json = COALESCE(excluded.lead_state_json, conversations.lead_state_json),
                     updated_at = excluded.updated_at,
                     status = {_REOPENED_STATUS},
                     {_ORIGIN_UPDATE}""",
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
                    *effective_origin.columns(),
                ),
            )

            await db.execute(
                """INSERT OR IGNORE INTO conversation_messages
                     (id, session_id, role, content, has_images, image_count, created_at,
                      agent_id, role_id, policy_scope)
                   VALUES (?, ?, 'user', ?, ?, ?, ?, ?, ?, ?)""",
                (
                    user_message_id,
                    session_id,
                    user_content[:4000],
                    1 if image_count > 0 else 0,
                    image_count,
                    user_iso,
                    effective_origin.agent_id,
                    effective_role_id,
                    policy_scope,
                ),
            )

            await db.execute(
                """INSERT OR IGNORE INTO conversation_messages
                     (id, session_id, role, content, has_images, image_count, layer, provider, model,
                      fallback_used, sources_json, tools_used_json, created_at,
                      decision_json, tier_used, est_cost_usd, agent_id, role_id, policy_scope)
                   VALUES (?, ?, 'assistant', ?, 0, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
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
                    effective_origin.agent_id,
                    effective_role_id,
                    policy_scope,
                ),
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("conversations: failed to record turn: %s", exc)


async def record_unanswered_message(
    db: Database,
    *,
    session_id: str,
    message_id: str | None = None,
    lang: SupportLang,
    content: str,
    origin: ConversationOrigin = WEBSITE_ORIGIN,
    role_id: str | None = None,
    policy_scope: str | None = None,
    flag_reason: str | None = None,
    now: datetime,
) -> None:
    """Log a customer message that got no answer. Never raises."""
    iso = iso_utc(now)
    effective_role_id = role_id if role_id is not None else origin.role_id
    effective_origin = (
        origin
        if origin.role_id == effective_role_id
        else ConversationOrigin(
            channel=origin.channel,
            connection_id=origin.connection_id,
            customer_name=origin.customer_name,
            agent_id=origin.agent_id,
            external_user_id=origin.external_user_id,
            role_id=effective_role_id,
        )
    )
    try:
        async with db.transaction():
            await db.execute(
                f"""INSERT INTO conversations
                     (session_id, lang, status, flagged, message_count, last_user_message,
                      created_at, updated_at, {_ORIGIN_COLUMNS})
                   VALUES (?, ?, 'open', 0, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(session_id) DO UPDATE SET
                     message_count = message_count + 1,
                     last_user_message = excluded.last_user_message,
                     updated_at = excluded.updated_at,
                     status = {_REOPENED_STATUS},
                     {_ORIGIN_UPDATE}""",
                (session_id, lang, content.strip()[:300], iso, iso, *effective_origin.columns()),
            )
            await db.execute(
                """INSERT OR IGNORE INTO conversation_messages
                     (id, session_id, role, content, created_at, agent_id, role_id, policy_scope)
                   VALUES (?, ?, 'user', ?, ?, ?, ?, ?)""",
                (
                    message_id or str(uuid.uuid4()),
                    session_id,
                    content[:4000],
                    iso,
                    effective_origin.agent_id,
                    effective_role_id,
                    policy_scope,
                ),
            )
            if flag_reason:
                await flag_conversation(db, session_id=session_id, reason=flag_reason, now=now)
    except Exception as exc:  # noqa: BLE001
        logger.warning("conversations: failed to record unanswered message: %s", exc)


async def flag_conversation(db: Database, *, session_id: str, reason: str, now: datetime) -> None:
    """Put a conversation at the top of the admin list with a reason."""
    await db.execute(
        """UPDATE conversations
           SET flagged = 1, status = 'flagged', flag_reason = ?, updated_at = ?
           WHERE session_id = ?""",
        (reason, iso_utc(now), session_id),
        commit=True,
    )
    try:
        conv = await db.fetchone(
            "SELECT lang, channel, last_user_message FROM conversations WHERE session_id = ?",
            (session_id,),
        )
        last_assistant = await db.fetchone(
            """SELECT id, content, created_at
               FROM conversation_messages
               WHERE session_id = ? AND role = 'assistant'
               ORDER BY created_at DESC, rowid DESC
               LIMIT 1""",
            (session_id,),
        )
        last_user = None
        if last_assistant is not None:
            last_user = await db.fetchone(
                """SELECT content
                   FROM conversation_messages
                   WHERE session_id = ? AND role = 'user' AND created_at <= ?
                   ORDER BY created_at DESC, rowid DESC
                   LIMIT 1""",
                (session_id, last_assistant["created_at"]),
            )
        await record_learning_signal(
            db,
            session_id=session_id,
            signal_type="flagged",
            message_id=str(last_assistant["id"]) if last_assistant else None,
            lang=str(conv["lang"]) if conv and conv.get("lang") else "vi",
            channel=str(conv["channel"]) if conv and conv.get("channel") else "website",
            confidence=1.0,
            reason=reason,
            user_question=(
                str(last_user["content"])
                if last_user
                else (
                    str(conv["last_user_message"])
                    if conv and conv.get("last_user_message")
                    else None
                )
            ),
            assistant_answer=str(last_assistant["content"]) if last_assistant else None,
            now=now,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("conversations: failed to record flagged learning signal: %s", exc)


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
    """Only a bad rating flags the conversation; `notify_on_rating` "all" also reports good ones."""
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

        iso = iso_utc(now if now is not None else datetime.now(UTC))
        rated_the_same = msg.get("rating") == rating

        await db.execute(
            """UPDATE conversation_messages
               SET rating = ?, feedback_note = COALESCE(?, feedback_note), rated_at = ?
               WHERE id = ?""",
            (rating, note, iso, message_id),
        )

        should_flag = rating == "down"
        conv = await db.fetchone(
            """SELECT session_id, lang, channel, last_user_message, notified_at
               FROM conversations
               WHERE session_id = ?""",
            (session_id,),
        )

        if should_flag:
            reason = (note or "").strip() or "User rated response negatively (thumbs down)"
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

    user_question = str(
        (prev_user_msg or {}).get("content") or (conv or {}).get("last_user_message") or ""
    )
    assistant_answer = str(msg.get("content") or "")
    conv_lang = str(conv["lang"]) if conv and conv.get("lang") else "vi"
    conv_channel = str(conv["channel"]) if conv and conv.get("channel") else "website"

    try:
        await record_learning_signal(
            db,
            session_id=session_id,
            signal_type="rating_down" if rating == "down" else "rating_up",
            message_id=message_id,
            lang=conv_lang,
            channel=conv_channel,
            confidence=1.0,
            reason=(note or "").strip() or None,
            user_question=user_question or None,
            assistant_answer=assistant_answer or None,
            now=now,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("conversations: failed to record feedback learning signal: %s", exc)

    already_notified = rated_the_same and not note
    return FeedbackOutcome(
        ok=True,
        flagged=should_flag,
        should_notify=(should_flag or notify_on_rating == "all") and not already_notified,
        already_notified=already_notified,
        session_id=session_id,
        lang=conv_lang,
        user_question=user_question,
        assistant_answer=assistant_answer,
        model=msg.get("model"),
        provider=msg.get("provider"),
    )


async def mark_conversation_notified(
    db: Database,
    session_id: str,
    now: datetime | None = None,
) -> None:
    try:
        iso = iso_utc(now if now is not None else datetime.now(UTC))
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
    persona: AgentPersonaConfig | None = None,
    channel_notes: str = "",
) -> CachePurgeResult:
    """Auto-purge L0 Exact Cache (KV) and L1 Semantic Cache (SQLite + VectorStore) on thumbs-down.

    `web_search`, `persona` and `channel_notes` must be what the chat path used, or the saved
    answer is not found.
    """
    question = user_question.strip()
    if not question:
        return CachePurgeResult(exact_key="", semantic_deleted_ids=[])

    cache_version = await resolve_answer_cache_version(
        kv, db, web_search=web_search, persona=persona, channel_notes=channel_notes
    )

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
        "channel": row["channel"],
        "connectionId": row["connection_id"],
        "connectionName": row.get("connection_name"),
        "customerName": row["customer_name"],
        "externalUserId": row.get("external_user_id"),
        "lastRoleId": row.get("last_role_id"),
        "botPausedUntil": row.get("bot_paused_until"),
        "agentId": row["agent_id"],
        "agentName": row["agent_name"],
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


_CONVERSATION_SELECT = """
    SELECT c.session_id, c.channel, c.connection_id, cc.name AS connection_name, c.customer_name,
           c.external_user_id, c.last_role_id,
           c.agent_id, a.name AS agent_name, c.lang, c.status, c.flagged, c.flag_reason,
           c.last_rating, c.message_count, c.last_user_message, c.last_model, c.last_provider,
           c.sales_stage, c.lead_state_json, c.admin_notes, c.notified_at, c.created_at,
           c.updated_at
    FROM conversations c
    LEFT JOIN agents a ON a.id = c.agent_id
    LEFT JOIN channel_connections cc ON cc.id = c.connection_id
"""

_STATUS_CONDITIONS = {
    "flagged": "(c.flagged = 1 OR c.status = 'flagged')",
    "open": "c.status = 'open'",
    "resolved": "c.status = 'resolved'",
}


async def list_conversations_for_admin(
    db: Database,
    *,
    status: str = "all",
    connection_id: str | None = None,
    search: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    """`search` matches the customer's name without accents, or the start of the session ID."""
    clamped_limit = min(100, max(1, limit))
    clamped_offset = max(0, offset)

    conditions: list[str] = []
    params: list[Any] = []
    if status in _STATUS_CONDITIONS:
        conditions.append(_STATUS_CONDITIONS[status])
    if connection_id:
        conditions.append("c.connection_id = ?")
        params.append(connection_id)
    if search and search.strip():
        conditions.append("(instr(c.customer_search, ?) > 0 OR instr(c.session_id, ?) = 1)")
        params += [fold_vietnamese(search), search.strip()]
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    count_row = await db.fetchone(f"SELECT COUNT(*) AS count FROM conversations c {where}", params)
    flagged_row = await db.fetchone(
        f"SELECT COUNT(*) AS count FROM conversations c WHERE {_STATUS_CONDITIONS['flagged']}"
    )
    rows = await db.fetchall(
        f"""{_CONVERSATION_SELECT} {where}
            ORDER BY c.flagged DESC, c.updated_at DESC
            LIMIT ? OFFSET ?""",
        (*params, clamped_limit, clamped_offset),
    )

    conversations = [_map_conversation_row(r) for r in rows]
    await _attach_bot_pause_state(db, conversations)
    return {
        "total": int((count_row or {}).get("count") or 0),
        "flaggedCount": int((flagged_row or {}).get("count") or 0),
        "conversations": conversations,
    }


async def list_conversation_connections(db: Database) -> list[dict[str, Any]]:
    """Choices for the channel filter: every connection, also deleted ones that have chats."""
    rows = await db.fetchall(
        """SELECT ids.id, k.name, COALESCE(k.adapter, n.channel) AS channel,
                  COALESCE(n.total, 0) AS total
           FROM (SELECT id FROM channel_connections
                 UNION SELECT connection_id FROM conversations) ids
           LEFT JOIN channel_connections k ON k.id = ids.id
           LEFT JOIN (SELECT connection_id, MAX(channel) AS channel, COUNT(*) AS total
                      FROM conversations GROUP BY connection_id) n ON n.connection_id = ids.id
           ORDER BY ids.id = 'website' DESC, k.name IS NULL, k.name, ids.id"""
    )
    return [
        {
            "id": r["id"],
            "name": r["name"] or f"{r['id']} (đã xóa)",
            "channel": r["channel"],
            "total": r["total"],
        }
        for r in rows
    ]


async def get_conversation_detail_for_admin(
    db: Database,
    session_id: str,
) -> dict[str, Any] | None:
    conv_row = await db.fetchone(
        f"{_CONVERSATION_SELECT} WHERE c.session_id = ?",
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

    conversation = _map_conversation_row(conv_row)
    await _attach_bot_pause_state(db, [conversation])
    return {
        "conversation": conversation,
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
        iso = iso_utc(now if now is not None else datetime.now(UTC))

        await db.execute(
            """UPDATE conversations
               SET status = ?, flagged = ?, admin_notes = ?, updated_at = ?
               WHERE session_id = ?""",
            (next_status, 1 if next_flagged else 0, next_notes, iso, session_id),
        )

    detail = await get_conversation_detail_for_admin(db, session_id)
    return detail["conversation"] if detail else None


async def _attach_bot_pause_state(db: Database, conversations: list[dict[str, Any]]) -> None:
    """Populate `botPausedUntil` from `channel_contacts` for all non-website conversations."""
    from app.channels.store import chat_id_from_session_id

    pairs: list[tuple[str, str]] = []
    index: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for conv in conversations:
        conn_id = str(conv.get("connectionId") or "")
        chat_id = chat_id_from_session_id(conn_id, str(conv.get("sessionId") or ""))
        if chat_id is None:
            continue
        key = (conn_id, chat_id)
        if key not in index:
            pairs.append(key)
            index[key] = []
        index[key].append(conv)

    if not pairs:
        return

    clauses = " OR ".join("(connection_id = ? AND chat_id = ?)" for _ in pairs)
    params = [v for pair in pairs for v in pair]
    rows = await db.fetchall(
        f"SELECT connection_id, chat_id, bot_paused_until FROM channel_contacts WHERE {clauses}",
        params,
    )
    for row in rows:
        key = (str(row["connection_id"]), str(row["chat_id"]))
        for conv in index.get(key, ()):
            conv["botPausedUntil"] = row.get("bot_paused_until")


async def record_admin_reply(
    db: Database,
    *,
    session_id: str,
    message_id: str,
    content: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Record a live human-admin reply in `conversation_messages` and reopen if resolved."""
    iso = iso_utc(now if now is not None else datetime.now(UTC))
    trimmed = content[:8000]
    async with db.transaction():
        await db.execute(
            f"""UPDATE conversations
                SET message_count = message_count + 1,
                    updated_at = ?,
                    status = {_REOPENED_STATUS}
                WHERE session_id = ?""",
            (iso, session_id),
        )
        await db.execute(
            """INSERT INTO conversation_messages
                 (id, session_id, role, content, has_images, image_count, layer, provider, model,
                  fallback_used, sources_json, tools_used_json, created_at)
               VALUES (?, ?, 'assistant', ?, 0, 0, 'human_admin', 'human', 'admin', 0, '[]', '[]', ?)""",
            (message_id, session_id, trimmed, iso),
        )
    return {
        "id": message_id,
        "sessionId": session_id,
        "role": "assistant",
        "content": trimmed,
        "hasImages": False,
        "imageCount": 0,
        "layer": "human_admin",
        "provider": "human",
        "model": "admin",
        "fallbackUsed": False,
        "sources": [],
        "toolsUsed": [],
        "decision": None,
        "tierUsed": None,
        "estCostUsd": None,
        "rating": None,
        "feedbackNote": None,
        "ratedAt": None,
        "createdAt": iso,
    }
