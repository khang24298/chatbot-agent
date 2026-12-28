"""SQLite persistence for chat roles and per-channel user role overrides."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from app.conversations.store import iso_utc
from app.rag.kb_admin import INTERNAL_POLICY
from app.rag.vietnamese import fold_vietnamese
from app.roles.types import (
    DEFAULT_GUEST_ROLE_ID,
    ROLE_ID_PATTERN,
    ChannelUserRole,
    ChannelUserRoleInput,
    ChatRole,
    ChatRoleInput,
    RoleSource,
)
from app.storage.db import Database

_MAX_ROLE_ID_CHARS = 40
_ROLE_ID_RE = re.compile(ROLE_ID_PATTERN)


class RoleInputError(ValueError):
    """User-facing validation or conflict error for chat role operations."""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def _slugify_role_id(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", fold_vietnamese(name)).strip("-")
    slug = slug[:_MAX_ROLE_ID_CHARS].strip("-")
    return slug or "role"


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _read_role(row: Mapping[str, Any], kb_ids: Sequence[str]) -> ChatRole:
    return ChatRole(
        id=row["id"],
        name=row["name"],
        description=row["description"],
        is_system=bool(row["is_system"]),
        kb_access_mode=row["kb_access_mode"],
        knowledge_base_ids=tuple(kb_ids),
        tools_mode=row["tools_mode"],
        allowed_tools=tuple(json.loads(row["allowed_tools_json"])),
        handoff_rule=row["handoff_rule"],
        preferred_tier=row["preferred_tier"],
        allowed_route_ids=tuple(json.loads(row["allowed_route_ids_json"])),
        rate_limit_per_10_min=row["rate_limit_per_10_min"],
        rate_limit_per_day=row["rate_limit_per_day"],
        can_use_cache=bool(row["can_use_cache"]),
        instructions=row["instructions"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _read_channel_user_role(row: Mapping[str, Any]) -> ChannelUserRole:
    return ChannelUserRole(
        connection_id=row["connection_id"],
        user_id=row["user_id"],
        role_id=row["role_id"],
        display_name=row["display_name"],
        note=row["note"],
        updated_by=row["updated_by"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


async def list_roles(db: Database) -> list[ChatRole]:
    rows = await db.fetchall("SELECT * FROM chat_roles ORDER BY is_system DESC, name, id")
    bases: dict[str, list[str]] = {}
    for link in await db.fetchall(
        "SELECT role_id, kb_id FROM chat_role_knowledge_bases ORDER BY kb_id"
    ):
        bases.setdefault(link["role_id"], []).append(link["kb_id"])
    return [_read_role(row, bases.get(row["id"], [])) for row in rows]


async def get_role(db: Database, role_id: str) -> ChatRole | None:
    row = await db.fetchone("SELECT * FROM chat_roles WHERE id = ?", (role_id,))
    if row is None:
        return None
    links = await db.fetchall(
        "SELECT kb_id FROM chat_role_knowledge_bases WHERE role_id = ? ORDER BY kb_id",
        (role_id,),
    )
    return _read_role(row, [link["kb_id"] for link in links])


async def get_role_usage_counts(db: Database) -> dict[str, dict[str, int]]:
    """Return channel default and user override counts keyed by role_id."""
    roles = await db.fetchall("SELECT id FROM chat_roles")
    counts: dict[str, dict[str, int]] = {row["id"]: {"channels": 0, "users": 0} for row in roles}
    channel_rows = await db.fetchall(
        "SELECT default_role_id AS role_id, COUNT(*) AS n FROM channel_connections GROUP BY default_role_id"
    )
    for row in channel_rows:
        entry = counts.setdefault(row["role_id"], {"channels": 0, "users": 0})
        entry["channels"] = int(row["n"])
    user_rows = await db.fetchall(
        "SELECT role_id, COUNT(*) AS n FROM channel_user_roles GROUP BY role_id"
    )
    for row in user_rows:
        entry = counts.setdefault(row["role_id"], {"channels": 0, "users": 0})
        entry["users"] = int(row["n"])
    return counts


async def save_role(
    db: Database,
    data: ChatRoleInput,
    *,
    role_id: str | None = None,
    now: datetime,
) -> ChatRole | None:
    """Create a chat role, or update an existing one (returns None if role_id not found)."""
    if INTERNAL_POLICY in data.knowledge_base_ids:
        raise RoleInputError("Internal documents cannot be granted to a chat role", status_code=400)

    iso = iso_utc(now)
    allowed_tools_json = json.dumps(data.allowed_tools)
    allowed_route_ids_json = json.dumps(data.allowed_route_ids)
    can_use_cache = 1 if data.can_use_cache else 0

    async with db.transaction():
        for kb_id in data.knowledge_base_ids:
            if not await db.fetchone("SELECT 1 FROM knowledge_bases WHERE id = ?", (kb_id,)):
                raise RoleInputError(f'Knowledge base "{kb_id}" not found', status_code=400)

        if role_id is None:
            target_id = data.id if data.id is not None else _slugify_role_id(data.name)
            if not _ROLE_ID_RE.fullmatch(target_id):
                raise RoleInputError(
                    f'Invalid role ID "{target_id}": use a-z, 0-9 and "-"', status_code=400
                )
            if await db.fetchone("SELECT 1 FROM chat_roles WHERE id = ?", (target_id,)):
                raise RoleInputError(f'Role "{target_id}" already exists', status_code=409)
            await db.execute(
                """INSERT INTO chat_roles (
                     id, name, description, is_system, kb_access_mode, tools_mode,
                     allowed_tools_json, handoff_rule, preferred_tier, allowed_route_ids_json,
                     rate_limit_per_10_min, rate_limit_per_day, can_use_cache, instructions,
                     created_at, updated_at
                   ) VALUES (?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    target_id,
                    data.name,
                    data.description,
                    data.kb_access_mode,
                    data.tools_mode,
                    allowed_tools_json,
                    data.handoff_rule,
                    data.preferred_tier,
                    allowed_route_ids_json,
                    data.rate_limit_per_10_min,
                    data.rate_limit_per_day,
                    can_use_cache,
                    data.instructions,
                    iso,
                    iso,
                ),
            )
        else:
            target_id = role_id
            cursor = await db.execute(
                """UPDATE chat_roles
                   SET name = ?, description = ?, kb_access_mode = ?, tools_mode = ?,
                       allowed_tools_json = ?, handoff_rule = ?, preferred_tier = ?,
                       allowed_route_ids_json = ?, rate_limit_per_10_min = ?,
                       rate_limit_per_day = ?, can_use_cache = ?, instructions = ?,
                       updated_at = ?
                   WHERE id = ?""",
                (
                    data.name,
                    data.description,
                    data.kb_access_mode,
                    data.tools_mode,
                    allowed_tools_json,
                    data.handoff_rule,
                    data.preferred_tier,
                    allowed_route_ids_json,
                    data.rate_limit_per_10_min,
                    data.rate_limit_per_day,
                    can_use_cache,
                    data.instructions,
                    iso,
                    target_id,
                ),
            )
            if cursor.rowcount == 0:
                return None

        await db.execute("DELETE FROM chat_role_knowledge_bases WHERE role_id = ?", (target_id,))
        for kb_id in data.knowledge_base_ids:
            await db.execute(
                "INSERT INTO chat_role_knowledge_bases (role_id, kb_id) VALUES (?, ?)",
                (target_id, kb_id),
            )

        return await get_role(db, target_id)


async def delete_role(db: Database, role_id: str) -> bool:
    """Delete a non-system chat role that is not referenced by any channel or user override."""
    async with db.transaction():
        row = await db.fetchone("SELECT id, is_system FROM chat_roles WHERE id = ?", (role_id,))
        if row is None:
            return False
        if row["id"] == DEFAULT_GUEST_ROLE_ID or bool(row["is_system"]):
            raise RoleInputError("System role cannot be deleted", status_code=409)

        channels = await db.fetchall(
            "SELECT name FROM channel_connections WHERE default_role_id = ? ORDER BY name, id",
            (role_id,),
        )
        if channels:
            names = ", ".join(ch["name"] for ch in channels)
            raise RoleInputError(
                f"Role is still set as default on channel(s): {names}", status_code=409
            )

        user_count_row = await db.fetchone(
            "SELECT COUNT(*) AS n FROM channel_user_roles WHERE role_id = ?",
            (role_id,),
        )
        user_count = int(user_count_row["n"]) if user_count_row else 0
        if user_count > 0:
            raise RoleInputError(
                f"Role is still assigned to {user_count} channel user(s)", status_code=409
            )

        cursor = await db.execute("DELETE FROM chat_roles WHERE id = ?", (role_id,))
        return cursor.rowcount > 0


async def list_channel_user_roles(
    db: Database,
    connection_id: str,
    *,
    query: str | None = None,
    role_id: str | None = None,
) -> list[ChannelUserRole]:
    clauses = ["connection_id = ?"]
    params: list[Any] = [connection_id]

    if role_id is not None and role_id.strip():
        clauses.append("role_id = ?")
        params.append(role_id.strip())

    if query is not None and query.strip():
        pattern = f"%{_escape_like(query.strip().lower())}%"
        clauses.append(
            "(LOWER(user_id) LIKE ? ESCAPE '\\' OR LOWER(COALESCE(display_name, '')) LIKE ? ESCAPE '\\')"
        )
        params.extend((pattern, pattern))

    sql = (
        "SELECT * FROM channel_user_roles "
        f"WHERE {' AND '.join(clauses)} "
        "ORDER BY updated_at DESC, user_id ASC"
    )
    rows = await db.fetchall(sql, params)
    return [_read_channel_user_role(row) for row in rows]


async def get_channel_user_role(
    db: Database, connection_id: str, user_id: str
) -> ChannelUserRole | None:
    row = await db.fetchone(
        "SELECT * FROM channel_user_roles WHERE connection_id = ? AND user_id = ?",
        (connection_id, user_id),
    )
    return _read_channel_user_role(row) if row is not None else None


async def upsert_channel_user_role(
    db: Database,
    connection_id: str,
    user_id: str,
    data: ChannelUserRoleInput,
    *,
    updated_by: str,
    now: datetime,
) -> ChannelUserRole:
    """Assign or update a per-channel role override for an external user ID."""
    clean_user_id = user_id.strip()
    if not clean_user_id:
        raise RoleInputError("User ID must not be empty", status_code=400)

    iso = iso_utc(now)
    async with db.transaction():
        if not await db.fetchone(
            "SELECT 1 FROM channel_connections WHERE id = ?", (connection_id,)
        ):
            raise RoleInputError(f'Channel connection "{connection_id}" not found', status_code=404)
        if not await db.fetchone("SELECT 1 FROM chat_roles WHERE id = ?", (data.role_id,)):
            raise RoleInputError(f'Role "{data.role_id}" not found', status_code=400)

        await db.execute(
            """INSERT INTO channel_user_roles (
                 connection_id, user_id, role_id, display_name, note,
                 updated_by, created_at, updated_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(connection_id, user_id) DO UPDATE SET
                 role_id = excluded.role_id,
                 display_name = excluded.display_name,
                 note = excluded.note,
                 updated_by = excluded.updated_by,
                 updated_at = excluded.updated_at""",
            (
                connection_id,
                clean_user_id,
                data.role_id,
                data.display_name,
                data.note,
                updated_by,
                iso,
                iso,
            ),
        )
        saved = await get_channel_user_role(db, connection_id, clean_user_id)
        assert saved is not None
        return saved


async def delete_channel_user_role(db: Database, connection_id: str, user_id: str) -> bool:
    cursor = await db.execute(
        "DELETE FROM channel_user_roles WHERE connection_id = ? AND user_id = ?",
        (connection_id, user_id),
        commit=True,
    )
    return cursor.rowcount > 0


async def resolve_user_role(
    db: Database,
    connection_id: str,
    default_role_id: str,
    external_user_id: str | None,
) -> tuple[ChatRole, RoleSource]:
    """Resolve the active ChatRole for a user on a channel connection.

    Returns `(role, "override")` when an explicit per-user override exists;
    otherwise loads `default_role_id` (falling back to `'guest'`) and returns
    `(role, "channel_default")`.
    """
    if external_user_id is not None and external_user_id.strip():
        override = await get_channel_user_role(db, connection_id, external_user_id.strip())
        if override is not None:
            role = await get_role(db, override.role_id)
            if role is not None:
                return role, "override"

    role = await get_role(db, default_role_id) if default_role_id else None
    if role is None and default_role_id != DEFAULT_GUEST_ROLE_ID:
        role = await get_role(db, DEFAULT_GUEST_ROLE_ID)
    if role is None:
        raise LookupError(f'Default chat role "{DEFAULT_GUEST_ROLE_ID}" not found')
    return role, "channel_default"
