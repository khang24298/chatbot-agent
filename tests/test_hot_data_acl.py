"""Authorization tests for Hot-Data policy_id enforcement across store, resolver, tools, and HTTP routes."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest

from app.hot_data.resolver import get_bypass_hot_data_keywords, resolve_hot_data_for_turn
from app.hot_data.store import (
    clear_hot_data_isolate_cache,
    get_hot_data_source,
    upsert_hot_data_source,
)
from app.hot_data.types import UpsertHotDataSourceInput
from app.identity.principal import Principal
from app.main import create_app
from app.storage.db import Database
from app.storage.vector_store import SQLiteNumpyVectorStore
from app.tools.get_hot_data import GetHotDataArgs, execute_get_hot_data
from tests.conftest import FakeEmbeddingAdapter, FakeKVStore, make_retrieved_chunk, make_test_config

NOW = datetime(2026, 12, 28, 8, 0, 0, tzinfo=UTC)


async def _seed_kb(db: Database, kb_id: str, name: str = "VIP KB") -> None:
    iso = NOW.isoformat().replace("+00:00", "Z")
    await db.execute(
        """INSERT OR IGNORE INTO knowledge_bases (id, name, description, created_at, updated_at)
           VALUES (?, ?, '', ?, ?)""",
        (kb_id, name, iso, iso),
        commit=True,
    )


async def _seed_mixed_hot_data(db: Database, kv: FakeKVStore) -> None:
    await _seed_kb(db, "vip", "VIP Docs")
    await _seed_kb(db, "staff", "Staff Docs")

    # Public sources
    await upsert_hot_data_source(
        db=db,
        kv=kv,
        source_id="pub-always",
        data=UpsertHotDataSourceInput(
            name="Public Promo",
            inputMode="file",
            injectMode="always",
            tags=["promo"],
            priority=10,
            inlineContent="PUBLIC_PROMO_BANNER: 10% off.",
        ),
        now=NOW,
    )
    await upsert_hot_data_source(
        db=db,
        kv=kv,
        source_id="pub-keyword",
        data=UpsertHotDataSourceInput(
            name="Public Pricing",
            inputMode="file",
            injectMode="keyword",
            triggerKeywords=["pricing", "bảng giá"],
            cachePolicy="bypass",
            tags=["pricing"],
            priority=20,
            inlineContent="PUBLIC_PRICE: 199k VND.",
        ),
        now=NOW,
    )
    await upsert_hot_data_source(
        db=db,
        kv=kv,
        source_id="pub-ondemand",
        data=UpsertHotDataSourceInput(
            name="Public Hours",
            inputMode="file",
            injectMode="on-demand",
            tags=["hours"],
            priority=30,
            inlineContent="PUBLIC_HOURS: 08:00-22:00.",
        ),
        now=NOW,
    )

    # VIP sources (always, keyword+bypass, kb_ref target, on-demand catalog)
    await upsert_hot_data_source(
        db=db,
        kv=kv,
        source_id="vip-always",
        data=UpsertHotDataSourceInput(
            name="VIP Secret Banner",
            policyId="vip",
            inputMode="file",
            injectMode="always",
            tags=["vip-promo"],
            priority=5,
            inlineContent="VIP_CANARY_ALWAYS: 50% secret discount.",
        ),
        now=NOW,
    )
    await upsert_hot_data_source(
        db=db,
        kv=kv,
        source_id="vip-keyword",
        data=UpsertHotDataSourceInput(
            name="VIP Wholesale Pricing",
            policyId="vip",
            inputMode="file",
            injectMode="keyword",
            triggerKeywords=["pricing", "vip-rate"],
            cachePolicy="bypass",
            tags=["vip-pricing"],
            priority=15,
            inlineContent="VIP_CANARY_KEYWORD: 99k VND wholesale.",
        ),
        now=NOW,
    )
    await upsert_hot_data_source(
        db=db,
        kv=kv,
        source_id="vip-kbref",
        data=UpsertHotDataSourceInput(
            name="VIP Playbook",
            policyId="vip",
            inputMode="file",
            injectMode="on-demand",
            tags=["vip-tag"],
            priority=25,
            inlineContent="VIP_CANARY_KBREF: dedicated hotline 0900-VIP.",
        ),
        now=NOW,
    )
    await upsert_hot_data_source(
        db=db,
        kv=kv,
        source_id="vip-catalog",
        data=UpsertHotDataSourceInput(
            name="VIP Account Manager",
            policyId="vip",
            inputMode="file",
            injectMode="on-demand",
            tags=["vip-am"],
            priority=35,
            inlineContent="VIP_CANARY_CATALOG: manager@vip.example.",
        ),
        now=NOW,
    )


class TestHotDataPolicyStoreAndRoutes:
    @pytest.mark.asyncio
    async def test_default_policy_is_public_and_policy_change_bumps_hot_version(
        self,
        db: Database,
        fake_kv: FakeKVStore,
    ) -> None:
        clear_hot_data_isolate_cache()
        await _seed_kb(db, "vip", "VIP Docs")

        src, v1 = await upsert_hot_data_source(
            db=db,
            kv=fake_kv,
            source_id="promo-1",
            data=UpsertHotDataSourceInput(
                name="Promo 1",
                inputMode="file",
                inlineContent="Some hot data",
            ),
            now=NOW,
        )
        assert src.policy_id == "public"
        assert src.to_api_dict()["policyId"] == "public"
        assert src.to_summary_dict()["policyId"] == "public"

        # Changing policy_id must bump hot_version so caches are invalidated.
        updated, v2 = await upsert_hot_data_source(
            db=db,
            kv=fake_kv,
            source_id="promo-1",
            data=UpsertHotDataSourceInput(
                name="Promo 1",
                policyId="vip",
                inputMode="file",
                inlineContent="Some hot data",
            ),
            now=NOW,
        )
        assert updated.policy_id == "vip"
        assert v2 != v1

        reloaded = await get_hot_data_source(db, "promo-1")
        assert reloaded is not None
        assert reloaded.policy_id == "vip"

    @pytest.mark.asyncio
    async def test_unknown_policy_id_rejected_in_store_and_http_route(
        self,
        db: Database,
        fake_kv: FakeKVStore,
    ) -> None:
        clear_hot_data_isolate_cache()
        with pytest.raises(ValueError, match="Unknown policyId"):
            await upsert_hot_data_source(
                db=db,
                kv=fake_kv,
                source_id="bad-policy",
                data=UpsertHotDataSourceInput(
                    name="Bad Policy",
                    policyId="does-not-exist",
                    inputMode="file",
                    inlineContent="x",
                ),
                now=NOW,
            )

        await _seed_kb(db, "vip", "VIP Docs")
        cfg = make_test_config(ADMIN_API_KEY="admin-acl-secret")
        app = create_app(
            config=cfg,
            db=db,
            kv=fake_kv,
            vector_store=SQLiteNumpyVectorStore(db),
            embeddings=FakeEmbeddingAdapter(),
            now=lambda: NOW,
            enable_scheduler=False,
        )
        hdr = {"Authorization": "Bearer admin-acl-secret"}

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            # Unknown policyId -> 400
            r_bad = await client.put(
                "/api/admin/hot-data/unknown-pol",
                headers=hdr,
                json={
                    "name": "Unknown Policy",
                    "policyId": "nonexistent-kb",
                    "inputMode": "file",
                    "inlineContent": "secret",
                },
            )
            assert r_bad.status_code == 400

            # Default policyId -> "public"
            r_pub = await client.put(
                "/api/admin/hot-data/default-pol",
                headers=hdr,
                json={
                    "name": "Default Policy",
                    "inputMode": "file",
                    "inlineContent": "hello",
                },
            )
            assert r_pub.status_code == 200
            assert r_pub.json()["source"]["policyId"] == "public"

            # Explicit valid policyId -> "vip"
            r_vip = await client.put(
                "/api/admin/hot-data/vip-pol",
                headers=hdr,
                json={
                    "name": "VIP Policy",
                    "policyId": "vip",
                    "inputMode": "file",
                    "inlineContent": "vip hello",
                },
            )
            assert r_vip.status_code == 200
            assert r_vip.json()["source"]["policyId"] == "vip"

            # GET /api/admin/hot-data returns policyId on every summary
            r_list = await client.get("/api/admin/hot-data", headers=hdr)
            assert r_list.status_code == 200
            by_id = {s["id"]: s["policyId"] for s in r_list.json()["sources"]}
            assert by_id == {"default-pol": "public", "vip-pol": "vip"}

            # GET /api/admin/hot-data/{id} returns policyId
            r_get = await client.get("/api/admin/hot-data/vip-pol", headers=hdr)
            assert r_get.status_code == 200
            assert r_get.json()["policyId"] == "vip"
            assert r_get.json()["source"]["policyId"] == "vip"


class TestHotDataResolverACL:
    @pytest.mark.asyncio
    async def test_resolve_hot_data_for_turn_enforces_principal_across_all_modes(
        self,
        db: Database,
        fake_kv: FakeKVStore,
    ) -> None:
        clear_hot_data_isolate_cache()
        await _seed_mixed_hot_data(db, fake_kv)

        # RAG chunk contains a {{hot:vip-tag}} marker that tries to pull a VIP source
        rag_chunks = [
            make_retrieved_chunk(content="Details in {{hot:vip-tag}} and {{hot:vip-kbref}}.")
        ]

        guest = Principal(subject="visitor:1", policy_ids=frozenset({"public"}), role_id="guest")
        vip = Principal(
            subject="zalo:u-vip", policy_ids=frozenset({"public", "vip"}), role_id="vip"
        )
        nobody = Principal(subject="visitor:0", policy_ids=frozenset(), role_id="restricted")

        # 1. Guest: must NEVER see any VIP source (always, keyword, kb_ref, or catalog)
        guest_ctx = await resolve_hot_data_for_turn(
            db=db,
            query="pricing vip-rate",
            lang="vi",
            rag_chunks=rag_chunks,
            principal=guest,
        )
        guest_item_ids = {item.id for item in guest_ctx.items}
        guest_catalog_ids = {entry.id for entry in guest_ctx.catalog}
        assert guest_item_ids == {"pub-always", "pub-keyword"}
        assert guest_catalog_ids == {"pub-ondemand"}
        for item in guest_ctx.items:
            assert "VIP_CANARY" not in item.content

        # 2. VIP: sees both public and VIP sources (always, keyword, kb_ref, catalog)
        vip_ctx = await resolve_hot_data_for_turn(
            db=db,
            query="pricing vip-rate",
            lang="vi",
            rag_chunks=rag_chunks,
            principal=vip,
        )
        vip_item_ids = {item.id for item in vip_ctx.items}
        vip_catalog_ids = {entry.id for entry in vip_ctx.catalog}
        assert vip_item_ids == {
            "pub-always",
            "pub-keyword",
            "vip-always",
            "vip-keyword",
            "vip-kbref",
        }
        assert vip_catalog_ids == {"pub-ondemand", "vip-catalog"}

        # 3. Empty policy_ids: returns completely empty context
        nobody_ctx = await resolve_hot_data_for_turn(
            db=db,
            query="pricing vip-rate",
            lang="vi",
            rag_chunks=rag_chunks,
            principal=nobody,
        )
        assert nobody_ctx.items == []
        assert nobody_ctx.catalog == []
        assert nobody_ctx.total_chars == 0

        # 4. Backward compatibility: principal=None preserves unfiltered behavior
        unfiltered_ctx = await resolve_hot_data_for_turn(
            db=db,
            query="pricing vip-rate",
            lang="vi",
            rag_chunks=rag_chunks,
        )
        assert "vip-always" in {item.id for item in unfiltered_ctx.items}

    @pytest.mark.asyncio
    async def test_get_bypass_hot_data_keywords_filters_by_principal(
        self,
        db: Database,
        fake_kv: FakeKVStore,
    ) -> None:
        clear_hot_data_isolate_cache()
        await _seed_mixed_hot_data(db, fake_kv)

        guest = Principal(subject="visitor:1", policy_ids=frozenset({"public"}))
        vip = Principal(subject="zalo:u-vip", policy_ids=frozenset({"public", "vip"}))
        nobody = Principal(subject="visitor:0", policy_ids=frozenset())

        guest_kws = await get_bypass_hot_data_keywords(db, lang="vi", principal=guest)
        assert "pricing" in guest_kws
        assert "bảng giá" in guest_kws
        assert "vip-rate" not in guest_kws

        vip_kws = await get_bypass_hot_data_keywords(db, lang="vi", principal=vip)
        assert "vip-rate" in vip_kws
        assert "bảng giá" in vip_kws

        nobody_kws = await get_bypass_hot_data_keywords(db, lang="vi", principal=nobody)
        assert nobody_kws == []

        # Backward compatibility when principal is omitted
        all_kws = await get_bypass_hot_data_keywords(db, lang="vi")
        assert "vip-rate" in all_kws


class TestGetHotDataToolACL:
    @pytest.mark.asyncio
    async def test_execute_get_hot_data_filters_items_and_available_tags(
        self,
        db: Database,
        fake_kv: FakeKVStore,
    ) -> None:
        clear_hot_data_isolate_cache()
        await _seed_mixed_hot_data(db, fake_kv)

        guest = Principal(subject="visitor:1", policy_ids=frozenset({"public"}))
        vip = Principal(subject="zalo:u-vip", policy_ids=frozenset({"public", "vip"}))
        nobody = Principal(subject="visitor:0", policy_ids=frozenset())

        # Guest listing all: no VIP items, no VIP tags in availableTags
        guest_all = await execute_get_hot_data(db, GetHotDataArgs(), principal=guest)
        assert {it["id"] for it in guest_all["items"]} == {
            "pub-always",
            "pub-keyword",
            "pub-ondemand",
        }
        assert set(guest_all["availableTags"]) == {"hours", "pricing", "promo"}

        # Guest trying to fetch forbidden source directly by id, tag, or query
        by_id = await execute_get_hot_data(db, GetHotDataArgs(id="vip-always"), principal=guest)
        assert by_id["items"] == []
        assert "vip-promo" not in by_id["availableTags"]

        by_tag = await execute_get_hot_data(db, GetHotDataArgs(tag="vip-tag"), principal=guest)
        assert by_tag["items"] == []
        assert "vip-tag" not in by_tag["availableTags"]

        by_query = await execute_get_hot_data(
            db, GetHotDataArgs(query="VIP_CANARY"), principal=guest
        )
        assert by_query["items"] == []
        assert "vip-am" not in by_query["availableTags"]

        # VIP can access VIP sources and sees VIP tags
        vip_by_id = await execute_get_hot_data(db, GetHotDataArgs(id="vip-always"), principal=vip)
        assert len(vip_by_id["items"]) == 1
        assert vip_by_id["items"][0]["id"] == "vip-always"
        assert "vip-promo" in vip_by_id["availableTags"]

        # Empty policy_ids sees nothing and no availableTags
        nobody_res = await execute_get_hot_data(db, GetHotDataArgs(), principal=nobody)
        assert nobody_res["items"] == []
        assert nobody_res["availableTags"] == []

        # Backward compatibility when principal=None
        unfiltered = await execute_get_hot_data(db, GetHotDataArgs(id="vip-always"))
        assert len(unfiltered["items"]) == 1
        assert unfiltered["items"][0]["id"] == "vip-always"
