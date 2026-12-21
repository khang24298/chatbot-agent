"""AES-256-GCM Secret Vault stored in SQLite `kb_meta` (parity with src/llm/secret-vault.ts)."""

from __future__ import annotations

import base64
import json
import logging
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.config import AppConfig
from app.llm.routing_types import ALLOWED_API_KEY_ENVS, validate_api_key_name
from app.storage.db import Database

logger = logging.getLogger(__name__)

LLM_API_KEYS_VAULT_META_KEY = "llm_api_keys_vault"
VAULT_ISOLATE_CACHE_TTL_MS = 15_000
VAULT_HKDF_SALT = b"local-mcp-support-agent:vault-salt:v1"
VAULT_HKDF_INFO = b"local-mcp-support-agent:api-keys-vault:v1"
MAX_VAULT_KEYS = 50
MAX_API_KEY_VALUE_LEN = 2048

ApiKeySource = Literal["vault", "env", "vault+env", "missing"]


@dataclass(slots=True)
class EncryptedVaultEntry:
    v: Literal[1]
    iv: str
    ct: str
    masked_preview: str
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "v": self.v,
            "iv": self.iv,
            "ct": self.ct,
            "maskedPreview": self.masked_preview,
            "updatedAt": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EncryptedVaultEntry:
        return cls(
            v=1,
            iv=str(data["iv"]),
            ct=str(data["ct"]),
            masked_preview=str(data.get("maskedPreview", "••••")),
            updated_at=str(data.get("updatedAt", "")),
        )


@dataclass(slots=True)
class ApiKeyStatus:
    name: str
    configured: bool
    source: ApiKeySource
    builtin: bool
    masked_preview: str | None = None
    updated_at: str | None = None

    def to_api_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "name": self.name,
            "configured": self.configured,
            "source": self.source,
            "builtin": self.builtin,
        }
        if self.masked_preview is not None:
            out["maskedPreview"] = self.masked_preview
        if self.updated_at is not None:
            out["updatedAt"] = self.updated_at
        return out


@dataclass(slots=True)
class DeleteVaultKeyResult:
    deleted: bool
    status: ApiKeyStatus


@dataclass(slots=True)
class _CachedVaultMap:
    keys: dict[str, str]
    expires_at_ms: int


_isolate_vault_cache: _CachedVaultMap | None = None


def clear_vault_cache() -> None:
    """Clear the process-local decrypted vault cache."""
    global _isolate_vault_cache
    _isolate_vault_cache = None


def mask_secret_preview(raw_value: str) -> str:
    """Return a non-reversible masked preview of a secret value."""
    v = raw_value.strip()
    if len(v) >= 12:
        return f"{v[:4]}...{v[-4:]}"
    if len(v) >= 6:
        return f"{v[:2]}...{v[-2:]}"
    return "••••"


def resolve_vault_master_secret(config: AppConfig) -> str | None:
    """Resolve vault encryption master secret (prefer SECRETS_ENCRYPTION_KEY)."""
    return config.secrets_encryption_key or config.session_hmac_secret or config.admin_api_key


def _derive_vault_aes_key(master_secret: str) -> bytes:
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=VAULT_HKDF_SALT,
        info=VAULT_HKDF_INFO,
    )
    return hkdf.derive(master_secret.encode("utf-8"))


def encrypt_secret_value(
    plaintext: str,
    master_secret: str,
    now: datetime | None = None,
) -> EncryptedVaultEntry:
    """Encrypt plaintext with AES-256-GCM using a fresh 12-byte random IV."""
    key = _derive_vault_aes_key(master_secret)
    iv = os.urandom(12)
    aesgcm = AESGCM(key)
    ciphertext = aesgcm.encrypt(iv, plaintext.encode("utf-8"), None)
    ts = (now or datetime.now(UTC)).isoformat().replace("+00:00", "Z")
    return EncryptedVaultEntry(
        v=1,
        iv=base64.b64encode(iv).decode("ascii"),
        ct=base64.b64encode(ciphertext).decode("ascii"),
        masked_preview=mask_secret_preview(plaintext),
        updated_at=ts,
    )


def decrypt_secret_value(
    entry: EncryptedVaultEntry,
    master_secret: str,
) -> str:
    """Decrypt an AES-256-GCM EncryptedVaultEntry; raises on wrong key or tampering."""
    key = _derive_vault_aes_key(master_secret)
    iv = base64.b64decode(entry.iv)
    ct = base64.b64decode(entry.ct)
    aesgcm = AESGCM(key)
    plaintext_bytes = aesgcm.decrypt(iv, ct, None)
    return plaintext_bytes.decode("utf-8")


async def _read_raw_vault_payload(db: Database) -> dict[str, EncryptedVaultEntry]:
    try:
        row = await db.fetchone(
            "SELECT value FROM kb_meta WHERE key = ?",
            (LLM_API_KEYS_VAULT_META_KEY,),
        )
        if not row or not row.get("value"):
            return {}
        parsed = json.loads(str(row["value"]))
        if isinstance(parsed, dict) and isinstance(parsed.get("entries"), dict):
            entries: dict[str, EncryptedVaultEntry] = {}
            for name, raw_entry in parsed["entries"].items():
                if isinstance(raw_entry, dict) and "iv" in raw_entry and "ct" in raw_entry:
                    entries[str(name)] = EncryptedVaultEntry.from_dict(raw_entry)
            return entries
    except Exception as exc:  # noqa: BLE001
        logger.warning("secret-vault: failed to read raw vault payload: %s", exc)
    return {}


async def _write_raw_vault_payload(
    db: Database,
    entries: dict[str, EncryptedVaultEntry],
    now: datetime | None = None,
) -> None:
    payload = {
        "version": 1,
        "entries": {name: entry.to_dict() for name, entry in entries.items()},
    }
    ts = (now or datetime.now(UTC)).isoformat().replace("+00:00", "Z")
    await db.execute(
        """
        INSERT INTO kb_meta (key, value, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET
          value = excluded.value,
          updated_at = excluded.updated_at
        """,
        (LLM_API_KEYS_VAULT_META_KEY, json.dumps(payload, ensure_ascii=False), ts),
        commit=True,
    )
    clear_vault_cache()


async def load_vault_key_map(
    db: Database,
    config: AppConfig,
    *,
    bypass_cache: bool = False,
    now: Callable[[], datetime] | None = None,
) -> dict[str, str]:
    """Load and decrypt all stored vault keys (with short 15s process-local cache)."""
    global _isolate_vault_cache
    now_dt = now() if now else datetime.now(UTC)
    now_ms = int(now_dt.timestamp() * 1000)

    if (
        not bypass_cache
        and _isolate_vault_cache is not None
        and _isolate_vault_cache.expires_at_ms > now_ms
    ):
        return dict(_isolate_vault_cache.keys)

    master_secret = resolve_vault_master_secret(config)
    entries = await _read_raw_vault_payload(db)
    keys: dict[str, str] = {}

    if master_secret:
        for name, entry in entries.items():
            try:
                plain = decrypt_secret_value(entry, master_secret).strip()
                if plain:
                    keys[name] = plain
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    'secret-vault: failed to decrypt key "%s" (master secret may have rotated): %s',
                    name,
                    exc,
                )

    _isolate_vault_cache = _CachedVaultMap(
        keys=keys,
        expires_at_ms=now_ms + VAULT_ISOLATE_CACHE_TTL_MS,
    )
    return dict(keys)


async def resolve_effective_api_keys(
    db: Database,
    config: AppConfig,
    *,
    bypass_cache: bool = False,
) -> dict[str, str]:
    """Return merged API keys with precedence: vault > env."""
    effective: dict[str, str] = {}
    for name, val in config.fallback_api_keys.items():
        if val:
            effective[name] = val
    vault_keys = await load_vault_key_map(db, config, bypass_cache=bypass_cache)
    effective.update(vault_keys)
    return effective


async def list_api_key_statuses(
    db: Database,
    config: AppConfig,
) -> list[ApiKeyStatus]:
    """Return masked status of all builtin and custom API keys (never plaintext)."""
    entries = await _read_raw_vault_payload(db)
    builtin_set = set(ALLOWED_API_KEY_ENVS)
    custom_names = sorted(name for name in entries if name not in builtin_set)
    ordered_names = [*ALLOWED_API_KEY_ENVS, *custom_names]

    statuses: list[ApiKeyStatus] = []
    for name in ordered_names:
        env_val = config.fallback_api_keys.get(name)
        has_env = bool(env_val)
        vault_entry = entries.get(name)
        has_vault = vault_entry is not None
        if has_vault and has_env:
            source: ApiKeySource = "vault+env"
        elif has_vault:
            source = "vault"
        elif has_env:
            source = "env"
        else:
            source = "missing"

        masked = (
            vault_entry.masked_preview
            if vault_entry is not None
            else (mask_secret_preview(env_val) if env_val else None)
        )
        statuses.append(
            ApiKeyStatus(
                name=name,
                configured=has_vault or has_env,
                source=source,
                builtin=name in builtin_set,
                masked_preview=masked,
                updated_at=vault_entry.updated_at if vault_entry is not None else None,
            )
        )
    return statuses


async def upsert_vault_api_key(
    db: Database,
    config: AppConfig,
    raw_name: str,
    raw_value: str,
    now: datetime | None = None,
) -> ApiKeyStatus:
    """Encrypt and save an API key in `kb_meta`; fails closed without master secret."""
    name = validate_api_key_name(raw_name)
    value = raw_value.strip()
    if not value:
        raise ValueError("API key value is required")
    if len(value) > MAX_API_KEY_VALUE_LEN:
        raise ValueError("API key value is too long")

    master_secret = resolve_vault_master_secret(config)
    if not master_secret:
        raise ValueError(
            "Vault encryption master secret is not configured "
            "(set SECRETS_ENCRYPTION_KEY, SESSION_HMAC_SECRET, or ADMIN_API_KEY)."
        )

    entries = await _read_raw_vault_payload(db)
    if name not in entries and len(entries) >= MAX_VAULT_KEYS:
        raise ValueError(f"Maximum {MAX_VAULT_KEYS} vault API keys allowed.")

    encrypted = encrypt_secret_value(value, master_secret, now=now)
    entries[name] = encrypted
    await _write_raw_vault_payload(db, entries, now=now)

    has_env = bool(config.fallback_api_keys.get(name))
    builtin = name in ALLOWED_API_KEY_ENVS
    return ApiKeyStatus(
        name=name,
        configured=True,
        source="vault+env" if has_env else "vault",
        builtin=builtin,
        masked_preview=encrypted.masked_preview,
        updated_at=encrypted.updated_at,
    )


async def delete_vault_api_key(
    db: Database,
    config: AppConfig,
    raw_name: str,
    now: datetime | None = None,
) -> DeleteVaultKeyResult:
    """Remove an API key from the encrypted vault, falling back to env if present."""
    name = validate_api_key_name(raw_name)
    entries = await _read_raw_vault_payload(db)
    existed = name in entries
    if existed:
        del entries[name]
        await _write_raw_vault_payload(db, entries, now=now)

    env_val = config.fallback_api_keys.get(name)
    has_env = bool(env_val)
    builtin = name in ALLOWED_API_KEY_ENVS
    return DeleteVaultKeyResult(
        deleted=existed,
        status=ApiKeyStatus(
            name=name,
            configured=has_env,
            source="env" if has_env else "missing",
            builtin=builtin,
            masked_preview=mask_secret_preview(env_val) if env_val else None,
        ),
    )
