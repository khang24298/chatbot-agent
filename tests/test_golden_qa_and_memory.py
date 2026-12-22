"""Phase 4: Async Lead Slot Memory & 1-Click Teach Bot (golden_qa) tests.

Mirrors test/golden-qa-and-memory.test.ts 1-to-1 against real SQLite + SQLiteNumpyVectorStore.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine, Mapping, Sequence
from typing import Any

import pytest

from app.agent.loop import (
    ChatHistoryMessage,
    SupportAgentDeps,
    SupportAgentInput,
    run_support_agent,
)
from app.conversations.lead_memory import (
    extract_lead_signals,
    format_customer_memory,
    get_lead_state,
    merge_lead_state,
)
from app.llm.types import LLMRequest, LLMResponse, LLMUsage
from app.rag.golden_qa import (
    GOLDEN_QA_COUNT_META_KEY,
    GOLDEN_QA_VECTOR_NAMESPACE,
    clear_golden_qa_count_cache,
    create_golden_qa,
    delete_golden_qa,
    list_golden_qa,
    update_golden_qa,
)
from app.storage.db import Database
from app.storage.vector_store import SQLiteNumpyVectorStore, VectorMatch, VectorRecord
from tests.conftest import FakeEmbeddingAdapter, FakeKVStore, make_test_config


class _SpyVectorStore(SQLiteNumpyVectorStore):
    """Wraps SQLiteNumpyVectorStore to record namespaces queried, upserts, and deletes."""

    def __init__(self, db: Database) -> None:
        super().__init__(db)
        self.queried_namespaces: list[str] = []
        self.upserted_ids: list[tuple[str, str]] = []
        self.deleted_ids: list[tuple[str, str]] = []

    async def upsert(self, namespace: str, records: Sequence[VectorRecord]) -> int:
        for r in records:
            self.upserted_ids.append((namespace, r.id))
        return await super().upsert(namespace, records)

    async def delete_by_ids(self, namespace: str, ids: Sequence[str]) -> int:
        for i in ids:
            self.deleted_ids.append((namespace, i))
        return await super().delete_by_ids(namespace, ids)

    async def query(
        self,
        vector: Sequence[float],
        namespace: str,
        top_k: int = 5,
        filter: Mapping[str, Any] | None = None,
    ) -> list[VectorMatch]:
        self.queried_namespaces.append(namespace)
        return await super().query(vector, namespace, top_k=top_k, filter=filter)


class _CountingEmbedding(FakeEmbeddingAdapter):
    """Deterministic constant-vector embedder so cosine similarity is 1.0 when testing golden_qa."""

    def __init__(self, fixed_vec: list[float] | None = None) -> None:
        super().__init__(dimensions=3)
        self._fixed = fixed_vec
        self.embed_one_calls = 0

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if self._fixed is not None:
            return [list(self._fixed) for _ in texts]
        return await super().embed(texts)

    async def embed_one(self, text: str) -> list[float]:
        self.embed_one_calls += 1
        if self._fixed is not None:
            return list(self._fixed)
        return await super().embed_one(text)


class _RecordingLLM:
    def __init__(self, handler: Callable[[LLMRequest], LLMResponse]) -> None:
        self._handler = handler
        self.requests: list[LLMRequest] = []

    @property
    def provider(self) -> str:
        return "openai-compatible"

    async def complete(self, req: LLMRequest) -> LLMResponse:
        self.requests.append(req)
        return self._handler(req)


class TestGoldenQaAndLeadMemory:
    @pytest.mark.asyncio
    async def test_zero_vector_queries_when_golden_qa_count_is_zero(
        self,
        db: Database,
        fake_kv: FakeKVStore,
    ) -> None:
        clear_golden_qa_count_cache(db)
        vec = _SpyVectorStore(db)
        emb = _CountingEmbedding([0.5, 0.5, 0.5])
        llm = _RecordingLLM(
            lambda _req: LLMResponse(
                content="Dạ Local MCP Pro hỗ trợ đầy đủ tính năng cho nhóm ạ.",
                usage=LLMUsage(input_tokens=100, cached_input_tokens=0, output_tokens=25),
                finish_reason="stop",
                provider="openai-compatible",
                model="test-model",
            )
        )
        deps = SupportAgentDeps(
            db=db,
            kv=fake_kv,
            vector_store=vec,
            embeddings=emb,
            llm=llm,
            primary_model="test-model",
            escalation_model="test-model",
            config=make_test_config(),
        )

        await run_support_agent(
            SupportAgentInput(
                query="Giá bản Pro hơi cao so với ngân sách bên mình",
                lang="vi",
            ),
            deps,
        )

        assert GOLDEN_QA_VECTOR_NAMESPACE not in vec.queried_namespaces
        user_prompt = llm.requests[0].messages[-1].content
        assert "<golden_examples>" not in user_prompt

    @pytest.mark.asyncio
    async def test_golden_qa_lifecycle_reuses_query_vector_and_injects_examples(
        self,
        db: Database,
        fake_kv: FakeKVStore,
    ) -> None:
        clear_golden_qa_count_cache(db)
        vec = _SpyVectorStore(db)
        emb = _CountingEmbedding([0.25, 0.75, 0.5])

        record, count = await create_golden_qa(
            db,
            vec,
            emb,
            lang="vi",
            tag="objection",
            question_text="Bản Pro có vẻ hơi đắt so với công cụ khác?",
            answer_text=(
                "Dạ em hiểu băn khoăn về chi phí ạ. Bản Pro mua 1 lần dùng vĩnh viễn "
                "và chạy hoàn toàn offline nên không tốn phí thuê bao hàng tháng."
            ),
        )

        assert count == 1
        meta_row = await db.fetchone(
            "SELECT value FROM kb_meta WHERE key = ?",
            (GOLDEN_QA_COUNT_META_KEY,),
        )
        assert meta_row is not None and meta_row["value"] == "1"
        assert (GOLDEN_QA_VECTOR_NAMESPACE, f"golden:{record.id}") in vec.upserted_ids

        # Reset embed counter to verify runtime reuses query_vector without extra embed_one calls
        emb.embed_one_calls = 0

        llm = _RecordingLLM(
            lambda _req: LLMResponse(
                content="Dạ em hiểu băn khoăn về chi phí ạ...",
                usage=LLMUsage(input_tokens=120, cached_input_tokens=0, output_tokens=30),
                finish_reason="stop",
                provider="openai-compatible",
                model="test-model",
            )
        )

        bg_tasks: list[Coroutine[Any, Any, Any]] = []
        deps = SupportAgentDeps(
            db=db,
            kv=fake_kv,
            vector_store=vec,
            embeddings=emb,
            llm=llm,
            primary_model="test-model",
            escalation_model="test-model",
            config=make_test_config(),
            wait_until=lambda coro: bg_tasks.append(coro),
        )

        await run_support_agent(
            SupportAgentInput(
                query="Gói Pro sao giá hơi cao vậy bạn?",
                lang="vi",
            ),
            deps,
        )
        if bg_tasks:
            await asyncio.gather(*bg_tasks)

        assert GOLDEN_QA_VECTOR_NAMESPACE in vec.queried_namespaces
        # query_vector computed once in L1/L2 and reused by golden_qa
        assert emb.embed_one_calls == 1

        user_prompt = llm.requests[0].messages[-1].content
        assert "<golden_examples>" in user_prompt
        assert "mua 1 lần dùng vĩnh viễn" in user_prompt

        # Update & disable -> count drops to 0 and deletes vector
        _, disabled_count = await update_golden_qa(
            db,
            vec,
            emb,
            record.id,
            enabled=False,
        )
        assert disabled_count == 0
        assert (GOLDEN_QA_VECTOR_NAMESPACE, f"golden:{record.id}") in vec.deleted_ids

        # Re-enable then delete
        _, reenabled_count = await update_golden_qa(
            db,
            vec,
            emb,
            record.id,
            enabled=True,
        )
        assert reenabled_count == 1
        assert len(await list_golden_qa(db)) == 1

        deleted, final_count = await delete_golden_qa(db, vec, record.id)
        assert deleted is True
        assert final_count == 0

    @pytest.mark.asyncio
    async def test_lead_memory_persists_on_turn_1_and_injects_customer_memory_on_turn_2(
        self,
        db: Database,
        fake_kv: FakeKVStore,
    ) -> None:
        clear_golden_qa_count_cache(db)
        session_id = "sess-lead-mem-01"
        await db.execute(
            """INSERT INTO conversations
                 (session_id, lang, created_at, updated_at)
               VALUES (?, 'vi', '2026-12-22T00:00:00Z', '2026-12-22T00:00:00Z')""",
            (session_id,),
        )

        vec = _SpyVectorStore(db)
        emb = _CountingEmbedding([0.1, 0.2, 0.3])
        llm = _RecordingLLM(
            lambda _req: LLMResponse(
                content="Dạ bên em có hỗ trợ xuất hóa đơn VAT cho Local MCP Pro và gói Team ạ.",
                usage=LLMUsage(input_tokens=100, cached_input_tokens=0, output_tokens=30),
                finish_reason="stop",
                provider="openai-compatible",
                model="test-model",
            )
        )

        bg_tasks: list[Coroutine[Any, Any, Any]] = []
        deps = SupportAgentDeps(
            db=db,
            kv=fake_kv,
            vector_store=vec,
            embeddings=emb,
            llm=llm,
            primary_model="test-model",
            escalation_model="test-model",
            config=make_test_config(),
            wait_until=lambda coro: bg_tasks.append(coro),
        )

        # Turn 1: User shares name + team size + VAT requirement
        res1 = await run_support_agent(
            SupportAgentInput(
                query=(
                    "Mình tên Minh, team 15 người đang tìm hiểu Local MCP Pro "
                    "và cần xuất hóa đơn VAT."
                ),
                lang="vi",
                session_id=session_id,
            ),
            deps,
        )
        assert res1.lead_memory_hook is not None
        if bg_tasks:
            await asyncio.gather(*bg_tasks)
            bg_tasks.clear()

        saved_state = await get_lead_state(db, session_id)
        assert saved_state is not None
        assert saved_state.customer_name == "Minh"
        assert saved_state.company_size is not None and "15" in saved_state.company_size
        assert "Cần xuất hóa đơn VAT" in saved_state.needs
        assert "Local MCP Pro" in saved_state.products_discussed

        # Turn 2: Follow-up question without repeating team size/VAT -> must inject <customer_memory>
        await run_support_agent(
            SupportAgentInput(
                query="Vậy giá thế nào bạn?",
                lang="vi",
                session_id=session_id,
                history=[
                    ChatHistoryMessage(
                        role="user",
                        content=(
                            "Mình tên Minh, team 15 người đang tìm hiểu Local MCP Pro "
                            "và cần xuất hóa đơn VAT."
                        ),
                    ),
                    ChatHistoryMessage(
                        role="assistant",
                        content=(
                            "Dạ bên em có hỗ trợ xuất hóa đơn VAT cho Local MCP Pro và gói Team ạ."
                        ),
                    ),
                ],
            ),
            deps,
        )
        if bg_tasks:
            await asyncio.gather(*bg_tasks)
            bg_tasks.clear()

        turn2_prompt = llm.requests[1].messages[-1].content
        assert "<customer_memory>" in turn2_prompt
        assert "15" in turn2_prompt
        assert "VAT" in turn2_prompt

        # Unit-verify extract_lead_signals + merge_lead_state + format_customer_memory
        merged = merge_lead_state(
            saved_state,
            extract_lead_signals("Giá hơi đắt so với Cursor, để mình hỏi sếp đã"),
            "objection",
        )
        assert len(merged.objections) >= 2
        formatted = format_customer_memory(merged, "vi")
        assert "Quan ngại về giá" in formatted


class TestAdminGoldenQaHttpRoutes:
    @pytest.mark.asyncio
    async def test_golden_qa_http_crud_and_auth(
        self,
        db: Database,
        fake_embeddings: FakeEmbeddingAdapter,
        vector_store: SQLiteNumpyVectorStore,
    ) -> None:
        import httpx

        from app.main import create_app
        from tests.conftest import FakeKVStore, make_test_config

        clear_golden_qa_count_cache(db)
        cfg = make_test_config(ADMIN_API_KEY="phase5-admin-secret")
        app = create_app(
            config=cfg,
            db=db,
            kv=FakeKVStore(),
            vector_store=vector_store,
            embeddings=fake_embeddings,
            enable_scheduler=False,
        )
        headers = {"Authorization": "Bearer phase5-admin-secret"}
        transport = httpx.ASGITransport(app=app)

        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 401 without Bearer token
            assert (await client.get("/api/admin/golden-qa")).status_code == 401
            assert (await client.post("/api/admin/golden-qa", json={})).status_code == 401
            assert (await client.put("/api/admin/golden-qa/id1", json={})).status_code == 401
            assert (await client.delete("/api/admin/golden-qa/id1")).status_code == 401

            # Initial GET empty
            list_res = await client.get("/api/admin/golden-qa", headers=headers)
            assert list_res.status_code == 200
            assert list_res.json()["count"] == 0
            assert list_res.json()["items"] == []

            # POST create -> 201
            create_res = await client.post(
                "/api/admin/golden-qa",
                headers=headers,
                json={
                    "lang": "vi",
                    "tag": "objection",
                    "questionText": "Giá Pro sao đắt thế?",
                    "answerText": "Dạ bản Pro chỉ 20.000đ/tháng/máy và anh có thể dùng Free trước ạ.",
                },
            )
            assert create_res.status_code == 201
            created = create_res.json()
            assert created["ok"] is True
            assert created["count"] == 1
            qa_id = created["record"]["id"]

            # PUT update -> 200
            upd_res = await client.put(
                f"/api/admin/golden-qa/{qa_id}",
                headers=headers,
                json={"tag": "pricing", "enabled": False},
            )
            assert upd_res.status_code == 200
            assert upd_res.json()["record"]["tag"] == "pricing"
            assert upd_res.json()["record"]["enabled"] is False
            assert upd_res.json()["count"] == 0

            # GET with all=1 returns disabled item
            all_res = await client.get("/api/admin/golden-qa?all=1", headers=headers)
            assert all_res.status_code == 200
            assert len(all_res.json()["items"]) == 1

            # PUT/DELETE missing id -> 404
            assert (
                await client.put(
                    "/api/admin/golden-qa/nonexistent-id",
                    headers=headers,
                    json={"tag": "general"},
                )
            ).status_code == 404
            assert (
                await client.delete("/api/admin/golden-qa/nonexistent-id", headers=headers)
            ).status_code == 404

            # DELETE existing -> 200
            del_res = await client.delete(f"/api/admin/golden-qa/{qa_id}", headers=headers)
            assert del_res.status_code == 200
            assert del_res.json()["deleted"] is True
            assert del_res.json()["count"] == 0
