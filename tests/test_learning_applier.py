"""Phase 2 tests: Atomic proposal apply, cache invalidation, RBAC & rollback."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from app.hot_data.store import (
    clear_hot_data_isolate_cache,
    get_active_hot_version,
    get_hot_data_source,
    upsert_hot_data_source,
)
from app.hot_data.types import UpsertHotDataSourceInput
from app.identity.admin import AdminActor
from app.learning.applier import (
    ProposalPermissionError,
    ProposalStateError,
    apply_proposal,
    rollback_proposal,
)
from app.persona.store import clear_persona_cache, get_agent_persona, save_agent_persona
from app.rag.golden_qa import (
    GOLDEN_QA_VECTOR_NAMESPACE,
    clear_golden_qa_count_cache,
    get_golden_qa_count,
    list_golden_qa,
)
from app.rag.kb_admin import get_kb_doc, upsert_kb_doc
from app.routes import AppRuntime
from app.storage.db import Database
from app.storage.vector_store import SQLiteNumpyVectorStore
from tests.conftest import FakeEmbeddingAdapter, FakeKVStore, make_test_config

OWNER = AdminActor(id="owner-1", name="owner", role="owner")
AGENT = AdminActor(id="agent-1", name="agent", role="agent")
AUDITOR = AdminActor(id="auditor-1", name="auditor", role="auditor")


def _make_runtime(db: Database) -> AppRuntime:
    return AppRuntime(
        config=make_test_config(),
        db=db,
        kv=FakeKVStore(),
        vector_store=SQLiteNumpyVectorStore(db),
        embeddings=FakeEmbeddingAdapter(),
        now=lambda: datetime(2026, 12, 29, 10, 0, tzinfo=UTC),
    )


async def _insert_proposal(
    db: Database,
    *,
    kind: str = "fix",
    target_type: str,
    target_id: str = "",
    topic_key: str = "test-topic",
    payload: dict[str, Any],
) -> str:
    prop_id = str(uuid.uuid4())
    iso = "2026-12-29T09:00:00Z"
    await db.execute(
        """INSERT INTO learning_proposals (
             id, kind, target_type, target_id, topic_key,
             title, diagnosis, confidence, priority,
             signal_count, evidence_json, proposed_payload_json,
             status, created_at, updated_at
           ) VALUES (?, ?, ?, ?, ?, ?, ?, 0.85, 'medium', 1, '[]', ?, 'pending', ?, ?)""",
        (
            prop_id,
            kind,
            target_type,
            target_id,
            topic_key,
            f"Proposal for {target_type}",
            "Diagnosis",
            json.dumps(payload, ensure_ascii=False),
            iso,
            iso,
        ),
        commit=True,
    )
    return prop_id


class TestLearningApplier:
    async def test_rbac_blocks_agent_and_auditor_from_apply_and_rollback(
        self, db: Database
    ) -> None:
        rt = _make_runtime(db)
        prop_id = await _insert_proposal(
            db,
            target_type="persona",
            target_id="customInstructions",
            payload={
                "field": "customInstructions",
                "mode": "append",
                "originalValue": "",
                "proposedValue": "Always greet politely.",
            },
        )

        with pytest.raises(ProposalPermissionError):
            await apply_proposal(rt, prop_id, actor=AGENT)
        with pytest.raises(ProposalPermissionError):
            await apply_proposal(rt, prop_id, actor=AUDITOR)

        applied = await apply_proposal(rt, prop_id, actor=OWNER)
        assert applied.status == "applied"

        with pytest.raises(ProposalPermissionError):
            await rollback_proposal(rt, prop_id, actor=AGENT)

    async def test_kb_apply_with_edited_payload_bumps_version_and_rollback_restores(
        self, db: Database
    ) -> None:
        rt = _make_runtime(db)
        await upsert_kb_doc(
            db,
            rt.kv,
            rt.vector_store,
            rt.get_embeddings(),
            source_id="guide.md",
            name="guide.md",
            lang="vi",
            category="general",
            content="# Guide\n\nOriginal section.",
            access_policy="public",
        )
        v_before_row = await db.fetchone("SELECT value FROM kb_meta WHERE key = 'kb_version'")
        v_before = str(v_before_row["value"]) if v_before_row else ""

        prop_id = await _insert_proposal(
            db,
            target_type="kb",
            target_id="guide.md",
            payload={
                "mode": "append_section",
                "sourceId": "guide.md",
                "docName": "guide.md",
                "lang": "vi",
                "category": "general",
                "accessPolicy": "public",
                "sectionHeading": "## New Section",
                "originalSnippet": "",
                "proposedMarkdown": "Draft text.",
            },
        )

        edited = {
            "mode": "append_section",
            "sourceId": "guide.md",
            "docName": "guide.md",
            "lang": "vi",
            "category": "general",
            "accessPolicy": "public",
            "sectionHeading": "## New Section",
            "originalSnippet": "",
            "proposedMarkdown": "Admin edited text.",
        }
        applied = await apply_proposal(
            rt, prop_id, actor=OWNER, edited_payload=edited, review_note="Approved with edit"
        )
        assert applied.status == "applied"
        assert applied.admin_edited_payload_json is not None

        v_after_row = await db.fetchone("SELECT value FROM kb_meta WHERE key = 'kb_version'")
        v_after = str(v_after_row["value"]) if v_after_row else ""
        assert v_after != v_before
        doc_after = await get_kb_doc(db, "guide.md")
        assert doc_after is not None
        assert "Admin edited text." in doc_after.content

        # Cannot apply an already applied proposal
        with pytest.raises(ProposalStateError):
            await apply_proposal(rt, prop_id, actor=OWNER)

        rolled = await rollback_proposal(rt, prop_id, actor=OWNER, reason="Reverted")
        assert rolled.status == "rolled_back"
        doc_restored = await get_kb_doc(db, "guide.md")
        assert doc_restored is not None
        assert doc_restored.content == "# Guide\n\nOriginal section."

    async def test_hot_data_apply_bumps_version_and_rollback_restores(self, db: Database) -> None:
        clear_hot_data_isolate_cache()
        rt = _make_runtime(db)
        await upsert_hot_data_source(
            db=db,
            kv=rt.kv,
            source_id="known-issues",
            data=UpsertHotDataSourceInput(
                name="Known Issues",
                policyId="public",
                inputMode="file",
                inlineContent="Issue 1: None",
            ),
        )
        hv_before = await get_active_hot_version(rt.kv, db)

        prop_id = await _insert_proposal(
            db,
            target_type="hot_data",
            target_id="known-issues",
            payload={
                "hotSourceId": "known-issues",
                "mode": "append",
                "originalContent": "Issue 1: None",
                "proposedContent": "Issue 2: Restart tunnel on macOS.",
            },
        )
        applied = await apply_proposal(rt, prop_id, actor=OWNER)
        assert applied.status == "applied"
        hv_after = await get_active_hot_version(rt.kv, db)
        assert hv_after != hv_before

        src = await get_hot_data_source(db, "known-issues")
        assert src is not None and "Issue 2: Restart tunnel on macOS." in src.cached_content

        rolled = await rollback_proposal(rt, prop_id, actor=OWNER)
        assert rolled.status == "rolled_back"
        src_restored = await get_hot_data_source(db, "known-issues")
        assert src_restored is not None and src_restored.cached_content == "Issue 1: None"

    async def test_persona_apply_invalidates_cache_and_rollback_restores(
        self, db: Database
    ) -> None:
        clear_persona_cache()
        rt = _make_runtime(db)
        base_persona = (await get_agent_persona(db)).to_api_dict()
        base_persona["productFactsVi"] = "Initial fact."
        await save_agent_persona(db, base_persona)
        p_before = await get_agent_persona(db)

        prop_id = await _insert_proposal(
            db,
            target_type="persona",
            target_id="productFactsVi",
            payload={
                "field": "productFactsVi",
                "mode": "append",
                "originalValue": "Initial fact.",
                "proposedValue": "Always include exact CLI command.",
            },
        )
        applied = await apply_proposal(rt, prop_id, actor=OWNER)
        assert applied.status == "applied"

        # Cache must reflect the new persona immediately without bypass_cache=True
        p_after = await get_agent_persona(db)
        assert "Always include exact CLI command." in str(p_after.to_api_dict()["productFactsVi"])
        assert p_after.version != p_before.version

        rolled = await rollback_proposal(rt, prop_id, actor=OWNER)
        assert rolled.status == "rolled_back"
        p_restored = await get_agent_persona(db)
        assert p_restored.to_api_dict()["productFactsVi"] == "Initial fact."
        assert p_restored.version == p_before.version

    async def test_golden_qa_apply_and_rollback_deletes_record_and_vector(
        self, db: Database
    ) -> None:
        clear_golden_qa_count_cache()
        rt = _make_runtime(db)
        assert await get_golden_qa_count(db) == 0

        prop_id = await _insert_proposal(
            db,
            kind="reinforce",
            target_type="golden_qa",
            target_id="",
            payload={
                "lang": "vi",
                "tag": "product",
                "questionText": "Cài đặt MCP thế nào?",
                "answerText": "Chạy npx @local-mcp/cli init.",
                "sourceMessageId": "msg-99",
            },
        )
        applied = await apply_proposal(rt, prop_id, actor=OWNER)
        assert applied.status == "applied"
        assert await get_golden_qa_count(db) == 1
        items = await list_golden_qa(db)
        assert len(items) == 1
        q_vec = await rt.get_embeddings().embed_one("Cài đặt MCP thế nào?")
        vec_matches = await rt.vector_store.query(
            q_vec, namespace=GOLDEN_QA_VECTOR_NAMESPACE, top_k=5
        )
        assert len(vec_matches) == 1

        rolled = await rollback_proposal(rt, prop_id, actor=OWNER)
        assert rolled.status == "rolled_back"
        assert await get_golden_qa_count(db) == 0
        assert await list_golden_qa(db) == []
        vec_matches_after = await rt.vector_store.query(
            q_vec, namespace=GOLDEN_QA_VECTOR_NAMESPACE, top_k=5
        )
        assert len(vec_matches_after) == 0
