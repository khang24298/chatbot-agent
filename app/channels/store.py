"""SQLite state of the chat channels: connections, incoming messages, and what a chat was told."""

from __future__ import annotations

import json
import logging
import re
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from app.channels.base import ChannelAdapter, InboundMessage
from app.channels.registry import WEBSITE, ChannelRegistry
from app.config import AppConfig
from app.conversations.store import iso_utc
from app.llm.secret_vault import (
    EncryptedVaultEntry,
    decrypt_secret_value,
    encrypt_secret_value,
    resolve_vault_master_secret,
)
from app.persona.channel_override import ChannelPersonaOverride, read_override
from app.roles.types import DEFAULT_GUEST_ROLE_ID
from app.storage.db import Database

logger = logging.getLogger(__name__)

_WEBHOOK_SECRET = "_webhook_secret"
# Longer than any channel keeps retrying an event, so a late duplicate is still recognised.
INBOX_RETENTION_MS = 7 * 24 * 60 * 60_000


class ConnectionInputError(ValueError):
    """The admin's input cannot be saved; the message is shown to them."""


@dataclass(slots=True)
class Connection:
    id: str
    adapter: str
    name: str
    agent_id: str | None
    enabled: bool
    disclosure: str
    public_url: str | None
    webhook_connected_at: str | None
    paused_until: str | None
    quota_alerted_month: str | None
    last_message_at: str | None
    last_error: str | None
    last_error_at: str | None
    default_role_id: str = DEFAULT_GUEST_ROLE_ID
    persona_override: ChannelPersonaOverride = field(default_factory=ChannelPersonaOverride)
    encrypted: dict[str, EncryptedVaultEntry] = field(default_factory=dict)

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "adapter": self.adapter,
            "name": self.name,
            "agentId": self.agent_id,
            "defaultRoleId": self.default_role_id,
            "enabled": self.enabled,
            "disclosure": self.disclosure,
            "publicUrl": self.public_url,
            "webhookPath": None if self.id == WEBSITE else f"/api/channels/{self.id}/webhook",
            "webhookConnectedAt": self.webhook_connected_at,
            "pausedUntil": self.paused_until,
            "lastMessageAt": self.last_message_at,
            "lastError": self.last_error,
            "lastErrorAt": self.last_error_at,
            # Names of the persona settings this channel has of its own.
            "personaOverrides": sorted(self.persona_override.to_api_dict()),
            # Previews only: the values never leave the server.
            "credentials": {
                name: entry.masked_preview
                for name, entry in self.encrypted.items()
                if name != _WEBHOOK_SECRET
            },
        }


def _read_connection(row: Mapping[str, Any]) -> Connection:
    return Connection(
        id=row["id"],
        adapter=row["adapter"],
        name=row["name"],
        agent_id=row["agent_id"],
        enabled=bool(row["enabled"]),
        disclosure=row["disclosure"],
        public_url=row["public_url"],
        webhook_connected_at=row["webhook_connected_at"],
        paused_until=row["paused_until"],
        quota_alerted_month=row["quota_alerted_month"],
        last_message_at=row["last_message_at"],
        last_error=row["last_error"],
        last_error_at=row["last_error_at"],
        default_role_id=row.get("default_role_id") or DEFAULT_GUEST_ROLE_ID,
        persona_override=read_override(row["persona_override_json"]),
        encrypted={
            name: EncryptedVaultEntry.from_dict(entry)
            for name, entry in json.loads(row["credentials_json"]).items()
        },
    )


async def list_connections(db: Database) -> list[Connection]:
    rows = await db.fetchall(
        "SELECT * FROM channel_connections ORDER BY id = ? DESC, created_at, id", (WEBSITE,)
    )
    return [_read_connection(row) for row in rows]


async def get_connection(db: Database, connection_id: str) -> Connection | None:
    row = await db.fetchone("SELECT * FROM channel_connections WHERE id = ?", (connection_id,))
    return _read_connection(row) if row else None


def decrypt_credentials(config: AppConfig, connection: Connection) -> tuple[dict[str, str], str]:
    """Returns the credentials and the webhook secret. Raises when the vault key was changed."""
    master = resolve_vault_master_secret(config) or ""
    values = {
        name: decrypt_secret_value(entry, master) for name, entry in connection.encrypted.items()
    }
    return values, values.pop(_WEBHOOK_SECRET)


def _encrypt(
    config: AppConfig, values: Mapping[str, str], now: datetime
) -> dict[str, EncryptedVaultEntry]:
    master = resolve_vault_master_secret(config)
    if not master:
        raise ConnectionInputError("Vault encryption master secret is not configured")
    return {name: encrypt_secret_value(value, master, now) for name, value in values.items()}


def _clean_credentials(adapter: ChannelAdapter, values: Mapping[str, str]) -> dict[str, str]:
    known = {f.name for f in adapter.credential_fields}
    if unknown := set(values) - known:
        raise ConnectionInputError(f"Unknown credential: {', '.join(sorted(unknown))}")
    return {name: value.strip() for name, value in values.items() if value.strip()}


def _dump(encrypted: Mapping[str, EncryptedVaultEntry]) -> str:
    return json.dumps({name: entry.to_dict() for name, entry in encrypted.items()})


async def _check_agent(db: Database, agent_id: str | None) -> None:
    if agent_id and not await db.fetchone("SELECT 1 FROM agents WHERE id = ?", (agent_id,)):
        raise ConnectionInputError("Agent not found")


async def _check_role(db: Database, role_id: str) -> None:
    if not role_id or not await db.fetchone("SELECT 1 FROM chat_roles WHERE id = ?", (role_id,)):
        raise ConnectionInputError("Role not found")


async def create_connection(
    db: Database,
    config: AppConfig,
    registry: ChannelRegistry,
    *,
    adapter_type: str,
    name: str,
    agent_id: str | None,
    credentials: Mapping[str, str],
    disclosure: str,
    now: datetime,
    default_role_id: str = DEFAULT_GUEST_ROLE_ID,
) -> Connection:
    adapter = registry.get(adapter_type)
    if adapter is None:
        raise ConnectionInputError(f'Unknown channel "{adapter_type}"')
    values = _clean_credentials(adapter, credentials)
    missing = [f.label for f in adapter.credential_fields if f.required and f.name not in values]
    if missing:
        raise ConnectionInputError(f"Missing: {', '.join(missing)}")
    values[_WEBHOOK_SECRET] = secrets.token_urlsafe(32)
    connection_id = f"{adapter_type}-{secrets.token_hex(4)}"
    iso = iso_utc(now)
    async with db.transaction():
        await _check_agent(db, agent_id)
        await _check_role(db, default_role_id)
        await db.execute(
            """INSERT INTO channel_connections
                 (id, adapter, name, agent_id, default_role_id, credentials_json, disclosure,
                  created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                connection_id,
                adapter_type,
                name,
                agent_id,
                default_role_id,
                _dump(_encrypt(config, values, now)),
                disclosure,
                iso,
                iso,
            ),
        )
    created = await get_connection(db, connection_id)
    assert created is not None
    return created


async def update_connection(
    db: Database,
    config: AppConfig,
    registry: ChannelRegistry,
    connection_id: str,
    *,
    name: str,
    agent_id: str | None,
    enabled: bool,
    credentials: Mapping[str, str],
    disclosure: str,
    now: datetime,
    default_role_id: str = DEFAULT_GUEST_ROLE_ID,
) -> Connection | None:
    """Credentials left out or empty keep their stored value."""
    async with db.transaction():
        connection = await get_connection(db, connection_id)
        if connection is None:
            return None
        await _check_agent(db, agent_id)
        await _check_role(db, default_role_id)
        if connection.id == WEBSITE:
            # The widget only configures who answers (agent_id) and its default chat role.
            name, enabled, disclosure, credentials = connection.name, True, "", {}
        encrypted = dict(connection.encrypted)
        if any(value.strip() for value in credentials.values()):
            adapter = registry.get(connection.adapter)
            if adapter is None:
                raise ConnectionInputError(f'Channel "{connection.adapter}" is not available')
            encrypted |= _encrypt(config, _clean_credentials(adapter, credentials), now)
        await db.execute(
            """UPDATE channel_connections
               SET name = ?, agent_id = ?, default_role_id = ?, enabled = ?,
                   credentials_json = ?, disclosure = ?, updated_at = ?
               WHERE id = ?""",
            (
                name,
                agent_id,
                default_role_id,
                int(enabled),
                _dump(encrypted),
                disclosure,
                iso_utc(now),
                connection_id,
            ),
        )
        return await get_connection(db, connection_id)


async def save_persona_override(
    db: Database, connection_id: str, override: ChannelPersonaOverride, now: datetime
) -> Connection | None:
    """Apart from `update_connection`, so changing the agent or a token cannot lose it."""
    await db.execute(
        "UPDATE channel_connections SET persona_override_json = ?, updated_at = ? WHERE id = ?",
        (json.dumps(override.to_api_dict(), ensure_ascii=False), iso_utc(now), connection_id),
        commit=True,
    )
    return await get_connection(db, connection_id)


async def delete_connection(db: Database, connection_id: str) -> bool:
    """Conversations stay; messages not answered yet are dropped with the connection."""
    if connection_id == WEBSITE:
        raise ConnectionInputError("The website channel cannot be deleted")
    cursor = await db.execute(
        "DELETE FROM channel_connections WHERE id = ?", (connection_id,), commit=True
    )
    return cursor.rowcount > 0


async def mark_webhook_connected(
    db: Database, connection_id: str, public_url: str, now: datetime
) -> None:
    await db.execute(
        """UPDATE channel_connections
           SET public_url = ?, webhook_connected_at = ?, last_error = NULL, last_error_at = NULL
           WHERE id = ?""",
        (public_url, iso_utc(now), connection_id),
        commit=True,
    )


async def record_send_result(
    db: Database, connection_id: str, error: str | None, now: datetime
) -> None:
    """Shown in /admin next to the connection."""
    await db.execute(
        """UPDATE channel_connections SET last_error = ?, last_error_at = ?
           WHERE id = ? AND (last_error IS NOT NULL OR ? IS NOT NULL)""",
        (error, iso_utc(now) if error else None, connection_id, error),
        commit=True,
    )


async def pause_connection(db: Database, connection_id: str, until: datetime) -> None:
    await db.execute(
        "UPDATE channel_connections SET paused_until = ? WHERE id = ?",
        (iso_utc(until), connection_id),
        commit=True,
    )


async def mark_quota_alerted(db: Database, connection_id: str, month: str) -> None:
    await db.execute(
        "UPDATE channel_connections SET quota_alerted_month = ? WHERE id = ?",
        (month, connection_id),
        commit=True,
    )


# ---------------------------------------------------------------------------
# Incoming messages
# ---------------------------------------------------------------------------

InboxStatus = Literal["waiting", "processing", "sending", "done"]


@dataclass(slots=True)
class InboxItem:
    id: int
    connection_id: str
    message: InboundMessage
    runs: int


def _read_item(row: Mapping[str, Any]) -> InboxItem:
    payload = json.loads(row["payload_json"])
    payload["images"] = tuple(payload["images"])
    return InboxItem(
        id=row["id"],
        connection_id=row["connection_id"],
        message=InboundMessage(**payload),
        runs=row["runs"],
    )


async def enqueue_message(
    db: Database,
    connection_id: str,
    message: InboundMessage,
    now: datetime,
    *,
    public_url: str | None = None,
) -> bool:
    """False when the channel delivered this message before."""
    payload = {name: getattr(message, name) for name in InboundMessage.__slots__}
    async with db.transaction():
        cursor = await db.execute(
            """INSERT OR IGNORE INTO channel_inbox
                 (connection_id, message_id, chat_id, payload_json, received_at)
               VALUES (?, ?, ?, ?, ?)""",
            (
                connection_id,
                message.message_id,
                message.chat_id,
                json.dumps(payload, ensure_ascii=False),
                int(now.timestamp() * 1000),
            ),
        )
        await db.execute(
            """UPDATE channel_connections
               SET last_message_at = ?, public_url = COALESCE(public_url, ?) WHERE id = ?""",
            (iso_utc(now), public_url, connection_id),
        )
    return cursor.rowcount > 0


async def claim_next(db: Database, *, now_ms: int, lease_ms: int) -> InboxItem | None:
    """Take the oldest message that may be answered now.

    One message at a time per chat, in order: a chat with an unfinished earlier message is
    skipped, so a slow chat does not hold up the others.
    """
    async with db.transaction():
        row = await db.fetchone(
            """UPDATE channel_inbox
               SET status = 'processing', runs = runs + 1, lease_until = ?
               WHERE id = (
                 SELECT i.id FROM channel_inbox i
                 WHERE ((i.status = 'waiting' AND i.run_after <= ?)
                        OR (i.status = 'processing' AND i.lease_until < ?))
                   AND NOT EXISTS (
                     SELECT 1 FROM channel_inbox e
                     WHERE e.connection_id = i.connection_id AND e.chat_id = i.chat_id
                       AND e.status <> 'done' AND e.id < i.id)
                 ORDER BY i.id LIMIT 1)
               RETURNING *""",
            (now_ms + lease_ms, now_ms, now_ms),
        )
    return _read_item(row) if row else None


async def take_interrupted_sends(db: Database, *, now_ms: int) -> list[InboxItem]:
    """Messages whose process stopped while the reply was going out. They are not run again."""
    async with db.transaction():
        rows = await db.fetchall(
            "SELECT * FROM channel_inbox WHERE status = 'sending' AND lease_until < ?", (now_ms,)
        )
        for row in rows:
            await finish_message(db, row["id"])
    return [_read_item(row) for row in rows]


async def renew_lease(db: Database, item_id: int, lease_until: int) -> None:
    await db.execute(
        "UPDATE channel_inbox SET lease_until = ? WHERE id = ?", (lease_until, item_id), commit=True
    )


async def release_message(
    db: Database, item_id: int, *, run_after: int, count_run: bool = True
) -> None:
    """Back to the queue. A run cut short by a restart does not count as a try."""
    await db.execute(
        """UPDATE channel_inbox SET status = 'waiting', run_after = ?, runs = runs - ?
           WHERE id = ?""",
        (run_after, 0 if count_run else 1, item_id),
        commit=True,
    )


async def mark_sending(db: Database, item_id: int) -> None:
    await db.execute(
        "UPDATE channel_inbox SET status = 'sending' WHERE id = ?", (item_id,), commit=True
    )


async def finish_message(db: Database, item_id: int) -> None:
    # The text lives on in the conversation; the row only recognises a late duplicate.
    await db.execute(
        "UPDATE channel_inbox SET status = 'done', payload_json = '{}' WHERE id = ?",
        (item_id,),
        commit=True,
    )


async def prune_inbox(db: Database, *, now_ms: int) -> None:
    await db.execute(
        "DELETE FROM channel_inbox WHERE status = 'done' AND received_at < ?",
        (now_ms - INBOX_RETENTION_MS,),
        commit=True,
    )


# ---------------------------------------------------------------------------
# Contacts
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class Contact:
    disclosed_at: str | None = None
    limit_notice_at: str | None = None
    bot_paused_until: str | None = None


async def get_contact(db: Database, connection_id: str, chat_id: str) -> Contact:
    row = await db.fetchone(
        """SELECT disclosed_at, limit_notice_at, bot_paused_until FROM channel_contacts
           WHERE connection_id = ? AND chat_id = ?""",
        (connection_id, chat_id),
    )
    return Contact(**row) if row else Contact()


async def mark_contact(
    db: Database,
    connection_id: str,
    chat_id: str,
    column: Literal["disclosed_at", "limit_notice_at"],
    now: datetime,
) -> None:
    await db.execute(
        f"""INSERT INTO channel_contacts (connection_id, chat_id, {column}) VALUES (?, ?, ?)
            ON CONFLICT(connection_id, chat_id) DO UPDATE SET {column} = excluded.{column}""",
        (connection_id, chat_id, iso_utc(now)),
        commit=True,
    )


async def set_contact_bot_pause(
    db: Database,
    connection_id: str,
    chat_id: str,
    paused_until: str | None,
) -> None:
    await db.execute(
        """INSERT INTO channel_contacts (connection_id, chat_id, bot_paused_until)
           VALUES (?, ?, ?)
           ON CONFLICT(connection_id, chat_id)
           DO UPDATE SET bot_paused_until = excluded.bot_paused_until""",
        (connection_id, chat_id, paused_until),
        commit=True,
    )


_UNSAFE_SESSION_CHARS = re.compile(r"[^A-Za-z0-9._@+-]")
_ESCAPED_SESSION_CHAR = re.compile(r"~([0-9a-fA-F]+)~")


def session_id_for(connection_id: str, chat_id: str) -> str:
    """One conversation per chat. Used in URLs, so other characters are written as ~hex."""
    safe = _UNSAFE_SESSION_CHARS.sub(lambda m: f"~{ord(m.group()):x}~", chat_id)
    return f"{connection_id}:{safe}"


def chat_id_from_session_id(connection_id: str, session_id: str) -> str | None:
    """Inverse of `session_id_for`. Returns None for website or mismatched prefix."""
    if not connection_id or connection_id == WEBSITE:
        return None
    prefix = f"{connection_id}:"
    if not session_id.startswith(prefix):
        return None
    encoded = session_id[len(prefix) :]
    if not encoded:
        return None
    return _ESCAPED_SESSION_CHAR.sub(lambda m: chr(int(m.group(1), 16)), encoded)
