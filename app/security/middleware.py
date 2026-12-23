"""Security middleware & helpers (parity with local-mcp-support-agent/src/security/middleware.ts)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import math
import re
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from app.config import AppConfig
from app.identity.admin import write_audit_entry
from app.llm.types import SupportLang
from app.storage.db import Database
from app.storage.kv_store import KVStore

logger = logging.getLogger(__name__)

DEFAULT_SESSION_TTL_SECONDS = 3600  # 1 hour
TURNSTILE_VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"

_BASE64URL_RE = re.compile(r"^[A-Za-z0-9\-_]+$")
_BEARER_RE = re.compile(r"^Bearer\s+(.+)$", re.IGNORECASE)
_SAFE_IP_RE = re.compile(r"[^a-z0-9.:_-]")


def get_utc_day_key(dt: datetime | None = None) -> str:
    current = dt.astimezone(UTC) if dt is not None else datetime.now(UTC)
    return current.strftime("%Y-%m-%d")


@dataclass(slots=True)
class SessionPayload:
    sid: str
    lang: SupportLang
    iat: int  # unix seconds
    exp: int  # unix seconds


@dataclass(slots=True)
class SignedSessionToken:
    token: str
    payload: SessionPayload
    expires_in: int
    expires_at: int  # unix ms


@dataclass(slots=True)
class RateLimitResult:
    allowed: bool
    remaining_10m: int
    remaining_day: int
    retry_after_seconds: int
    window: Literal["10m", "day"] | None = None


@dataclass(slots=True)
class BudgetStatus:
    exceeded: bool
    day: str
    used_tokens: int
    budget_tokens: int


@dataclass(slots=True)
class TurnstileVerifyResult:
    ok: bool
    skipped: bool = False
    error_codes: list[str] | None = None
    reason: str | None = None


# -----------------------------------------------------------------------------
# Base64URL & Constant-Time Helpers
# -----------------------------------------------------------------------------


def _bytes_to_base64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _base64url_to_bytes(text: str) -> bytes | None:
    if not text or not _BASE64URL_RE.match(text):
        return None
    padding = "=" * ((4 - (len(text) % 4)) % 4)
    try:
        return base64.urlsafe_b64decode(text + padding)
    except Exception:  # noqa: BLE001
        return None


def constant_time_equal(a: str, b: str) -> bool:
    """Constant-time string comparison resistant to timing attacks."""
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


# -----------------------------------------------------------------------------
# Request Helpers
# -----------------------------------------------------------------------------


def extract_bearer_token(header_value: str | None) -> str | None:
    if not header_value:
        return None
    match = _BEARER_RE.match(header_value)
    if not match:
        return None
    token = match.group(1).strip()
    return token if token else None


_IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

_untrusted_proxy_warned = False


def _parse_ip(value: str | None) -> _IPAddress | None:
    """Parse an IP, tolerating `v4:port` and `[v6]:port`; IPv4-mapped IPv6 becomes IPv4."""
    text = (value or "").strip()
    if text.startswith("["):
        text = text[1:].partition("]")[0]
    elif text.count(":") == 1:
        text = text.partition(":")[0]
    try:
        ip = ipaddress.ip_address(text.partition("%")[0])
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _is_trusted_proxy(ip: _IPAddress, trusted_proxies: Sequence[str]) -> bool:
    return any(ip in ipaddress.ip_network(entry, strict=False) for entry in trusted_proxies)


def _warn_untrusted_proxy_once(peer: str) -> None:
    global _untrusted_proxy_warned
    if _untrusted_proxy_warned:
        return
    _untrusted_proxy_warned = True
    logger.warning(
        "security: ignoring forwarded-IP headers from %s, which is not in TRUSTED_PROXIES. "
        "If that is your reverse proxy or tunnel, all visitors now share one rate limit: "
        "add its IP or CIDR to TRUSTED_PROXIES. (Logged once per process.)",
        peer,
    )


def extract_client_ip(
    headers: Mapping[str, str],
    fallback_host: str | None = None,
    trusted_proxies: Sequence[str] = (),
) -> str:
    """Client IP for rate limiting; forwarded headers count only when the peer is trusted."""
    forwarded: dict[str, list[str]] = {}
    for name, value in headers.items():
        forwarded.setdefault(name.lower(), []).append(value)

    # Repeated X-Forwarded-For lines form one list, in order.
    hops = [
        hop.strip()
        for line in forwarded.get("x-forwarded-for", [])
        for hop in line.split(",")
        if hop.strip()
    ]
    single_ip_headers = [
        value
        for name in ("cf-connecting-ip", "x-real-ip")
        for value in forwarded.get(name, [])
        if value.strip()
    ]

    peer = _parse_ip(fallback_host)
    if peer is None:
        return "unknown"

    if not _is_trusted_proxy(peer, trusted_proxies):
        # uvicorn's proxy_headers may already have replaced a loopback peer with an XFF hop.
        already_resolved = any(_parse_ip(hop) == peer for hop in hops)
        if (hops or single_ip_headers) and not already_resolved:
            _warn_untrusted_proxy_once(str(peer))
        return str(peer)

    if not hops:
        # Only without XFF: a proxy that is not Cloudflare passes a forged CF header through.
        candidates = (_parse_ip(value) for value in single_ip_headers)
        return str(next((ip for ip in candidates if ip is not None), peer))

    client = peer
    for hop in reversed(hops):
        ip = _parse_ip(hop)
        if ip is None:
            # Nothing left of an unreadable hop is vouched for by a trusted proxy.
            break
        client = ip
        if not _is_trusted_proxy(ip, trusted_proxies):
            break
    return str(client)


# -----------------------------------------------------------------------------
# CORS Allowlist Middleware
# -----------------------------------------------------------------------------


def _extract_origin(url: str) -> str | None:
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    return f"{parts.scheme}://{parts.netloc}"


def resolve_allowed_origin(
    origin_header: str | None,
    allowed_origins: Sequence[str],
    request_url: str | None = None,
) -> str | None:
    """Validate Origin against same-origin request URL or explicit allowlist."""
    if not origin_header:
        return None
    cleaned = origin_header.strip().rstrip("/")
    if not cleaned or cleaned == "null":
        return None

    if request_url:
        req_origin = _extract_origin(request_url)
        if req_origin and req_origin != "null" and cleaned == req_origin:
            return cleaned

    for allowed in allowed_origins:
        if allowed.strip().rstrip("/") == cleaned:
            return cleaned
    return None


def _apply_cors_headers(response: Response, allowed_origin: str) -> None:
    response.headers["Access-Control-Allow-Origin"] = allowed_origin
    response.headers["Vary"] = "Origin"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
    response.headers["Access-Control-Allow-Headers"] = (
        "Content-Type, Authorization, X-Turnstile-Token"
    )
    response.headers["Access-Control-Max-Age"] = "86400"


class StrictCORSMiddleware(BaseHTTPMiddleware):
    """Rejects disallowed Origin headers with 403 and applies CORS headers to allowed origins."""

    def __init__(self, app: Any, allowed_origins: Sequence[str]) -> None:
        super().__init__(app)
        self._allowed_origins = list(allowed_origins)

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        origin = request.headers.get("origin")
        matched = resolve_allowed_origin(origin, self._allowed_origins, str(request.url))

        if origin and not matched:
            return JSONResponse({"error": "Origin not allowed"}, status_code=403)

        if request.method == "OPTIONS":
            resp = Response(status_code=204)
            if matched:
                _apply_cors_headers(resp, matched)
            return resp

        response = await call_next(request)
        if matched:
            _apply_cors_headers(response, matched)
        return response


# -----------------------------------------------------------------------------
# Turnstile Bot Verification (Optional — skips cleanly when unset)
# -----------------------------------------------------------------------------


async def verify_turnstile_token(
    *,
    secret_key: str | None = None,
    token: str | None = None,
    remote_ip: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> TurnstileVerifyResult:
    secret = (secret_key or "").strip()
    if not secret:
        return TurnstileVerifyResult(ok=True, skipped=True)

    clean_token = (token or "").strip()
    if not clean_token:
        return TurnstileVerifyResult(ok=False, reason="missing_turnstile_token")

    form: dict[str, str] = {"secret": secret, "response": clean_token}
    if remote_ip and remote_ip != "unknown":
        form["remoteip"] = remote_ip

    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=10.0)
    try:
        res = await http.post(TURNSTILE_VERIFY_URL, data=form)
        if res.status_code < 200 or res.status_code >= 300:
            return TurnstileVerifyResult(ok=False, reason=f"turnstile_http_{res.status_code}")

        data = res.json()
        if isinstance(data, dict) and data.get("success") is True:
            return TurnstileVerifyResult(ok=True)

        raw_codes = data.get("error-codes") if isinstance(data, dict) else None
        error_codes = [str(c) for c in raw_codes] if isinstance(raw_codes, list) else []
        return TurnstileVerifyResult(
            ok=False,
            reason="turnstile_rejected",
            error_codes=error_codes,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("security: Turnstile verification failed: %s", exc)
        return TurnstileVerifyResult(
            ok=False,
            reason="turnstile_network_error",
        )
    finally:
        if owns_client:
            await http.aclose()


# -----------------------------------------------------------------------------
# HMAC-SHA256 Session Tokens (1h TTL)
# -----------------------------------------------------------------------------


def sign_session_token(
    *,
    secret: str,
    lang: SupportLang,
    sid: str | None = None,
    ttl_seconds: int = DEFAULT_SESSION_TTL_SECONDS,
    now_ms: int | None = None,
) -> SignedSessionToken:
    if not secret or not secret.strip():
        raise ValueError("SESSION_HMAC_SECRET is required to sign session tokens.")

    effective_ttl = max(60, int(ttl_seconds))
    now_sec = (now_ms if now_ms is not None else int(time.time() * 1000)) // 1000
    payload = SessionPayload(
        sid=sid or str(uuid.uuid4()),
        lang=lang,
        iat=now_sec,
        exp=now_sec + effective_ttl,
    )
    payload_json = json.dumps(
        {"sid": payload.sid, "lang": payload.lang, "iat": payload.iat, "exp": payload.exp},
        separators=(",", ":"),
    ).encode("utf-8")
    payload_encoded = _bytes_to_base64url(payload_json)
    sig = hmac.new(
        secret.encode("utf-8"),
        payload_encoded.encode("ascii"),
        hashlib.sha256,
    ).digest()
    token = f"{payload_encoded}.{_bytes_to_base64url(sig)}"
    return SignedSessionToken(
        token=token,
        payload=payload,
        expires_in=effective_ttl,
        expires_at=payload.exp * 1000,
    )


def verify_session_token(
    *,
    token: str | None,
    secret: str | None,
    now_ms: int | None = None,
) -> SessionPayload | None:
    if not token or not secret or not secret.strip():
        return None

    parts = token.split(".")
    if len(parts) != 2:
        return None
    payload_encoded, sig_encoded = parts
    if not payload_encoded or not sig_encoded:
        return None

    sig_bytes = _base64url_to_bytes(sig_encoded)
    payload_bytes = _base64url_to_bytes(payload_encoded)
    if sig_bytes is None or payload_bytes is None:
        return None

    expected_sig = hmac.new(
        secret.encode("utf-8"),
        payload_encoded.encode("ascii"),
        hashlib.sha256,
    ).digest()
    if not hmac.compare_digest(sig_bytes, expected_sig):
        return None

    try:
        parsed = json.loads(payload_bytes.decode("utf-8"))
    except Exception:  # noqa: BLE001
        return None

    if not isinstance(parsed, dict):
        return None

    sid = parsed.get("sid")
    lang = parsed.get("lang")
    iat = parsed.get("iat")
    exp = parsed.get("exp")
    if (
        not isinstance(sid, str)
        or lang not in ("vi", "en")
        or not isinstance(iat, (int, float))
        or isinstance(iat, bool)
        or not isinstance(exp, (int, float))
        or isinstance(exp, bool)
    ):
        return None

    now_sec = (now_ms if now_ms is not None else int(time.time() * 1000)) // 1000
    if exp <= now_sec:
        return None

    return SessionPayload(
        sid=sid,
        lang=lang,  # type: ignore[arg-type]
        iat=int(iat),
        exp=int(exp),
    )


# -----------------------------------------------------------------------------
# Per-IP KV Rate Limiter (15 req / 10 min, 40 req / day)
# -----------------------------------------------------------------------------


async def _read_counter(kv: KVStore, namespace: str, key: str) -> int:
    raw = await kv.get(namespace, key)
    if not raw:
        return 0
    try:
        parsed = int(raw, 10)
    except ValueError:
        return 0
    return parsed if parsed >= 0 else 0


async def check_rate_limit(
    *,
    kv: KVStore,
    ip: str,
    limit_per_10_min: int,
    limit_per_day: int,
    now_ms: int | None = None,
    namespace: str = "rate_limit",
) -> RateLimitResult:
    effective_now_ms = now_ms if now_ms is not None else int(time.time() * 1000)
    safe_ip = _SAFE_IP_RE.sub("_", ip.strip().lower()) or "unknown"

    bucket_10m = effective_now_ms // 600_000
    now_dt = datetime.fromtimestamp(effective_now_ms / 1000.0, tz=UTC)
    day_key = get_utc_day_key(now_dt)

    key_10m = f"rl:10m:{safe_ip}:{bucket_10m}"
    key_day = f"rl:day:{safe_ip}:{day_key}"

    def blocked_10m(count_day: int) -> RateLimitResult:
        window_end_ms = (bucket_10m + 1) * 600_000
        return RateLimitResult(
            allowed=False,
            window="10m",
            remaining_10m=0,
            remaining_day=max(0, limit_per_day - count_day),
            retry_after_seconds=max(1, math.ceil((window_end_ms - effective_now_ms) / 1000.0)),
        )

    def blocked_day(count_10m: int) -> RateLimitResult:
        next_day = datetime.strptime(day_key, "%Y-%m-%d").replace(tzinfo=UTC) + timedelta(days=1)
        next_day_ms = int(next_day.timestamp() * 1000)
        return RateLimitResult(
            allowed=False,
            window="day",
            remaining_10m=max(0, limit_per_10_min - count_10m),
            remaining_day=0,
            retry_after_seconds=max(1, math.ceil((next_day_ms - effective_now_ms) / 1000.0)),
        )

    # Already over the limit: answer without counting, so retries do not use up other quota.
    count_10m = await _read_counter(kv, namespace, key_10m)
    count_day = await _read_counter(kv, namespace, key_day)
    if count_10m >= limit_per_10_min:
        return blocked_10m(count_day)
    if count_day >= limit_per_day:
        return blocked_day(count_10m)

    # The reads above can be stale under concurrency; the atomic increments decide.
    count_10m = await kv.incr(namespace, key_10m, 660)
    if count_10m > limit_per_10_min:
        return blocked_10m(count_day)
    count_day = await kv.incr(namespace, key_day, 90_000)
    if count_day > limit_per_day:
        return blocked_day(count_10m)

    return RateLimitResult(
        allowed=True,
        remaining_10m=max(0, limit_per_10_min - count_10m),
        remaining_day=max(0, limit_per_day - count_day),
        retry_after_seconds=0,
    )


# -----------------------------------------------------------------------------
# Daily Token Budget Circuit Breaker
# -----------------------------------------------------------------------------


async def check_daily_token_budget(
    *,
    db: Database,
    daily_token_budget: int,
    now: datetime | None = None,
) -> BudgetStatus:
    day = get_utc_day_key(now)
    if daily_token_budget <= 0:
        return BudgetStatus(
            exceeded=False,
            day=day,
            used_tokens=0,
            budget_tokens=daily_token_budget,
        )

    try:
        row = await db.fetchone(
            """
            SELECT input_tokens, output_tokens
            FROM daily_usage_metrics
            WHERE day = ?
            """,
            (day,),
        )
        used = int(row["input_tokens"] or 0) + int(row["output_tokens"] or 0) if row else 0
        return BudgetStatus(
            exceeded=used >= daily_token_budget,
            day=day,
            used_tokens=used,
            budget_tokens=daily_token_budget,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("security: failed to query daily token budget: %s", exc)
        return BudgetStatus(
            exceeded=False,
            day=day,
            used_tokens=0,
            budget_tokens=daily_token_budget,
        )


# -----------------------------------------------------------------------------
# Constant-Time Admin API Key Guard
# -----------------------------------------------------------------------------


def verify_admin_auth(
    authorization_header: str | None,
    configured_api_key: str | None,
) -> bool:
    expected = (configured_api_key or "").strip()
    if not expected:
        return False
    token = extract_bearer_token(authorization_header)
    if not token:
        return False
    return constant_time_equal(token, expected)


def require_admin_auth(request: Request, config: AppConfig) -> None:
    """FastAPI guard: fail-closed 503 if ADMIN_API_KEY unset, 401 if wrong/missing."""
    if not config.admin_api_key:
        raise HTTPException(status_code=503, detail="Admin API is not configured")
    if not verify_admin_auth(request.headers.get("authorization"), config.admin_api_key):
        raise HTTPException(status_code=401, detail="Unauthorized")


class AdminAuditMiddleware(BaseHTTPMiddleware):
    """Record admin requests that `authorize_admin` marked, with the status they ended in."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            await self._record(request, status)

    async def _record(self, request: Request, status: int) -> None:
        if not getattr(request.state, "admin_audit", False):
            return
        runtime = request.app.state.runtime
        route = request.scope.get("route")
        await write_audit_entry(
            runtime.db,
            request.state.admin_actor,
            action=f"{request.method} {getattr(route, 'path', request.url.path)}",
            target=getattr(request.state, "admin_audit_target", request.url.path),
            status=status,
            now=runtime.now_dt(),
        )
