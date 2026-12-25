"""ChatGPT sign-in for the Codex backend (parity with src/llm/openai-codex-auth.ts).

Device Code flow. Tokens are stored encrypted in SQLite `kb_meta` and refreshed by one shared
task, because OpenAI replaces the refresh token on every use: two refreshes at once, or one cut
off by a customer's timeout, would sign the account out.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any
from weakref import WeakKeyDictionary

import httpx

from app.config import AppConfig
from app.llm.secret_vault import (
    EncryptedVaultEntry,
    decrypt_secret_value,
    encrypt_secret_value,
    mask_secret_preview,
    resolve_vault_master_secret,
)
from app.storage.db import Database

logger = logging.getLogger(__name__)

OPENAI_AUTH_ISSUER = "https://auth.openai.com"
OPENAI_OAUTH_CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"
OPENAI_CODEX_ORIGINATOR = "codex_cli_rs"

OPENAI_TOKEN_URL = f"{OPENAI_AUTH_ISSUER}/oauth/token"
OPENAI_REVOKE_URL = f"{OPENAI_AUTH_ISSUER}/oauth/revoke"
OPENAI_DEVICE_USER_CODE_URL = f"{OPENAI_AUTH_ISSUER}/api/accounts/deviceauth/usercode"
OPENAI_DEVICE_TOKEN_URL = f"{OPENAI_AUTH_ISSUER}/api/accounts/deviceauth/token"
OPENAI_DEVICE_VERIFICATION_URL = f"{OPENAI_AUTH_ISSUER}/codex/device"
OPENAI_DEVICE_REDIRECT_URI = f"{OPENAI_AUTH_ISSUER}/deviceauth/callback"

OPENAI_CODEX_OAUTH_META_KEY = "openai_codex_oauth_v1"
CODEX_REFRESH_EARLY_SECONDS = 5 * 60
CODEX_LOGIN_LIFETIME_SECONDS = 15 * 60
_CACHE_TTL_SECONDS = 15
_AUTH_TIMEOUT_SECONDS = 10.0
_DEFAULT_TOKEN_LIFETIME_SECONDS = 8 * 24 * 60 * 60

NowFn = Callable[[], datetime]


class CodexReconnectRequired(Exception):
    """No usable ChatGPT sign-in: someone has to connect the account again."""


class CodexLoginError(Exception):
    """The sign-in or token exchange did not work."""


@dataclass(frozen=True, slots=True)
class CodexCredentials:
    access_token: str
    refresh_token: str
    id_token: str
    account_id: str
    email: str | None
    expires_at: int
    fedramp: bool
    updated_at: str


@dataclass(frozen=True, slots=True)
class CodexDeviceLogin:
    device_auth_id: str
    user_code: str
    expires_at: int
    interval: float

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "deviceAuthId": self.device_auth_id,
            "userCode": self.user_code,
            "verificationUrl": OPENAI_DEVICE_VERIFICATION_URL,
            "expiresAt": self.expires_at,
            "interval": self.interval,
        }


@dataclass(slots=True)
class _DbState:
    creds: CodexCredentials | None = None
    cached_until: float = 0.0
    refreshing: asyncio.Task[CodexCredentials] | None = None


_state_by_db: WeakKeyDictionary[Database, _DbState] = WeakKeyDictionary()


def _state(db: Database) -> _DbState:
    return _state_by_db.setdefault(db, _DbState())


def _remember(db: Database, creds: CodexCredentials | None, now: datetime) -> None:
    state = _state(db)
    state.creds = creds
    state.cached_until = now.timestamp() + _CACHE_TTL_SECONDS


def _now(now: NowFn | None) -> datetime:
    return now() if now else datetime.now(UTC)


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


@asynccontextmanager
async def http_client_or_new(
    client: httpx.AsyncClient | None, timeout_seconds: float
) -> AsyncIterator[httpx.AsyncClient]:
    if client is not None:
        yield client
        return
    async with httpx.AsyncClient(timeout=timeout_seconds) as own:
        yield own


async def _post(
    url: str,
    *,
    http_client: httpx.AsyncClient | None,
    json_body: dict[str, Any] | None = None,
    form: dict[str, str] | None = None,
) -> httpx.Response:
    async with http_client_or_new(http_client, _AUTH_TIMEOUT_SECONDS) as client:
        return await client.post(
            url,
            json=json_body,
            data=form,
            headers={"originator": OPENAI_CODEX_ORIGINATOR},
            timeout=_AUTH_TIMEOUT_SECONDS,
        )


# ---------------------------------------------------------------------------
# Tokens
# ---------------------------------------------------------------------------


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _json_mapping(response: httpx.Response) -> Mapping[str, Any]:
    try:
        return _mapping(response.json())
    except ValueError:
        return {}


def decode_jwt_claims(token: str) -> Mapping[str, Any]:
    """Read a JWT payload. Unsigned on purpose: the token came straight from OpenAI over TLS."""
    try:
        segment = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4)))
    except (IndexError, ValueError) as exc:
        raise CodexLoginError("OpenAI returned an invalid identity token.") from exc
    if not isinstance(claims, dict):
        raise CodexLoginError("OpenAI returned invalid JWT claims.")
    return claims


def _credentials_from_tokens(
    payload: Mapping[str, Any], now: datetime, previous: CodexCredentials | None = None
) -> CodexCredentials:
    """Build credentials from a token response; a refresh may leave unchanged tokens out."""
    access = _text(payload.get("access_token")) or (previous and previous.access_token)
    refresh = _text(payload.get("refresh_token")) or (previous and previous.refresh_token)
    id_token = _text(payload.get("id_token")) or (previous and previous.id_token)
    if not access or not refresh or not id_token:
        raise CodexLoginError("OpenAI token response is missing credentials.")

    try:
        access_claims = decode_jwt_claims(access)
    except CodexLoginError:
        access_claims = {}
    id_claims = decode_jwt_claims(id_token)
    auth = _mapping(access_claims.get("https://api.openai.com/auth")) or _mapping(
        id_claims.get("https://api.openai.com/auth")
    )
    account_id = _text(auth.get("chatgpt_account_id"))
    if not account_id:
        raise CodexLoginError("OpenAI sign-in did not return a ChatGPT account identifier.")
    exp = access_claims.get("exp")
    profile = _mapping(id_claims.get("https://api.openai.com/profile"))
    return CodexCredentials(
        access_token=access,
        refresh_token=refresh,
        id_token=id_token,
        account_id=account_id,
        email=_text(id_claims.get("email")) or _text(profile.get("email")),
        expires_at=exp
        if type(exp) is int
        else int(now.timestamp()) + _DEFAULT_TOKEN_LIFETIME_SECONDS,
        fedramp=auth.get("chatgpt_account_is_fedramp") is True,
        updated_at=_iso(now),
    )


# ---------------------------------------------------------------------------
# Encrypted storage
# ---------------------------------------------------------------------------


async def load_codex_credentials(
    db: Database,
    config: AppConfig,
    *,
    bypass_cache: bool = False,
    now: NowFn | None = None,
) -> CodexCredentials | None:
    """The stored sign-in, or None when there is none or it cannot be read. Never raises."""
    now_dt = _now(now)
    state = _state(db)
    if not bypass_cache and now_dt.timestamp() < state.cached_until:
        return state.creds

    master_secret = resolve_vault_master_secret(config)
    if not master_secret:
        return None
    try:
        row = await db.fetchone(
            "SELECT value FROM kb_meta WHERE key = ?", (OPENAI_CODEX_OAUTH_META_KEY,)
        )
        creds: CodexCredentials | None = None
        if row and row.get("value"):
            entry = EncryptedVaultEntry.from_dict(json.loads(str(row["value"]))["encrypted"])
            creds = CodexCredentials(**json.loads(decrypt_secret_value(entry, master_secret)))
    except Exception as exc:  # noqa: BLE001
        logger.warning("openai-codex: cannot read the stored sign-in: %s", type(exc).__name__)
        return None
    _remember(db, creds, now_dt)
    return creds


async def _save_credentials(
    db: Database, config: AppConfig, creds: CodexCredentials, now: datetime
) -> None:
    master_secret = resolve_vault_master_secret(config)
    if not master_secret:
        raise CodexLoginError(
            "Cannot encrypt the OpenAI sign-in: set SECRETS_ENCRYPTION_KEY, "
            "SESSION_HMAC_SECRET, or ADMIN_API_KEY."
        )
    entry = encrypt_secret_value(json.dumps(asdict(creds)), master_secret, now=now)
    # The preview must not show a part of the encrypted JSON.
    entry.masked_preview = mask_secret_preview(creds.account_id)
    await db.execute(
        """
        INSERT INTO kb_meta (key, value, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET
          value = excluded.value,
          updated_at = excluded.updated_at
        """,
        (
            OPENAI_CODEX_OAUTH_META_KEY,
            json.dumps({"version": 1, "encrypted": entry.to_dict()}),
            _iso(now),
        ),
        commit=True,
    )
    _remember(db, creds, now)


async def _delete_credentials(db: Database, now: datetime) -> None:
    await db.execute(
        "DELETE FROM kb_meta WHERE key = ?", (OPENAI_CODEX_OAUTH_META_KEY,), commit=True
    )
    _remember(db, None, now)


async def is_codex_connected(db: Database, config: AppConfig, *, now: NowFn | None = None) -> bool:
    return await load_codex_credentials(db, config, now=now) is not None


async def get_codex_connection_status(
    db: Database, config: AppConfig, *, now: NowFn | None = None
) -> dict[str, Any]:
    """What the admin page may show; never a token."""
    creds = await load_codex_credentials(db, config, bypass_cache=True, now=now)
    return _status_dict(creds)


def _status_dict(creds: CodexCredentials | None) -> dict[str, Any]:
    if creds is None:
        return {"connected": False}
    return {
        "connected": True,
        "email": creds.email,
        "accountIdMasked": mask_secret_preview(creds.account_id),
        "expiresAt": _iso(datetime.fromtimestamp(creds.expires_at, UTC)),
        "updatedAt": creds.updated_at,
    }


# ---------------------------------------------------------------------------
# Device Code sign-in
# ---------------------------------------------------------------------------


async def start_codex_device_login(
    *, http_client: httpx.AsyncClient | None = None, now: NowFn | None = None
) -> CodexDeviceLogin:
    response = await _post(
        OPENAI_DEVICE_USER_CODE_URL,
        http_client=http_client,
        json_body={"client_id": OPENAI_OAUTH_CLIENT_ID},
    )
    if not response.is_success:
        raise CodexLoginError(
            f"OpenAI device authorization failed (HTTP {response.status_code}): "
            f"{response.text[:300]}"
        )
    payload = _json_mapping(response)
    device_auth_id = _text(payload.get("device_auth_id"))
    user_code = _text(payload.get("user_code")) or _text(payload.get("usercode"))
    if not device_auth_id or not user_code:
        raise CodexLoginError("OpenAI returned an invalid device-code response.")
    try:
        interval = max(1.0, float(payload.get("interval") or 5))
    except (TypeError, ValueError):
        interval = 5.0
    return CodexDeviceLogin(
        device_auth_id=device_auth_id,
        user_code=user_code,
        expires_at=int(_now(now).timestamp()) + CODEX_LOGIN_LIFETIME_SECONDS,
        interval=interval,
    )


async def poll_codex_device_login(
    db: Database,
    config: AppConfig,
    *,
    device_auth_id: str,
    user_code: str,
    http_client: httpx.AsyncClient | None = None,
    now: NowFn | None = None,
) -> dict[str, Any] | None:
    """The connection status once the code was approved; None while still waiting."""
    try:
        poll = await _post(
            OPENAI_DEVICE_TOKEN_URL,
            http_client=http_client,
            json_body={"device_auth_id": device_auth_id, "user_code": user_code},
        )
    except httpx.TransportError as exc:
        # Nothing was used up, so the next poll can still succeed.
        logger.warning("openai-codex: device poll failed, will retry: %s", type(exc).__name__)
        return None
    if poll.status_code in (403, 404, 429) or poll.status_code >= 500:
        return None
    if not poll.is_success:
        raise CodexLoginError(
            f"OpenAI device poll failed (HTTP {poll.status_code}): {poll.text[:300]}"
        )
    grant = _json_mapping(poll)
    code, verifier = _text(grant.get("authorization_code")), _text(grant.get("code_verifier"))
    if not code or not verifier:
        raise CodexLoginError("OpenAI returned an invalid device authorization response.")

    response = await _post(
        OPENAI_TOKEN_URL,
        http_client=http_client,
        form={
            "grant_type": "authorization_code",
            "client_id": OPENAI_OAUTH_CLIENT_ID,
            "code": code,
            "redirect_uri": OPENAI_DEVICE_REDIRECT_URI,
            "code_verifier": verifier,
        },
    )
    if not response.is_success:
        raise CodexLoginError(
            f"OpenAI token exchange failed (HTTP {response.status_code}): {response.text[:300]}"
        )
    now_dt = _now(now)
    creds = _credentials_from_tokens(_json_mapping(response), now_dt)
    await _save_credentials(db, config, creds, now_dt)
    return _status_dict(creds)


async def disconnect_codex_account(
    db: Database, config: AppConfig, *, http_client: httpx.AsyncClient | None = None
) -> None:
    refreshing = _state(db).refreshing
    if refreshing is not None and not refreshing.done():
        # Otherwise it would store a new sign-in after the delete below.
        await asyncio.wait([refreshing])
    creds = await load_codex_credentials(db, config, bypass_cache=True)
    if creds is not None:
        try:
            await _post(
                OPENAI_REVOKE_URL,
                http_client=http_client,
                form={"client_id": OPENAI_OAUTH_CLIENT_ID, "token": creds.refresh_token},
            )
        except httpx.HTTPError as exc:
            logger.warning("openai-codex: revoking the token failed: %s", type(exc).__name__)
    await _delete_credentials(db, datetime.now(UTC))


# ---------------------------------------------------------------------------
# Refresh
# ---------------------------------------------------------------------------


def _is_fresh(creds: CodexCredentials, now: datetime) -> bool:
    return creds.expires_at > now.timestamp() + CODEX_REFRESH_EARLY_SECONDS


async def _refresh(
    db: Database,
    config: AppConfig,
    used: CodexCredentials,
    http_client: httpx.AsyncClient | None,
    now: NowFn | None,
) -> CodexCredentials:
    now_dt = _now(now)
    # Someone else (an earlier task or another worker) may have refreshed already.
    current = await load_codex_credentials(db, config, bypass_cache=True, now=now)
    if current is None:
        raise CodexReconnectRequired("OpenAI sign-in expired. Reconnect the account in Admin.")
    if current.access_token != used.access_token and _is_fresh(current, now_dt):
        return current

    response = await _post(
        OPENAI_TOKEN_URL,
        http_client=http_client,
        json_body={
            "grant_type": "refresh_token",
            "client_id": OPENAI_OAUTH_CLIENT_ID,
            "refresh_token": current.refresh_token,
        },
    )
    if response.status_code in (400, 401):
        latest = await load_codex_credentials(db, config, bypass_cache=True, now=now)
        if latest is not None and latest.refresh_token != current.refresh_token:
            return latest
        await _delete_credentials(db, now_dt)
        raise CodexReconnectRequired("OpenAI sign-in expired. Reconnect the account in Admin.")
    if not response.is_success:
        raise CodexLoginError(f"OpenAI token refresh failed (HTTP {response.status_code}).")

    refreshed = _credentials_from_tokens(_json_mapping(response), now_dt, previous=current)
    try:
        await _save_credentials(db, config, refreshed, now_dt)
    except Exception as exc:  # noqa: BLE001
        # The old refresh token is used up; this answer can still go out.
        logger.error("openai-codex: cannot store the refreshed sign-in: %s", exc)
        _remember(db, refreshed, now_dt)
    return refreshed


async def _refresh_once(
    db: Database,
    config: AppConfig,
    used: CodexCredentials,
    http_client: httpx.AsyncClient | None,
    now: NowFn | None,
) -> CodexCredentials:
    """Join the running refresh or start one. Cancelling the caller does not cancel it."""
    state = _state(db)
    if state.refreshing is None or state.refreshing.done():
        state.refreshing = asyncio.create_task(_refresh(db, config, used, http_client, now))
        # Read the error even when every caller has left.
        state.refreshing.add_done_callback(lambda t: t.cancelled() or t.exception())
    return await asyncio.shield(state.refreshing)


async def get_codex_access(
    db: Database,
    config: AppConfig,
    *,
    rejected_token: str | None = None,
    http_client: httpx.AsyncClient | None = None,
    now: NowFn | None = None,
) -> CodexCredentials:
    """Credentials for a request. Pass `rejected_token` after OpenAI answered it with a 401."""
    creds = await load_codex_credentials(db, config, now=now)
    if creds is None:
        raise CodexReconnectRequired(
            "OpenAI / ChatGPT account is not connected. Connect it in Admin."
        )
    now_dt = _now(now)
    rejected = creds.access_token == rejected_token
    if _is_fresh(creds, now_dt) and not rejected:
        return creds
    try:
        return await _refresh_once(db, config, creds, http_client, now)
    except CodexReconnectRequired:
        raise
    except Exception as exc:  # noqa: BLE001
        if rejected or creds.expires_at <= now_dt.timestamp():
            raise
        logger.warning("openai-codex: early refresh failed, using the current token: %s", exc)
        return creds
