"""1-to-1 port of Secret Vault crypto & store tests from local-mcp-support-agent/test/secret-vault.test.ts."""

from __future__ import annotations

from dataclasses import replace

import pytest
from cryptography.exceptions import InvalidTag

from app.llm.secret_vault import (
    LLM_API_KEYS_VAULT_META_KEY,
    clear_vault_cache,
    decrypt_secret_value,
    delete_vault_api_key,
    encrypt_secret_value,
    list_api_key_statuses,
    load_vault_key_map,
    mask_secret_preview,
    resolve_effective_api_keys,
    upsert_vault_api_key,
)
from app.storage.db import Database
from tests.conftest import FakeKVStore, make_test_config


@pytest.fixture(autouse=True)
def _reset_vault_cache() -> None:
    clear_vault_cache()


class TestSecretVaultCryptoPrimitives:
    def test_encrypts_and_decrypts_with_aes_256_gcm_and_unique_random_ivs(self) -> None:
        secret = "sk-proj-super-secret-value-987654"
        master = "master-secret-key-xyz"
        e1 = encrypt_secret_value(secret, master)
        e2 = encrypt_secret_value(secret, master)

        assert e1.iv != e2.iv
        assert e1.ct != e2.ct
        assert secret not in e1.ct
        assert e1.masked_preview == "sk-p...7654"

        assert decrypt_secret_value(e1, master) == secret
        assert decrypt_secret_value(e2, master) == secret

    def test_rejects_decryption_with_wrong_master_secret_or_tampered_ciphertext(self) -> None:
        entry = encrypt_secret_value("sk-live-secret-123456", "master-a")
        with pytest.raises(InvalidTag):
            decrypt_secret_value(entry, "master-b")

        tampered = replace(
            entry, ct=entry.ct[:-2] + ("AA" if not entry.ct.endswith("AA") else "BB")
        )
        with pytest.raises(InvalidTag):
            decrypt_secret_value(tampered, "master-a")

    def test_masks_short_and_long_secrets_safely(self) -> None:
        assert mask_secret_preview("sk-proj-1234567890") == "sk-p...7890"
        assert mask_secret_preview("abcd1234") == "ab...34"
        assert mask_secret_preview("12345") == "••••"


class TestSecretVaultStoreAndPrecedence:
    async def test_stores_encrypted_in_kb_meta_without_plaintext_and_supports_vault_over_env(
        self, db: Database
    ) -> None:
        config = make_test_config(LLM_API_KEY="nvapi-env-secret-123456")

        # Override existing env key LLM_API_KEY
        override_secret = "nvapi-vault-override-999999"
        status = await upsert_vault_api_key(db, config, "LLM_API_KEY", override_secret)
        assert status.source == "vault+env"
        assert status.configured is True
        assert status.masked_preview == "nvap...9999"

        # Raw SQLite kb_meta row must never contain plaintext
        raw_row = await db.fetchone(
            "SELECT value FROM kb_meta WHERE key = ?",
            (LLM_API_KEYS_VAULT_META_KEY,),
        )
        assert raw_row is not None
        assert override_secret not in str(raw_row["value"])

        # Add custom key CUSTOM_PROVIDER_API_KEY
        custom_secret = "sk-custom-v1-secret-5555"
        custom_status = await upsert_vault_api_key(
            db, config, "CUSTOM_PROVIDER_API_KEY", custom_secret
        )
        assert custom_status.source == "vault"
        assert custom_status.builtin is False

        vault_map = await load_vault_key_map(db, config, bypass_cache=True)
        assert vault_map["LLM_API_KEY"] == override_secret
        assert vault_map["CUSTOM_PROVIDER_API_KEY"] == custom_secret

        # Precedence check: vault > env
        effective = await resolve_effective_api_keys(db, config, bypass_cache=True)
        assert effective["LLM_API_KEY"] == override_secret
        assert effective["CUSTOM_PROVIDER_API_KEY"] == custom_secret

        # Delete override -> falls back to env
        del_res = await delete_vault_api_key(db, config, "LLM_API_KEY")
        assert del_res.deleted is True
        assert del_res.status.source == "env"
        assert del_res.status.configured is True

        effective_after = await resolve_effective_api_keys(db, config, bypass_cache=True)
        assert effective_after["LLM_API_KEY"] == "nvapi-env-secret-123456"
        assert effective_after["CUSTOM_PROVIDER_API_KEY"] == custom_secret

        statuses = await list_api_key_statuses(db, config)
        llm_entry = next(k for k in statuses if k.name == "LLM_API_KEY")
        custom_entry = next(k for k in statuses if k.name == "CUSTOM_PROVIDER_API_KEY")
        assert llm_entry.source == "env"
        assert custom_entry.source == "vault"

    async def test_fails_closed_when_no_master_secret_is_configured(self, db: Database) -> None:
        config = make_test_config(
            ADMIN_API_KEY=None,
            SESSION_HMAC_SECRET=None,
            SECRETS_ENCRYPTION_KEY=None,
        )
        with pytest.raises(ValueError, match="master secret"):
            await upsert_vault_api_key(db, config, "OPENAI_API_KEY", "sk-test-1234567890")

    async def test_rejects_invalid_key_name(self, db: Database) -> None:
        config = make_test_config()
        with pytest.raises(ValueError, match="API key name"):
            await upsert_vault_api_key(db, config, "bad-name", "sk-123456789012")


class TestSecretVaultRoutesAndRouterIntegration:
    """HTTP /api/admin/keys CRUD, live probe & FallbackLLMRouter Vault integration."""

    @pytest.mark.asyncio
    async def test_admin_keys_crud_live_probe_and_fallback_router_resolution(
        self,
        db: Database,
        fake_kv: FakeKVStore,
    ) -> None:
        import httpx

        from app.llm.fallback_router import FallbackLLMRouter
        from app.llm.routing_store import clear_isolate_routing_cache, save_routing_config
        from app.llm.routing_types import ModelRouteConfig, ModelRoutingConfigInput
        from app.llm.types import LLMMessage, LLMRequest
        from app.main import create_app
        from app.storage.vector_store import SQLiteNumpyVectorStore
        from tests.conftest import FakeEmbeddingAdapter

        clear_isolate_routing_cache()
        captured_auth_headers: list[str] = []

        def _mock_upstream(request: httpx.Request) -> httpx.Response:
            captured_auth_headers.append(request.headers.get("authorization", ""))
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {"role": "assistant", "content": "OK from vault key"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 4},
                },
            )

        cfg = make_test_config(
            ADMIN_API_KEY="vault-admin-key",
            SECRETS_ENCRYPTION_KEY="vault-master-passphrase",
        )
        admin_hdr = {"Authorization": "Bearer vault-admin-key"}
        custom_secret = "sk-or-v1-live-secret-987654"

        async with httpx.AsyncClient(transport=httpx.MockTransport(_mock_upstream)) as http_client:
            app = create_app(
                config=cfg,
                db=db,
                kv=fake_kv,
                vector_store=SQLiteNumpyVectorStore(db),
                embeddings=FakeEmbeddingAdapter(),
                http_client=http_client,
                enable_scheduler=False,
            )
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client:
                # 1. Unauthorized -> 401
                assert (await client.get("/api/admin/keys")).status_code == 401

                # 2. Bad key name -> 400
                r_bad = await client.put(
                    "/api/admin/keys/bad-name",
                    headers=admin_hdr,
                    json={"value": custom_secret},
                )
                assert r_bad.status_code == 400

                # 3. PUT custom Vault key -> never leaks plaintext
                r_put = await client.put(
                    "/api/admin/keys/OPENROUTER_API_KEY",
                    headers=admin_hdr,
                    json={"value": custom_secret},
                )
                assert r_put.status_code == 200
                assert custom_secret not in r_put.text
                assert r_put.json()["key"]["source"] == "vault"

                # 4. GET /api/admin/keys -> never leaks plaintext
                r_get = await client.get("/api/admin/keys", headers=admin_hdr)
                assert r_get.status_code == 200
                assert custom_secret not in r_get.text

                # 5. Live probe via /api/admin/models/test uses decrypted Vault key
                r_probe = await client.post(
                    "/api/admin/models/test",
                    headers=admin_hdr,
                    json={
                        "mode": "text",
                        "route": {
                            "id": "or-probe",
                            "label": "OpenRouter Probe",
                            "provider": "openai-compatible",
                            "baseUrl": "https://openrouter.ai/api/v1",
                            "model": "openai/gpt-4o-mini",
                            "apiKeyEnv": "OPENROUTER_API_KEY",
                        },
                    },
                )
                assert r_probe.status_code == 200
                assert r_probe.json()["ok"] is True
                assert captured_auth_headers[-1] == f"Bearer {custom_secret}"

                # 6. FallbackLLMRouter.complete() resolves custom Vault key
                await save_routing_config(
                    db,
                    ModelRoutingConfigInput(
                        routes=[
                            ModelRouteConfig(
                                id="or-router",
                                label="OpenRouter",
                                provider="openai-compatible",
                                baseUrl="https://openrouter.ai/api/v1",
                                model="openai/gpt-4o-mini",
                                apiKeyEnv="OPENROUTER_API_KEY",
                                enabled=True,
                                priority=1,
                            )
                        ]
                    ),
                )
                router = FallbackLLMRouter(db=db, config=cfg, http_client=http_client)
                res = await router.complete(
                    LLMRequest(
                        model="auto",
                        messages=[LLMMessage(role="user", content="hi")],
                    )
                )
                assert res.content == "OK from vault key"
                assert captured_auth_headers[-1] == f"Bearer {custom_secret}"

                # 7. DELETE Vault key
                r_del = await client.delete(
                    "/api/admin/keys/OPENROUTER_API_KEY",
                    headers=admin_hdr,
                )
                assert r_del.status_code == 200
                assert r_del.json()["deleted"] is True
