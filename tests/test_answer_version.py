"""Answer cache version: every input that shapes an answer must change it."""

from __future__ import annotations

import re

import pytest

from app.cache import answer_version
from app.cache.answer_version import resolve_answer_cache_version
from app.cache.exact_cache import (
    EXACT_CACHE_KV_NAMESPACE,
    KV_KB_VERSION_KEY,
    get_exact_cache,
    put_exact_cache,
)
from app.hot_data.types import KV_HOT_VERSION_KEY
from app.identity import Principal, public_visitor
from app.persona.store import build_default_persona, save_agent_persona
from app.storage.db import Database
from tests.conftest import FakeKVStore


async def test_changes_with_kb_hot_data_persona_and_revision(
    db: Database, fake_kv: FakeKVStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = [await resolve_answer_cache_version(fake_kv, db)]
    assert await resolve_answer_cache_version(fake_kv, db) == seen[0]

    await fake_kv.put(EXACT_CACHE_KV_NAMESPACE, KV_KB_VERSION_KEY, "kb1")
    seen.append(await resolve_answer_cache_version(fake_kv, db))
    await fake_kv.put(EXACT_CACHE_KV_NAMESPACE, KV_HOT_VERSION_KEY, "h123")
    seen.append(await resolve_answer_cache_version(fake_kv, db))

    persona = build_default_persona().model_dump(by_alias=True, exclude={"version"})
    await save_agent_persona(db, {**persona, "businessContext": "Có xuất hóa đơn VAT."})
    seen.append(await resolve_answer_cache_version(fake_kv, db))
    monkeypatch.setattr(answer_version, "ANSWER_REVISION", "next")
    seen.append(await resolve_answer_cache_version(fake_kv, db))

    assert len(set(seen)) == 5
    assert all(re.fullmatch(r"[A-Za-z0-9._:-]+", v) for v in seen)


async def test_persona_change_makes_a_cached_answer_miss(
    db: Database, fake_kv: FakeKVStore
) -> None:
    old = await resolve_answer_cache_version(fake_kv, db)
    query = "Có xuất hóa đơn VAT không?"
    await put_exact_cache(fake_kv, kb_version=old, lang="vi", query=query, answer="Chưa có ạ.")
    assert await get_exact_cache(fake_kv, kb_version=old, lang="vi", query=query) is not None

    persona = build_default_persona().model_dump(by_alias=True, exclude={"version"})
    await save_agent_persona(db, {**persona, "businessContext": "Có xuất hóa đơn VAT."})
    new = await resolve_answer_cache_version(fake_kv, db)
    assert await get_exact_cache(fake_kv, kb_version=new, lang="vi", query=query) is None


async def test_survives_persona_failure_and_unsafe_versions(
    db: Database, fake_kv: FakeKVStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _boom(_db: Database) -> None:
        raise RuntimeError("no persona")

    monkeypatch.setattr(answer_version, "get_agent_persona", _boom)
    await fake_kv.put(EXACT_CACHE_KV_NAMESPACE, KV_KB_VERSION_KEY, "v 1/é")
    assert (
        await resolve_answer_cache_version(fake_kv, db)
        == f"v_1__:punknown:r3:a{public_visitor().cache_scope}"
    )


async def test_people_with_different_access_never_share_answers(
    db: Database, fake_kv: FakeKVStore
) -> None:
    staff = Principal(subject="staff:1", policy_ids=frozenset({"public", "internal"}))
    public = await resolve_answer_cache_version(fake_kv, db, public_visitor("a"))
    assert public == await resolve_answer_cache_version(fake_kv, db, public_visitor("b"))
    assert public != await resolve_answer_cache_version(fake_kv, db, staff)
