"""Routing config models, SSRF guard (HTTPS + literal + DNS IP), and validators."""

from __future__ import annotations

import ipaddress
import re
import socket
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.config import OpenAIWireApi
from app.llm.reasoning import ReasoningSetting
from app.llm.types import ProviderKind

RouteModality = Literal["text", "vision"]
RouteTier = Literal["fast", "closer", "any"]

ALLOWED_API_KEY_ENVS: tuple[str, ...] = (
    "LLM_API_KEY",
    "GEMINI_API_KEY",
    "OPENAI_API_KEY",
    "TYPESAFE_API_KEY",
    "OPENROUTER_API_KEY",
    "TAVILY_API_KEY",
    "FALLBACK_API_KEY_1",
    "FALLBACK_API_KEY_2",
    "FALLBACK_API_KEY_3",
    "FALLBACK_API_KEY_4",
    "FALLBACK_API_KEY_5",
)

API_KEY_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,47}$")
ROUTE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,47}$")

DEFAULT_ROUTE_TIMEOUT_MS = 20_000
DEFAULT_COOLDOWN_SECONDS = 60
DEFAULT_MAX_RETRIES_PER_ROUTE = 0
MAX_MODEL_ROUTES = 10

_BLOCKED_HOSTS: frozenset[str] = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "metadata.google.internal",
        "metadata.goog",
        "0.0.0.0",
        "[::1]",
        "::1",
        "[::]",
        "::",
    }
)


def validate_api_key_name(raw_name: str) -> str:
    """Validate and trim an API key env/vault name."""
    name = raw_name.strip()
    if not API_KEY_NAME_RE.match(name):
        raise ValueError(
            "API key name must be 2-48 uppercase letters, digits, or underscores (starting with A-Z)"
        )
    return name


def is_ip_private_or_reserved(ip_str: str) -> bool:
    """Return True if IP address is private, loopback, link-local, multicast, or reserved."""
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return True
    return (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
        or not addr.is_global
    )


def _default_dns_resolver(host: str) -> list[str]:
    infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    ips: list[str] = []
    for info in infos:
        sockaddr = info[4]
        if sockaddr and isinstance(sockaddr[0], str):
            ips.append(sockaddr[0])
    return ips


def is_safe_upstream_base_url(
    raw_url: str,
    *,
    resolve_dns: bool = True,
    fail_closed_on_dns_error: bool = False,
    dns_resolver: Callable[[str], list[str]] | None = None,
) -> bool:
    """Validate custom LLM baseUrl: HTTPS only, no credentials, no private/loopback/link-local IPs or DNS."""
    try:
        parsed = urlparse(raw_url)
    except Exception:  # noqa: BLE001
        return False

    if parsed.scheme.lower() != "https":
        return False
    if parsed.username or parsed.password:
        return False

    host = (parsed.hostname or "").strip().lower()
    if not host or host in _BLOCKED_HOSTS:
        return False
    if host.endswith(".local") or host.endswith(".internal") or host.endswith(".localhost"):
        return False
    if ":" in host:
        # Reject IPv6 literals to prevent SSRF bypasses
        return False

    # Literal IP check (covers IPv4 private, loopback, 169.254.x.x, CGNAT 100.64/10, 0.0.0.0/8, etc.)
    try:
        ipaddress.ip_address(host)
        return not is_ip_private_or_reserved(host)
    except ValueError:
        pass

    if resolve_dns:
        resolver = dns_resolver or _default_dns_resolver
        try:
            resolved_ips = resolver(host)
        except OSError:
            return not fail_closed_on_dns_error
        if any(is_ip_private_or_reserved(ip) for ip in resolved_ips):
            return False

    return True


class ModelRouteConfig(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str
    label: str | None = None
    provider: ProviderKind
    model: str = Field(..., min_length=1, max_length=200)
    base_url: str | None = Field(default=None, alias="baseUrl")
    wire_api: OpenAIWireApi | None = Field(default=None, alias="wireApi")
    send_cache_key: bool | None = Field(default=None, alias="sendCacheKey")
    api_key_env: str | None = Field(default=None, alias="apiKeyEnv")
    supports_vision: bool = Field(default=True, alias="supportsVision")
    supports_tools: bool = Field(default=True, alias="supportsTools")
    max_tokens: int | None = Field(default=None, ge=128, le=16384, alias="maxTokens")
    timeout_ms: int | None = Field(default=None, ge=3000, le=60000, alias="timeoutMs")
    # None means "auto".
    reasoning_effort: ReasoningSetting | None = Field(default=None, alias="reasoningEffort")
    tier: RouteTier | None = None
    cache_eligible: bool | None = Field(default=None, alias="cacheEligible")
    cost_input_per_1m: float | None = Field(default=None, ge=0.0, le=1000.0, alias="costInputPer1M")
    cost_output_per_1m: float | None = Field(
        default=None, ge=0.0, le=1000.0, alias="costOutputPer1M"
    )
    enabled: bool = True

    @field_validator("id")
    @classmethod
    def _check_id(cls, v: str) -> str:
        val = v.strip()
        if not ROUTE_ID_RE.match(val):
            raise ValueError("Route id must be 2-48 lowercase alphanumeric/.-_ chars")
        return val

    @field_validator("label")
    @classmethod
    def _check_label(cls, v: str | None) -> str | None:
        if v is None:
            return None
        trimmed = v.strip()
        if len(trimmed) > 80:
            raise ValueError("Route label must be at most 80 characters")
        return trimmed or None

    @field_validator("model")
    @classmethod
    def _check_model(cls, v: str) -> str:
        trimmed = v.strip()
        if not trimmed:
            raise ValueError("Model ID is required")
        return trimmed

    @field_validator("base_url")
    @classmethod
    def _check_base_url(cls, v: str | None) -> str | None:
        if v is None:
            return None
        trimmed = v.strip()
        if not trimmed:
            return None
        if len(trimmed) > 512:
            raise ValueError("baseUrl exceeds 512 characters")
        return trimmed

    @field_validator("api_key_env")
    @classmethod
    def _check_api_key_env(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        return validate_api_key_name(v)

    @model_validator(mode="after")
    def _validate_provider_and_ssrf(self) -> ModelRouteConfig:
        if self.provider == "openai-compatible" and not self.base_url:
            raise ValueError('Provider "openai-compatible" requires a baseUrl.')
        if self.base_url and not is_safe_upstream_base_url(self.base_url):
            raise ValueError(
                "baseUrl must be a public https:// URL (private/loopback/metadata hosts are blocked)."
            )
        return self

    def to_api_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "provider": self.provider,
            "model": self.model,
            "supportsVision": self.supports_vision,
            "supportsTools": self.supports_tools,
            "enabled": self.enabled,
        }
        if self.label is not None:
            out["label"] = self.label
        if self.base_url is not None:
            out["baseUrl"] = self.base_url
        if self.wire_api is not None:
            out["wireApi"] = self.wire_api
        if self.send_cache_key is not None:
            out["sendCacheKey"] = self.send_cache_key
        if self.api_key_env is not None:
            out["apiKeyEnv"] = self.api_key_env
        if self.max_tokens is not None:
            out["maxTokens"] = self.max_tokens
        if self.timeout_ms is not None:
            out["timeoutMs"] = self.timeout_ms
        if self.reasoning_effort is not None:
            out["reasoningEffort"] = self.reasoning_effort
        if self.tier is not None:
            out["tier"] = self.tier
        if self.cache_eligible is not None:
            out["cacheEligible"] = self.cache_eligible
        if self.cost_input_per_1m is not None:
            out["costInputPer1M"] = self.cost_input_per_1m
        if self.cost_output_per_1m is not None:
            out["costOutputPer1M"] = self.cost_output_per_1m
        return out


class ModelRoutingConfigInput(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    cooldown_seconds: int = Field(
        default=DEFAULT_COOLDOWN_SECONDS, ge=0, le=3600, alias="cooldownSeconds"
    )
    max_retries_per_route: int = Field(
        default=DEFAULT_MAX_RETRIES_PER_ROUTE, ge=0, le=1, alias="maxRetriesPerRoute"
    )
    routes: list[ModelRouteConfig] = Field(..., min_length=1, max_length=MAX_MODEL_ROUTES)

    @model_validator(mode="after")
    def _validate_routes(self) -> ModelRoutingConfigInput:
        seen: set[str] = set()
        for route in self.routes:
            if route.id in seen:
                raise ValueError(f'Duplicate route id "{route.id}".')
            seen.add(route.id)
        if not any(r.enabled for r in self.routes):
            raise ValueError("At least one route must be enabled.")
        return self


@dataclass(slots=True)
class ModelRoutingConfig:
    version: Literal[1]
    updated_at: str
    updated_by: Literal["admin-api", "env-default"]
    cooldown_seconds: int
    max_retries_per_route: int
    routes: list[ModelRouteConfig]

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "updatedAt": self.updated_at,
            "updatedBy": self.updated_by,
            "cooldownSeconds": self.cooldown_seconds,
            "maxRetriesPerRoute": self.max_retries_per_route,
            "routes": [r.to_api_dict() for r in self.routes],
        }


@dataclass(slots=True)
class RouteHealthRecord:
    route_key: str
    route_id: str
    modality: RouteModality
    provider: ProviderKind
    model: str
    consecutive_failures: int
    total_ok: int
    total_fail: int
    last_ok_at: str | None
    last_error_at: str | None
    last_error_status: int | None
    last_error_msg: str | None
    cooldown_until: str | None
    updated_at: str

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "routeKey": self.route_key,
            "routeId": self.route_id,
            "modality": self.modality,
            "provider": self.provider,
            "model": self.model,
            "consecutiveFailures": self.consecutive_failures,
            "totalOk": self.total_ok,
            "totalFail": self.total_fail,
            "lastOkAt": self.last_ok_at,
            "lastErrorAt": self.last_error_at,
            "lastErrorStatus": self.last_error_status,
            "lastErrorMsg": self.last_error_msg,
            "cooldownUntil": self.cooldown_until,
            "updatedAt": self.updated_at,
        }


@dataclass(slots=True)
class RouteAttempt:
    route_id: str
    provider: ProviderKind
    model: str
    ok: bool
    latency_ms: int
    status: int | None = None
    error: str | None = None

    def to_api_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "routeId": self.route_id,
            "provider": self.provider,
            "model": self.model,
            "ok": self.ok,
            "latencyMs": self.latency_ms,
        }
        if self.status is not None:
            out["status"] = self.status
        if self.error is not None:
            out["error"] = self.error
        return out


@dataclass(slots=True)
class RoutingMeta:
    route_id: str
    provider: ProviderKind
    model: str
    fallback_used: bool
    attempts: list[RouteAttempt] = field(default_factory=list)
    tier: RouteTier | None = None
    cache_eligible: bool | None = None
    cost_input_per_1m: float | None = None
    cost_output_per_1m: float | None = None

    def to_api_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "routeId": self.route_id,
            "provider": self.provider,
            "model": self.model,
            "fallbackUsed": self.fallback_used,
            "attempts": [a.to_api_dict() for a in self.attempts],
        }
        if self.tier is not None:
            out["tier"] = self.tier
        if self.cache_eligible is not None:
            out["cacheEligible"] = self.cache_eligible
        if self.cost_input_per_1m is not None:
            out["costInputPer1M"] = self.cost_input_per_1m
        if self.cost_output_per_1m is not None:
            out["costOutputPer1M"] = self.cost_output_per_1m
        return out
