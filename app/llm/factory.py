"""LLM provider factory, model resolution, and route API key helpers."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

import httpx

from app.config import AppConfig
from app.llm.gemini import DEFAULT_GEMINI_BASE_URL, GeminiAdapter
from app.llm.openai_codex import OpenAICodexAdapter
from app.llm.openai_compatible import DEFAULT_OPENAI_BASE_URL, OpenAICompatibleAdapter
from app.llm.routing_types import ALLOWED_API_KEY_ENVS, ModelRouteConfig
from app.llm.types import LLMAdapter, ProviderKind, SupportLang
from app.storage.db import Database

DEFAULT_OPENAI_MODEL = "gpt-4o-mini"
DEFAULT_OPENAI_CODEX_MODEL = "gpt-6-luna"
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"


@dataclass(slots=True)
class ResolvedLLMModels:
    primary_model: str
    escalation_model: str


@dataclass(slots=True)
class LLMClientBundle:
    adapter: LLMAdapter
    primary_model: str
    escalation_model: str


# Longer keys may be refused by OpenAI.
MAX_CACHE_KEY_CHARS = 64


def resolve_cache_key(
    kb_version: str,
    persona_version: str | None = None,
    lang: SupportLang | None = None,
    channel_version: str | None = None,
) -> str:
    key = f"local-mcp-support:{kb_version}"
    if persona_version or lang:
        key += f":{persona_version or 'default'}:{lang or 'multi'}"
    if channel_version:
        key += f":c{channel_version}"
    if len(key) > MAX_CACHE_KEY_CHARS:
        key = f"local-mcp-support:{hashlib.sha256(key.encode()).hexdigest()[:32]}"
    return key


def resolve_models(
    config: AppConfig,
    provider_override: ProviderKind | None = None,
) -> ResolvedLLMModels:
    provider = provider_override or config.llm_provider
    primary_model = config.llm_model

    if not primary_model:
        if provider == "openai":
            primary_model = DEFAULT_OPENAI_MODEL
        elif provider == "openai-codex":
            primary_model = DEFAULT_OPENAI_CODEX_MODEL
        elif provider == "gemini":
            primary_model = DEFAULT_GEMINI_MODEL
        else:
            raise ValueError(
                'LLM_PROVIDER="openai-compatible" requires LLM_MODEL to be configured.'
            )

    return ResolvedLLMModels(
        primary_model=primary_model,
        escalation_model=config.llm_escalation_model or primary_model,
    )


def create_llm_adapter(
    config: AppConfig,
    *,
    provider: ProviderKind | None = None,
    db: Database | None = None,
    http_client: httpx.AsyncClient | None = None,
    extra_headers: dict[str, str] | None = None,
    gemini_cached_content_name: str | None = None,
    gemini_cached_content_by_key: dict[str, str] | None = None,
) -> LLMAdapter:
    resolved_provider = provider or config.llm_provider

    if resolved_provider == "openai-compatible":
        if not config.llm_base_url:
            raise ValueError(
                'LLM_PROVIDER="openai-compatible" requires LLM_BASE_URL to be configured.'
            )
        return OpenAICompatibleAdapter(
            kind="openai-compatible",
            base_url=config.llm_base_url,
            api_key=config.llm_api_key,
            send_cache_key=config.llm_send_cache_key,
            wire_api=config.llm_wire_api,
            extra_headers=extra_headers,
            http_client=http_client,
        )

    if resolved_provider == "openai":
        api_key = config.openai_api_key or config.llm_api_key
        if not api_key:
            raise ValueError(
                'LLM_PROVIDER="openai" requires OPENAI_API_KEY (or LLM_API_KEY) to be configured.'
            )
        gateway = config.ai_gateway_url.rstrip("/") if config.ai_gateway_url else None
        base_url = config.llm_base_url or (
            f"{gateway}/openai" if gateway else DEFAULT_OPENAI_BASE_URL
        )
        return OpenAICompatibleAdapter(
            kind="openai",
            base_url=base_url,
            api_key=api_key,
            send_cache_key=config.llm_send_cache_key,
            wire_api=config.llm_wire_api,
            extra_headers=extra_headers,
            http_client=http_client,
        )

    if resolved_provider == "gemini":
        api_key = config.gemini_api_key or config.llm_api_key
        if not api_key:
            raise ValueError(
                'LLM_PROVIDER="gemini" requires GEMINI_API_KEY (or LLM_API_KEY) to be configured.'
            )
        gateway = config.ai_gateway_url.rstrip("/") if config.ai_gateway_url else None
        base_url = config.llm_base_url or (
            f"{gateway}/google-ai-studio/v1beta" if gateway else DEFAULT_GEMINI_BASE_URL
        )
        return GeminiAdapter(
            api_key=api_key,
            base_url=base_url,
            cached_content_name=gemini_cached_content_name,
            cached_content_by_key=gemini_cached_content_by_key,
            extra_headers=extra_headers,
            http_client=http_client,
        )

    if resolved_provider == "openai-codex":
        if db is None:
            raise ValueError('LLM_PROVIDER="openai-codex" requires database access.')
        # LLM_BASE_URL is not used: it belongs to another provider, which must not get the token.
        return OpenAICodexAdapter(
            db=db,
            config=config,
            extra_headers=extra_headers,
            http_client=http_client,
        )

    raise ValueError(f'Unsupported LLM provider "{resolved_provider}".')


def create_llm_client_bundle(
    config: AppConfig,
    *,
    provider: ProviderKind | None = None,
    db: Database | None = None,
    http_client: httpx.AsyncClient | None = None,
    extra_headers: dict[str, str] | None = None,
    gemini_cached_content_name: str | None = None,
    gemini_cached_content_by_key: dict[str, str] | None = None,
) -> LLMClientBundle:
    resolved_provider = provider or config.llm_provider
    adapter = create_llm_adapter(
        config,
        provider=resolved_provider,
        db=db,
        http_client=http_client,
        extra_headers=extra_headers,
        gemini_cached_content_name=gemini_cached_content_name,
        gemini_cached_content_by_key=gemini_cached_content_by_key,
    )
    models = resolve_models(config, provider_override=resolved_provider)
    return LLMClientBundle(
        adapter=adapter,
        primary_model=models.primary_model,
        escalation_model=models.escalation_model,
    )


def resolve_route_api_key(
    route: ModelRouteConfig,
    config: AppConfig,
    vault_keys: dict[str, str] | None = None,
) -> str | None:
    def lookup(name: str) -> str | None:
        if vault_keys and name in vault_keys and vault_keys[name]:
            return vault_keys[name]
        return config.fallback_api_keys.get(name)

    if route.provider == "openai-codex":
        return None
    if route.api_key_env:
        return lookup(route.api_key_env)
    if route.provider == "gemini":
        return (
            lookup("GEMINI_API_KEY")
            or config.gemini_api_key
            or lookup("LLM_API_KEY")
            or config.llm_api_key
        )
    if route.provider == "openai":
        return (
            lookup("OPENAI_API_KEY")
            or config.openai_api_key
            or lookup("LLM_API_KEY")
            or config.llm_api_key
        )
    return lookup("LLM_API_KEY") or config.llm_api_key


def is_route_api_key_configured(
    route: ModelRouteConfig,
    config: AppConfig,
    vault_keys: dict[str, str] | None = None,
    *,
    codex_connected: bool = False,
) -> bool:
    if route.provider == "openai-codex":
        return codex_connected
    return bool(resolve_route_api_key(route, config, vault_keys))


def get_available_api_key_envs(config: AppConfig) -> list[dict[str, object]]:
    return [
        {"name": name, "configured": bool(config.fallback_api_keys.get(name))}
        for name in ALLOWED_API_KEY_ENVS
    ]


def create_llm_adapter_for_route(
    route: ModelRouteConfig,
    config: AppConfig,
    *,
    db: Database | None = None,
    http_client: httpx.AsyncClient | None = None,
    extra_headers: dict[str, str] | None = None,
    vault_keys: dict[str, str] | None = None,
) -> LLMAdapter:
    api_key = resolve_route_api_key(route, config, vault_keys)

    if route.provider == "openai-compatible":
        base_url = route.base_url or config.llm_base_url
        if not base_url:
            raise ValueError(
                f'Route "{route.id}" (openai-compatible) requires base_url to be configured.'
            )
        return OpenAICompatibleAdapter(
            kind="openai-compatible",
            base_url=base_url,
            api_key=api_key,
            send_cache_key=bool(route.send_cache_key)
            if route.send_cache_key is not None
            else False,
            wire_api=route.wire_api or "chat",
            extra_headers=extra_headers,
            http_client=http_client,
        )

    if route.provider == "openai":
        if not api_key:
            raise ValueError(
                f'Route "{route.id}" (openai) requires API key "{route.api_key_env or "OPENAI_API_KEY"}".'
            )
        return OpenAICompatibleAdapter(
            kind="openai",
            base_url=route.base_url or DEFAULT_OPENAI_BASE_URL,
            api_key=api_key,
            send_cache_key=True if route.send_cache_key is None else route.send_cache_key,
            wire_api=route.wire_api or "chat",
            extra_headers=extra_headers,
            http_client=http_client,
        )

    if route.provider == "gemini":
        if not api_key:
            raise ValueError(
                f'Route "{route.id}" (gemini) requires API key "{route.api_key_env or "GEMINI_API_KEY"}".'
            )
        return GeminiAdapter(
            api_key=api_key,
            base_url=route.base_url or DEFAULT_GEMINI_BASE_URL,
            extra_headers=extra_headers,
            http_client=http_client,
        )

    if route.provider == "openai-codex":
        if db is None:
            raise ValueError(f'Route "{route.id}" (openai-codex) requires database access.')
        return OpenAICodexAdapter(
            db=db,
            config=config,
            base_url=route.base_url,
            send_cache_key=route.send_cache_key is not False,
            extra_headers=extra_headers,
            http_client=http_client,
        )

    raise ValueError(f'Unsupported route provider "{route.provider}".')
