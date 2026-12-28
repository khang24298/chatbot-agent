"""SQLite persistence of custom agents, and turning one into what the agent loop runs."""

from __future__ import annotations

import hashlib
import json
import secrets
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.agent.profile import OPTIONAL_TOOLS, AgentProfile, HandoffRule
from app.conversations.store import iso_utc
from app.custom_agents.types import (
    AgentModelConfig,
    AgentPersonaOverride,
    AgentRetrievalConfig,
    read_agent_persona,
    read_model_config,
    read_retrieval_config,
)
from app.identity import Principal, public_visitor
from app.rag.kb_admin import INTERNAL_POLICY
from app.storage.db import Database


class AgentInputError(ValueError):
    """The admin's input cannot be saved; the message is shown to them."""


class AgentInput(BaseModel):
    model_config = ConfigDict(populate_by_name=True, str_strip_whitespace=True)

    name: str = Field(..., min_length=1, max_length=80)
    instructions: str = Field(..., min_length=1, max_length=20_000)
    tools: list[str] = Field(default_factory=list)
    handoff_rule: HandoffRule = Field(default="always", alias="handoffRule")
    knowledge_base_ids: list[str] = Field(
        default_factory=list, max_length=50, alias="knowledgeBaseIds"
    )
    model_config_data: AgentModelConfig = Field(
        default_factory=AgentModelConfig, alias="modelConfig"
    )
    retrieval_config: AgentRetrievalConfig = Field(
        default_factory=AgentRetrievalConfig, alias="retrievalConfig"
    )
    persona: AgentPersonaOverride = Field(default_factory=AgentPersonaOverride, alias="persona")

    @field_validator("tools")
    @classmethod
    def _known_tools(cls, tools: list[str]) -> list[str]:
        if unknown := set(tools) - set(OPTIONAL_TOOLS):
            raise ValueError(f"Unknown tools: {', '.join(sorted(unknown))}")
        return sorted(set(tools))

    @field_validator("knowledge_base_ids")
    @classmethod
    def _readable_bases(cls, ids: list[str]) -> list[str]:
        if INTERNAL_POLICY in ids:
            raise ValueError("Internal documents cannot be given to an agent")
        return sorted(set(ids))


@dataclass(frozen=True, slots=True)
class CustomAgent:
    id: str
    name: str
    instructions: str
    tools: tuple[str, ...]
    handoff_rule: HandoffRule
    knowledge_base_ids: tuple[str, ...]
    updated_at: str
    model_config: AgentModelConfig = field(default_factory=AgentModelConfig)
    retrieval_config: AgentRetrievalConfig = field(default_factory=AgentRetrievalConfig)
    persona: AgentPersonaOverride = field(default_factory=AgentPersonaOverride)

    @property
    def version(self) -> str:
        content = json.dumps(
            [
                self.instructions,
                self.tools,
                self.handoff_rule,
                self.model_config.model_dump(mode="json"),
                self.retrieval_config.model_dump(mode="json"),
                self.persona.model_dump(mode="json"),
            ],
            sort_keys=True,
        )
        return hashlib.sha256(content.encode()).hexdigest()[:12]

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "instructions": self.instructions,
            "tools": list(self.tools),
            "handoffRule": self.handoff_rule,
            "knowledgeBaseIds": list(self.knowledge_base_ids),
            "modelConfig": self.model_config.to_api_dict(),
            "retrievalConfig": self.retrieval_config.to_api_dict(),
            "persona": self.persona.to_api_dict(),
            "updatedAt": self.updated_at,
        }


def _read_agent(row: Mapping[str, Any], base_ids: Sequence[str]) -> CustomAgent:
    return CustomAgent(
        id=row["id"],
        name=row["name"],
        instructions=row["instructions"],
        tools=tuple(json.loads(row["tools_json"])),
        handoff_rule=row["handoff_rule"],
        knowledge_base_ids=tuple(base_ids),
        updated_at=row["updated_at"],
        model_config=read_model_config(row.get("model_config_json") or "{}"),
        retrieval_config=read_retrieval_config(row.get("retrieval_config_json") or "{}"),
        persona=read_agent_persona(row.get("persona_json") or "{}"),
    )


async def list_agents(db: Database) -> list[CustomAgent]:
    rows = await db.fetchall("SELECT * FROM agents ORDER BY name, id")
    bases: dict[str, list[str]] = {}
    for link in await db.fetchall(
        "SELECT agent_id, kb_id FROM agent_knowledge_bases ORDER BY kb_id"
    ):
        bases.setdefault(link["agent_id"], []).append(link["kb_id"])
    return [_read_agent(row, bases.get(row["id"], [])) for row in rows]


async def get_agent(db: Database, agent_id: str) -> CustomAgent | None:
    row = await db.fetchone("SELECT * FROM agents WHERE id = ?", (agent_id,))
    if row is None:
        return None
    links = await db.fetchall(
        "SELECT kb_id FROM agent_knowledge_bases WHERE agent_id = ? ORDER BY kb_id", (agent_id,)
    )
    return _read_agent(row, [link["kb_id"] for link in links])


async def save_agent(
    db: Database, data: AgentInput, *, agent_id: str | None = None, now: datetime
) -> CustomAgent | None:
    """Create an agent, or replace the one with `agent_id` (None when there is no such agent)."""
    iso = iso_utc(now)
    model_config_json = json.dumps(data.model_config_data.to_api_dict(), ensure_ascii=False)
    retrieval_config_json = json.dumps(data.retrieval_config.to_api_dict(), ensure_ascii=False)
    persona_json = json.dumps(data.persona.to_api_dict(), ensure_ascii=False)
    values = (
        data.name,
        data.instructions,
        json.dumps(data.tools),
        data.handoff_rule,
        model_config_json,
        retrieval_config_json,
        persona_json,
        iso,
    )
    async with db.transaction():
        if agent_id is None:
            agent_id = f"agent-{secrets.token_hex(4)}"
            await db.execute(
                """INSERT INTO agents
                     (name, instructions, tools_json, handoff_rule,
                      model_config_json, retrieval_config_json, persona_json,
                      updated_at, id, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (*values, agent_id, iso),
            )
        else:
            cursor = await db.execute(
                """UPDATE agents SET name = ?, instructions = ?, tools_json = ?, handoff_rule = ?,
                     model_config_json = ?, retrieval_config_json = ?, persona_json = ?,
                     updated_at = ? WHERE id = ?""",
                (*values, agent_id),
            )
            if cursor.rowcount == 0:
                return None
        await db.execute("DELETE FROM agent_knowledge_bases WHERE agent_id = ?", (agent_id,))
        for kb_id in data.knowledge_base_ids:
            if not await db.fetchone("SELECT 1 FROM knowledge_bases WHERE id = ?", (kb_id,)):
                raise AgentInputError(f'Knowledge base "{kb_id}" not found')
            await db.execute(
                "INSERT INTO agent_knowledge_bases (agent_id, kb_id) VALUES (?, ?)",
                (agent_id, kb_id),
            )
        return await get_agent(db, agent_id)


async def delete_agent(db: Database, agent_id: str) -> bool:
    async with db.transaction():
        used = await db.fetchall(
            "SELECT name FROM channel_connections WHERE agent_id = ? ORDER BY name", (agent_id,)
        )
        if used:
            names = ", ".join(row["name"] for row in used)
            raise AgentInputError(f"Agent is still answering on: {names}")
        cursor = await db.execute("DELETE FROM agents WHERE id = ?", (agent_id,))
        return cursor.rowcount > 0


async def resolve_agent(
    db: Database, agent_id: str | None, *, session_id: str
) -> tuple[AgentProfile | None, Principal]:
    """What `SupportAgentInput` needs to run an agent; no ID is the default bot.

    Raises when the agent is gone: another bot must not answer in its place.
    """
    if agent_id is None:
        return None, public_visitor(session_id)
    agent = await get_agent(db, agent_id)
    if agent is None:
        raise LookupError(f"agent {agent_id} does not exist")
    profile = AgentProfile(
        agent_id=agent.id,
        version=agent.version,
        instructions=agent.instructions,
        tools=frozenset(agent.tools),
        handoff_rule=agent.handoff_rule,
        model_config=agent.model_config,
        retrieval_config=agent.retrieval_config,
    )
    principal = Principal(
        subject=f"visitor:{session_id}", policy_ids=frozenset(agent.knowledge_base_ids)
    )
    return profile, principal
