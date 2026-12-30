"""Admin identities: roles, permissions, named access keys and the audit log."""

from __future__ import annotations

import hashlib
import logging
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, get_args

from app.storage.db import Database

logger = logging.getLogger(__name__)

Role = Literal["owner", "editor", "agent", "auditor"]

Permission = Literal[
    "self:read",
    "kb:read",
    "kb:write",
    "hot:read",
    "hot:write",
    "persona:read",
    "persona:write",
    "golden:read",
    "golden:write",
    "router:read",
    "router:write",
    "models:read",
    "models:write",
    "secrets:read",
    "secrets:write",
    "conversations:read",
    "conversations:write",
    "bots:read",
    "bots:write",
    "roles:read",
    "roles:write",
    "channels:read",
    # Holds the tokens of the bot accounts.
    "channels:write",
    "metrics:read",
    "audit:read",
    "access:manage",
    "learning:read",
    "learning:write",
]

# Anything a role does not list is denied.
ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    "owner": frozenset(get_args(Permission)),
    "editor": frozenset(
        {
            "self:read",
            "kb:read",
            "kb:write",
            "hot:read",
            "hot:write",
            "persona:read",
            "persona:write",
            "golden:read",
            "golden:write",
            "router:read",
            "router:write",
            "models:read",
            "bots:read",
            "bots:write",
            "roles:read",
            "roles:write",
            "channels:read",
            "learning:read",
            "learning:write",
        }
    ),
    "agent": frozenset(
        {
            "self:read",
            "conversations:read",
            "conversations:write",
            "golden:read",
            "roles:read",
            "learning:read",
        }
    ),
    "auditor": frozenset(
        {"self:read", "audit:read", "metrics:read", "roles:read", "learning:read"}
    ),
}

TOKEN_PREFIX = "adm_"
_PREFIX_DISPLAY_CHARS = 10
AUDIT_RETENTION_DAYS = 180
_PRUNE_EVERY = 100
_LAST_USED_RESOLUTION = timedelta(minutes=1)


@dataclass(frozen=True, slots=True)
class AdminActor:
    id: str
    name: str
    role: str

    @property
    def permissions(self) -> frozenset[Permission]:
        return ROLE_PERMISSIONS.get(self.role, frozenset())  # type: ignore[call-overload]

    def can(self, permission: Permission) -> bool:
        return permission in self.permissions


# The ADMIN_API_KEY from the environment: first setup and recovery.
ENV_OWNER = AdminActor(id="env", name="ADMIN_API_KEY", role="owner")


@dataclass(slots=True)
class AdminKey:
    id: str
    name: str
    role: str
    key_prefix: str
    created_at: str
    created_by: str
    last_used_at: str | None = None
    revoked_at: str | None = None

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "role": self.role,
            "keyPrefix": self.key_prefix,
            "createdAt": self.created_at,
            "createdBy": self.created_by,
            "lastUsedAt": self.last_used_at,
            "revokedAt": self.revoked_at,
        }


_KEY_COLUMNS = "id, name, role, key_prefix, created_at, created_by, last_used_at, revoked_at"


def _iso(dt: datetime) -> str:
    """Fixed-width UTC timestamp, so that string comparison is chronological."""
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _hash_token(token: str) -> str:
    # A plain hash is enough: tokens carry 256 random bits, so there is nothing to brute-force.
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


async def create_admin_key(
    db: Database, *, name: str, role: Role, created_by: str, now: datetime
) -> tuple[AdminKey, str]:
    """Return the stored key and its token. The token cannot be recovered afterwards."""
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    key = AdminKey(
        id=f"key_{uuid.uuid4().hex[:16]}",
        name=name,
        role=role,
        key_prefix=token[:_PREFIX_DISPLAY_CHARS],
        created_at=_iso(now),
        created_by=created_by,
    )
    await db.execute(
        """
        INSERT INTO admin_keys (id, name, role, key_hash, key_prefix, created_at, created_by)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            key.id,
            key.name,
            key.role,
            _hash_token(token),
            key.key_prefix,
            key.created_at,
            key.created_by,
        ),
        commit=True,
    )
    return key, token


async def list_admin_keys(db: Database) -> list[AdminKey]:
    rows = await db.fetchall(f"SELECT {_KEY_COLUMNS} FROM admin_keys ORDER BY created_at DESC")
    return [AdminKey(**row) for row in rows]


async def revoke_admin_key(db: Database, key_id: str, *, now: datetime) -> AdminKey | None:
    await db.execute(
        "UPDATE admin_keys SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
        (_iso(now), key_id),
        commit=True,
    )
    row = await db.fetchone(f"SELECT {_KEY_COLUMNS} FROM admin_keys WHERE id = ?", (key_id,))
    return AdminKey(**row) if row else None


async def authenticate_admin_key(db: Database, token: str, *, now: datetime) -> AdminActor | None:
    """Resolve a named key. Looked up on every request, so revocation is immediate."""
    row = await db.fetchone(
        "SELECT id, name, role, last_used_at FROM admin_keys "
        "WHERE key_hash = ? AND revoked_at IS NULL",
        (_hash_token(token),),
    )
    if row is None:
        return None
    if row["last_used_at"] is None or row["last_used_at"] < _iso(now - _LAST_USED_RESOLUTION):
        await db.execute(
            "UPDATE admin_keys SET last_used_at = ? WHERE id = ?",
            (_iso(now), row["id"]),
            commit=True,
        )
    return AdminActor(id=str(row["id"]), name=str(row["name"]), role=str(row["role"]))


async def prune_audit_log(db: Database, *, now: datetime) -> None:
    await db.execute(
        "DELETE FROM admin_audit_log WHERE at < ?",
        (_iso(now - timedelta(days=AUDIT_RETENTION_DAYS)),),
        commit=True,
    )


async def write_audit_entry(
    db: Database,
    actor: AdminActor,
    *,
    action: str,
    target: str,
    status: int,
    now: datetime,
) -> None:
    """Append one entry. Never raises: an audit failure is logged, not shown to the caller."""
    try:
        cursor = await db.execute(
            """
            INSERT INTO admin_audit_log (at, actor_id, actor_name, role, action, target, status)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (_iso(now), actor.id, actor.name, actor.role, action, target[:200], status),
            commit=True,
        )
        if (cursor.lastrowid or 0) % _PRUNE_EVERY == 1:
            await prune_audit_log(db, now=now)
    except Exception:  # noqa: BLE001
        logger.exception("admin audit write failed: actor=%s action=%s", actor.id, action)


async def list_audit_entries(
    db: Database, *, limit: int, before: int | None = None
) -> list[dict[str, Any]]:
    """Newest first; `before` is the id of the last entry of the previous page."""
    where = "WHERE id < ?" if before is not None else ""
    params = (before, limit) if before is not None else (limit,)
    rows = await db.fetchall(
        f"SELECT id, at, actor_id, actor_name, role, action, target, status "
        f"FROM admin_audit_log {where} ORDER BY id DESC LIMIT ?",
        params,
    )
    return [
        {
            "id": row["id"],
            "at": row["at"],
            "actorId": row["actor_id"],
            "actorName": row["actor_name"],
            "role": row["role"],
            "action": row["action"],
            "target": row["target"],
            "status": row["status"],
        }
        for row in rows
    ]
