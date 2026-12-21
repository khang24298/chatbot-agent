"""Google Drive RS256 Service Account JWT auth + token cache + API key fallback."""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

GDRIVE_READONLY_SCOPE = "https://www.googleapis.com/auth/drive.readonly"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
JWT_GRANT_TYPE = "urn:ietf:params:oauth:grant-type:jwt-bearer"
TOKEN_REFRESH_SKEW_SECONDS = 60

GDriveAuthMode = Literal["service-account", "api-key"]


@dataclass(slots=True)
class GDriveAuthCredential:
    mode: GDriveAuthMode
    headers: dict[str, str]
    query_params: dict[str, str]


@dataclass(slots=True)
class _CachedToken:
    access_token: str
    expires_at_ms: int


_token_cache: dict[str, _CachedToken] = {}


def clear_gdrive_token_cache() -> None:
    _token_cache.clear()


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def normalize_pem(pem: str) -> str:
    """Normalize PKCS#8 PEM strings from env vars (literal \\n, surrounding quotes, CRLF)."""
    cleaned = pem.strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ("'", '"'):
        cleaned = cleaned[1:-1]
    cleaned = cleaned.replace("\\n", "\n").replace("\r\n", "\n").replace("\r", "\n")
    return cleaned


def create_service_account_jwt(
    *,
    service_account_email: str,
    private_key_pem: str,
    scope: str = GDRIVE_READONLY_SCOPE,
    token_url: str = GOOGLE_TOKEN_URL,
    now_seconds: int | None = None,
) -> str:
    """Mint a signed RS256 JWT assertion using `cryptography`."""
    iat = int(time.time()) if now_seconds is None else int(now_seconds)
    exp = iat + 3600
    header = {"alg": "RS256", "typ": "JWT"}
    payload = {
        "iss": service_account_email,
        "scope": scope,
        "aud": token_url,
        "iat": iat,
        "exp": exp,
    }

    header_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}"

    cleaned_pem = normalize_pem(private_key_pem)
    if not cleaned_pem:
        raise ValueError("Google Drive Service Account private key PEM is empty or invalid.")

    private_key = serialization.load_pem_private_key(cleaned_pem.encode("utf-8"), password=None)
    if not isinstance(private_key, rsa.RSAPrivateKey):
        raise ValueError("Google Drive Service Account private key must be an RSA key.")

    signature = private_key.sign(
        signing_input.encode("utf-8"),
        padding.PKCS1v15(),
        hashes.SHA256(),
    )
    return f"{signing_input}.{_b64url_encode(signature)}"


async def fetch_service_account_access_token(
    *,
    service_account_email: str,
    private_key_pem: str,
    scope: str = GDRIVE_READONLY_SCOPE,
    token_url: str = GOOGLE_TOKEN_URL,
    http_client: httpx.AsyncClient | None = None,
    now_ms: Callable[[], int] | None = None,
) -> str:
    """Exchange a Service Account JWT assertion for an OAuth2 access token with in-memory cache."""
    current_ms = now_ms() if now_ms else int(time.time() * 1000)
    cache_key = f"{service_account_email}|{scope}|{token_url}"

    cached = _token_cache.get(cache_key)
    if cached and cached.expires_at_ms - TOKEN_REFRESH_SKEW_SECONDS * 1000 > current_ms:
        return cached.access_token

    assertion = create_service_account_jwt(
        service_account_email=service_account_email,
        private_key_pem=private_key_pem,
        scope=scope,
        token_url=token_url,
        now_seconds=current_ms // 1000,
    )

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=15.0)
    try:
        response = await client.post(
            token_url,
            data={"grant_type": JWT_GRANT_TYPE, "assertion": assertion},
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
    finally:
        if owns_client:
            await client.aclose()

    if response.status_code < 200 or response.status_code >= 300:
        err_text = response.text[:400]
        raise RuntimeError(
            f"Google OAuth token exchange failed with HTTP {response.status_code}: {err_text}"
        )

    data = response.json()
    access_token = data.get("access_token") if isinstance(data, dict) else None
    if not isinstance(access_token, str) or not access_token:
        raise RuntimeError("Google OAuth token response did not include access_token.")

    raw_expires = data.get("expires_in")
    expires_in = int(raw_expires) if isinstance(raw_expires, (int, float)) else 3600
    _token_cache[cache_key] = _CachedToken(
        access_token=access_token,
        expires_at_ms=current_ms + expires_in * 1000,
    )
    return access_token


async def resolve_gdrive_auth(
    *,
    service_account_email: str | None = None,
    private_key_pem: str | None = None,
    api_key: str | None = None,
    scope: str = GDRIVE_READONLY_SCOPE,
    token_url: str = GOOGLE_TOKEN_URL,
    http_client: httpx.AsyncClient | None = None,
    now_ms: Callable[[], int] | None = None,
) -> GDriveAuthCredential:
    """Resolve Drive auth: Service Account RS256 JWT first, else API key fallback."""
    email = (service_account_email or "").strip()
    pem = (private_key_pem or "").strip()
    if email and pem:
        token = await fetch_service_account_access_token(
            service_account_email=email,
            private_key_pem=pem,
            scope=scope,
            token_url=token_url,
            http_client=http_client,
            now_ms=now_ms,
        )
        return GDriveAuthCredential(
            mode="service-account",
            headers={"Authorization": f"Bearer {token}"},
            query_params={},
        )

    clean_key = (api_key or "").strip()
    if clean_key:
        return GDriveAuthCredential(
            mode="api-key",
            headers={},
            query_params={"key": clean_key},
        )

    raise ValueError(
        "Google Drive authentication is not configured. "
        "Set GDRIVE_SERVICE_ACCOUNT_EMAIL + GDRIVE_PRIVATE_KEY_PEM or GDRIVE_API_KEY."
    )
