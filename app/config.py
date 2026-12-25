"""Typed application configuration (parity with local-mcp-support-agent/src/config.ts)."""

from __future__ import annotations

import ipaddress
import os
from collections.abc import Mapping
from typing import Literal

from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.llm.reasoning import REASONING_SETTINGS, ReasoningSetting

LLMProviderKind = Literal["openai-compatible", "openai", "openai-codex", "gemini"]
EmbeddingProviderKind = Literal["local", "openai-compatible", "gemini"]
OpenAIWireApi = Literal["chat", "responses"]
KVBackendKind = Literal["sqlite", "redis"]
AdminNotifyOnRating = Literal["down", "all"]

VALID_LLM_PROVIDERS: frozenset[str] = frozenset(
    {"openai-compatible", "openai", "openai-codex", "gemini"}
)
VALID_EMBEDDING_PROVIDERS: frozenset[str] = frozenset({"local", "openai-compatible", "gemini"})
VALID_WIRE_APIS: frozenset[str] = frozenset({"chat", "responses"})
VALID_KV_BACKENDS: frozenset[str] = frozenset({"sqlite", "redis"})

DEFAULT_EMBEDDING_PROVIDER: EmbeddingProviderKind = "local"
DEFAULT_EMBEDDING_MODEL = "intfloat/multilingual-e5-small"
DEFAULT_SEMANTIC_CACHE_THRESHOLD = 0.93
# Cosine scores of the default e5 embedding: unrelated ~0.82-0.84, paraphrases ~0.91+.
DEFAULT_GOLDEN_QA_THRESHOLD = 0.90
DEFAULT_TURN_UNDERSTANDING_TIMEOUT_MS = 2500
VerifierMode = Literal["off", "log", "enforce"]
VALID_VERIFIER_MODES = frozenset({"off", "log", "enforce"})
DEFAULT_EXACT_CACHE_TTL_SECONDS = 604800  # 7 days
DEFAULT_RATE_LIMIT_PER_10_MIN = 15
DEFAULT_RATE_LIMIT_PER_DAY = 40
DEFAULT_DAILY_TOKEN_BUDGET = 500000
DEFAULT_MAX_AGENT_STEPS = 3
DEFAULT_LLM_MAX_TOKENS = 2048
DEFAULT_TOOL_TIMEOUT_MS = 4000
DEFAULT_HOT_DATA_MAX_TOTAL_CHARS = 8000
DEFAULT_HOT_DATA_FETCH_TIMEOUT_MS = 5000
DEFAULT_CRON_INTERVAL_MINUTES = 15
DEFAULT_DATABASE_PATH = "/data/support-agent.db"
DEFAULT_FASTEMBED_CACHE_DIR = "/app/.cache/fastembed"
DEFAULT_ADMIN_NOTIFY_EMAIL = "contacts@vietclans.org"
DEFAULT_NOTIFY_FROM_EMAIL = "Local MCP Support <support-bot@vietclans.org>"
DEFAULT_UPDATE_MANIFEST_URL = "https://local-mcp.vietclans.org/api/updates/manifest.json"
DEFAULT_ALLOWED_ORIGINS: tuple[str, ...] = (
    "https://local-mcp.vietclans.org",
    "http://localhost:3000",
    "http://localhost:5173",
    "http://127.0.0.1:3000",
    "http://127.0.0.1:5173",
)


def _clean_str(value: str | None) -> str | None:
    if value is None:
        return None
    trimmed = value.strip()
    return trimmed if trimmed else None


def _parse_int(value: str | None, fallback: int, min_val: int) -> int:
    raw = _clean_str(value)
    if not raw:
        return fallback
    try:
        parsed = int(raw, 10)
    except ValueError:
        return fallback
    return parsed if parsed >= min_val else fallback


def _parse_float(value: str | None, fallback: float, min_val: float, max_val: float) -> float:
    raw = _clean_str(value)
    if not raw:
        return fallback
    try:
        parsed = float(raw)
    except ValueError:
        return fallback
    if parsed < min_val or parsed > max_val:
        return fallback
    return parsed


def _parse_bool(value: str | None, fallback: bool) -> bool:
    raw = _clean_str(value)
    if not raw:
        return fallback
    low = raw.lower()
    if low in ("true", "1", "yes"):
        return True
    if low in ("false", "0", "no"):
        return False
    return fallback


def _parse_reasoning_setting(value: str | None) -> ReasoningSetting | None:
    """A typo falls back to "auto"."""
    raw = (_clean_str(value) or "").lower()
    return next((setting for setting in REASONING_SETTINGS if setting == raw), None)


def _parse_allowed_origins(value: str | None) -> list[str]:
    raw = _clean_str(value)
    if not raw:
        return list(DEFAULT_ALLOWED_ORIGINS)
    parsed = [origin.strip() for origin in raw.split(",") if origin.strip()]
    return parsed if parsed else list(DEFAULT_ALLOWED_ORIGINS)


class RawEnvSettings(BaseSettings):
    """Loads raw environment variables from process env and optional `.env` file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
    )

    # Server & storage
    HOST: str | None = None
    PORT: str | None = None
    DATABASE_PATH: str | None = None
    KV_BACKEND: str | None = None
    REDIS_URL: str | None = None
    CRON_INTERVAL_MINUTES: str | None = None
    FASTEMBED_CACHE_DIR: str | None = None

    # LLM provider config
    LLM_PROVIDER: str | None = None
    LLM_BASE_URL: str | None = None
    LLM_API_KEY: str | None = None
    LLM_MODEL: str | None = None
    LLM_ESCALATION_MODEL: str | None = None
    LLM_SEND_CACHE_KEY: str | None = None
    LLM_WIRE_API: str | None = None
    LLM_MAX_TOKENS: str | None = None
    LLM_REASONING_EFFORT: str | None = None
    AI_GATEWAY_URL: str | None = None

    # Pre-wired optional provider keys & fallback
    OPENAI_API_KEY: str | None = None
    GEMINI_API_KEY: str | None = None
    TYPESAFE_API_KEY: str | None = None
    OPENROUTER_API_KEY: str | None = None
    TAVILY_API_KEY: str | None = None
    FALLBACK_API_KEY_1: str | None = None
    FALLBACK_API_KEY_2: str | None = None
    FALLBACK_API_KEY_3: str | None = None
    FALLBACK_API_KEY_4: str | None = None
    FALLBACK_API_KEY_5: str | None = None
    LLM_FALLBACK_MODELS: str | None = None

    # Admin feedback notification config
    ADMIN_NOTIFY_EMAIL: str | None = None
    ADMIN_NOTIFY_ON_RATING: str | None = None
    RESEND_API_KEY: str | None = None
    NOTIFY_FROM_EMAIL: str | None = None
    NOTIFY_WEBHOOK_URL: str | None = None
    NOTIFY_WEBHOOK_SECRET: str | None = None
    SMTP_HOST: str | None = None
    SMTP_PORT: str | None = None
    SMTP_USER: str | None = None
    SMTP_PASS: str | None = None
    SMTP_USE_TLS: str | None = None

    # Embedding provider config
    EMBEDDING_PROVIDER: str | None = None
    EMBEDDING_BASE_URL: str | None = None
    EMBEDDING_API_KEY: str | None = None
    EMBEDDING_MODEL: str | None = None

    # Google Drive live KB sync
    GDRIVE_FOLDER_ID: str | None = None
    GDRIVE_SERVICE_ACCOUNT_EMAIL: str | None = None
    GDRIVE_PRIVATE_KEY_PEM: str | None = None
    GDRIVE_API_KEY: str | None = None

    # Security, anti-abuse & budget circuit breakers
    ADMIN_API_KEY: str | None = None
    SESSION_HMAC_SECRET: str | None = None
    SECRETS_ENCRYPTION_KEY: str | None = None
    TURNSTILE_SECRET_KEY: str | None = None
    ALLOWED_ORIGINS: str | None = None
    RATE_LIMIT_PER_10_MIN: str | None = None
    RATE_LIMIT_PER_DAY: str | None = None
    DAILY_TOKEN_BUDGET: str | None = None

    # Cache, RAG & agent loop tuning
    SEMANTIC_CACHE_ENABLED: str | None = None
    SEMANTIC_CACHE_THRESHOLD: str | None = None
    GOLDEN_QA_THRESHOLD: str | None = None
    TURN_UNDERSTANDING_LLM: str | None = None
    TURN_UNDERSTANDING_TIMEOUT_MS: str | None = None
    VERIFIER_MODE: str | None = None
    TRUSTED_PROXIES: str | None = None
    EXACT_CACHE_TTL_SECONDS: str | None = None
    UPDATE_MANIFEST_URL: str | None = None
    MAX_AGENT_STEPS: str | None = None
    TOOL_TIMEOUT_MS: str | None = None

    # Hot-Data & Webhook Push Secrets
    HOT_DATA_MAX_TOTAL_CHARS: str | None = None
    HOT_DATA_FETCH_TIMEOUT_MS: str | None = None
    HOT_DATA_WEBHOOK_SECRET: str | None = None
    HOT_DATA_WEBHOOK_SECRET_1: str | None = None
    HOT_DATA_WEBHOOK_SECRET_2: str | None = None
    HOT_DATA_WEBHOOK_SECRET_3: str | None = None


class AppConfig(BaseModel):
    """Normalized, validated runtime configuration."""

    # Server & storage
    host: str = "0.0.0.0"
    port: int = 8000
    database_path: str = DEFAULT_DATABASE_PATH
    kv_backend: KVBackendKind = "sqlite"
    redis_url: str | None = None
    cron_interval_minutes: int = DEFAULT_CRON_INTERVAL_MINUTES
    fastembed_cache_dir: str = DEFAULT_FASTEMBED_CACHE_DIR

    # LLM
    llm_provider: LLMProviderKind = "openai-compatible"
    llm_base_url: str | None = None
    llm_api_key: str | None = None
    llm_model: str | None = None
    llm_escalation_model: str | None = None
    llm_send_cache_key: bool = False
    llm_wire_api: OpenAIWireApi = "chat"
    llm_max_tokens: int = DEFAULT_LLM_MAX_TOKENS
    llm_reasoning_effort: ReasoningSetting | None = None
    ai_gateway_url: str | None = None

    openai_api_key: str | None = None
    gemini_api_key: str | None = None
    typesafe_api_key: str | None = None
    openrouter_api_key: str | None = None
    fallback_api_keys: dict[str, str | None] = Field(default_factory=dict)
    llm_fallback_models_json: str | None = None

    # Notifications
    admin_notify_email: str = DEFAULT_ADMIN_NOTIFY_EMAIL
    admin_notify_on_rating: AdminNotifyOnRating = "down"
    resend_api_key: str | None = None
    notify_from_email: str = DEFAULT_NOTIFY_FROM_EMAIL
    notify_webhook_url: str | None = None
    notify_webhook_secret: str | None = None
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_pass: str | None = None
    smtp_use_tls: bool = True

    # Embeddings
    embedding_provider: EmbeddingProviderKind = DEFAULT_EMBEDDING_PROVIDER
    embedding_model: str = DEFAULT_EMBEDDING_MODEL
    embedding_base_url: str | None = None
    embedding_api_key: str | None = None

    # Google Drive
    gdrive_folder_id: str | None = None
    gdrive_service_account_email: str | None = None
    gdrive_private_key_pem: str | None = None
    gdrive_api_key: str | None = None

    # Security & limits
    admin_api_key: str | None = None
    session_hmac_secret: str | None = None
    secrets_encryption_key: str | None = None
    turnstile_secret_key: str | None = None
    allowed_origins: list[str] = Field(default_factory=lambda: list(DEFAULT_ALLOWED_ORIGINS))
    # IPs/CIDRs of reverse proxies whose forwarded-IP headers are trusted. Empty = socket IP only.
    trusted_proxies: list[str] = Field(default_factory=list)
    rate_limit_per_10_min: int = DEFAULT_RATE_LIMIT_PER_10_MIN
    rate_limit_per_day: int = DEFAULT_RATE_LIMIT_PER_DAY
    daily_token_budget: int = DEFAULT_DAILY_TOKEN_BUDGET

    # Cache, RAG & agent loop
    # Off by default: near-identical questions with opposite answers score above any safe threshold.
    semantic_cache_enabled: bool = False
    semantic_cache_threshold: float = DEFAULT_SEMANTIC_CACHE_THRESHOLD
    golden_qa_threshold: float = DEFAULT_GOLDEN_QA_THRESHOLD
    turn_understanding_llm: bool = True
    turn_understanding_timeout_ms: int = DEFAULT_TURN_UNDERSTANDING_TIMEOUT_MS
    verifier_mode: VerifierMode = "log"
    exact_cache_ttl_seconds: int = DEFAULT_EXACT_CACHE_TTL_SECONDS
    update_manifest_url: str = DEFAULT_UPDATE_MANIFEST_URL
    max_agent_steps: int = DEFAULT_MAX_AGENT_STEPS
    tool_timeout_ms: int = DEFAULT_TOOL_TIMEOUT_MS

    # Hot-data
    hot_data_max_total_chars: int = DEFAULT_HOT_DATA_MAX_TOTAL_CHARS
    hot_data_fetch_timeout_ms: int = DEFAULT_HOT_DATA_FETCH_TIMEOUT_MS
    hot_data_webhook_secrets: dict[str, str | None] = Field(default_factory=dict)


def _parse_trusted_proxies(raw: str | None) -> list[str]:
    """Parse a comma-separated IP/CIDR list, failing fast on typos."""
    out: list[str] = []
    for item in (raw or "").split(","):
        value = item.strip()
        if not value:
            continue
        try:
            ipaddress.ip_network(value, strict=False)
        except ValueError as exc:
            raise ValueError(f'Invalid TRUSTED_PROXIES entry "{value}".') from exc
        out.append(value)
    return out


def parse_config(env: Mapping[str, str | None] | None = None) -> AppConfig:
    """Parse and validate AppConfig from an explicit mapping or process environment."""
    source: Mapping[str, str | None] = os.environ if env is None else env

    def get(key: str) -> str | None:
        return source.get(key)

    raw_provider = (_clean_str(get("LLM_PROVIDER")) or "openai-compatible").lower()
    if raw_provider not in VALID_LLM_PROVIDERS:
        raise ValueError(
            f'Invalid LLM_PROVIDER "{raw_provider}". '
            "Expected one of: openai-compatible, openai, openai-codex, gemini."
        )
    llm_provider: LLMProviderKind = raw_provider  # type: ignore[assignment]

    raw_embedding_provider = (
        _clean_str(get("EMBEDDING_PROVIDER")) or DEFAULT_EMBEDDING_PROVIDER
    ).lower()
    if raw_embedding_provider not in VALID_EMBEDDING_PROVIDERS:
        raise ValueError(
            f'Invalid EMBEDDING_PROVIDER "{raw_embedding_provider}". '
            "Expected one of: local, openai-compatible, gemini."
        )
    embedding_provider: EmbeddingProviderKind = raw_embedding_provider  # type: ignore[assignment]

    raw_wire_api = (_clean_str(get("LLM_WIRE_API")) or "chat").lower()
    if raw_wire_api not in VALID_WIRE_APIS:
        raise ValueError(
            f'Invalid LLM_WIRE_API "{raw_wire_api}". Expected one of: chat, responses.'
        )
    llm_wire_api: OpenAIWireApi = raw_wire_api  # type: ignore[assignment]

    raw_kv_backend = (_clean_str(get("KV_BACKEND")) or "sqlite").lower()
    if raw_kv_backend not in VALID_KV_BACKENDS:
        raise ValueError(f'Invalid KV_BACKEND "{raw_kv_backend}". Expected one of: sqlite, redis.')
    kv_backend: KVBackendKind = raw_kv_backend  # type: ignore[assignment]

    raw_verifier_mode = (_clean_str(get("VERIFIER_MODE")) or "log").lower()
    if raw_verifier_mode not in VALID_VERIFIER_MODES:
        raise ValueError(
            f'Invalid VERIFIER_MODE "{raw_verifier_mode}". Expected one of: off, log, enforce.'
        )
    verifier_mode: VerifierMode = raw_verifier_mode  # type: ignore[assignment]

    notify_on_rating_raw = (_clean_str(get("ADMIN_NOTIFY_ON_RATING")) or "down").lower()
    admin_notify_on_rating: AdminNotifyOnRating = "all" if notify_on_rating_raw == "all" else "down"

    return AppConfig(
        host=_clean_str(get("HOST")) or "0.0.0.0",
        port=_parse_int(get("PORT"), 8000, 1),
        database_path=_clean_str(get("DATABASE_PATH")) or DEFAULT_DATABASE_PATH,
        kv_backend=kv_backend,
        redis_url=_clean_str(get("REDIS_URL")),
        cron_interval_minutes=_parse_int(
            get("CRON_INTERVAL_MINUTES"), DEFAULT_CRON_INTERVAL_MINUTES, 1
        ),
        fastembed_cache_dir=_clean_str(get("FASTEMBED_CACHE_DIR")) or DEFAULT_FASTEMBED_CACHE_DIR,
        llm_provider=llm_provider,
        llm_base_url=_clean_str(get("LLM_BASE_URL")),
        llm_api_key=_clean_str(get("LLM_API_KEY")),
        llm_model=_clean_str(get("LLM_MODEL")),
        llm_escalation_model=_clean_str(get("LLM_ESCALATION_MODEL")),
        llm_send_cache_key=_parse_bool(get("LLM_SEND_CACHE_KEY"), llm_provider == "openai"),
        llm_wire_api=llm_wire_api,
        llm_max_tokens=_parse_int(get("LLM_MAX_TOKENS"), DEFAULT_LLM_MAX_TOKENS, 128),
        llm_reasoning_effort=_parse_reasoning_setting(get("LLM_REASONING_EFFORT")),
        ai_gateway_url=_clean_str(get("AI_GATEWAY_URL")),
        openai_api_key=_clean_str(get("OPENAI_API_KEY")),
        gemini_api_key=_clean_str(get("GEMINI_API_KEY")),
        typesafe_api_key=_clean_str(get("TYPESAFE_API_KEY")),
        openrouter_api_key=_clean_str(get("OPENROUTER_API_KEY")),
        fallback_api_keys={
            "LLM_API_KEY": _clean_str(get("LLM_API_KEY")),
            "GEMINI_API_KEY": _clean_str(get("GEMINI_API_KEY")),
            "OPENAI_API_KEY": _clean_str(get("OPENAI_API_KEY")),
            "TYPESAFE_API_KEY": _clean_str(get("TYPESAFE_API_KEY")),
            "OPENROUTER_API_KEY": _clean_str(get("OPENROUTER_API_KEY")),
            "TAVILY_API_KEY": _clean_str(get("TAVILY_API_KEY")),
            "FALLBACK_API_KEY_1": _clean_str(get("FALLBACK_API_KEY_1")),
            "FALLBACK_API_KEY_2": _clean_str(get("FALLBACK_API_KEY_2")),
            "FALLBACK_API_KEY_3": _clean_str(get("FALLBACK_API_KEY_3")),
            "FALLBACK_API_KEY_4": _clean_str(get("FALLBACK_API_KEY_4")),
            "FALLBACK_API_KEY_5": _clean_str(get("FALLBACK_API_KEY_5")),
        },
        llm_fallback_models_json=_clean_str(get("LLM_FALLBACK_MODELS")),
        admin_notify_email=_clean_str(get("ADMIN_NOTIFY_EMAIL")) or DEFAULT_ADMIN_NOTIFY_EMAIL,
        admin_notify_on_rating=admin_notify_on_rating,
        resend_api_key=_clean_str(get("RESEND_API_KEY")),
        notify_from_email=_clean_str(get("NOTIFY_FROM_EMAIL")) or DEFAULT_NOTIFY_FROM_EMAIL,
        notify_webhook_url=_clean_str(get("NOTIFY_WEBHOOK_URL")),
        notify_webhook_secret=_clean_str(get("NOTIFY_WEBHOOK_SECRET")),
        smtp_host=_clean_str(get("SMTP_HOST")),
        smtp_port=_parse_int(get("SMTP_PORT"), 587, 1),
        smtp_user=_clean_str(get("SMTP_USER")),
        smtp_pass=_clean_str(get("SMTP_PASS")),
        smtp_use_tls=_parse_bool(get("SMTP_USE_TLS"), True),
        embedding_provider=embedding_provider,
        embedding_model=_clean_str(get("EMBEDDING_MODEL")) or DEFAULT_EMBEDDING_MODEL,
        embedding_base_url=_clean_str(get("EMBEDDING_BASE_URL")),
        embedding_api_key=_clean_str(get("EMBEDDING_API_KEY")),
        gdrive_folder_id=_clean_str(get("GDRIVE_FOLDER_ID")),
        gdrive_service_account_email=_clean_str(get("GDRIVE_SERVICE_ACCOUNT_EMAIL")),
        gdrive_private_key_pem=_clean_str(get("GDRIVE_PRIVATE_KEY_PEM")),
        gdrive_api_key=_clean_str(get("GDRIVE_API_KEY")),
        admin_api_key=_clean_str(get("ADMIN_API_KEY")),
        session_hmac_secret=_clean_str(get("SESSION_HMAC_SECRET")),
        secrets_encryption_key=_clean_str(get("SECRETS_ENCRYPTION_KEY")),
        turnstile_secret_key=_clean_str(get("TURNSTILE_SECRET_KEY")),
        allowed_origins=_parse_allowed_origins(get("ALLOWED_ORIGINS")),
        rate_limit_per_10_min=_parse_int(
            get("RATE_LIMIT_PER_10_MIN"), DEFAULT_RATE_LIMIT_PER_10_MIN, 1
        ),
        rate_limit_per_day=_parse_int(get("RATE_LIMIT_PER_DAY"), DEFAULT_RATE_LIMIT_PER_DAY, 1),
        daily_token_budget=_parse_int(get("DAILY_TOKEN_BUDGET"), DEFAULT_DAILY_TOKEN_BUDGET, 0),
        semantic_cache_enabled=_parse_bool(get("SEMANTIC_CACHE_ENABLED"), False),
        golden_qa_threshold=_parse_float(
            get("GOLDEN_QA_THRESHOLD"), DEFAULT_GOLDEN_QA_THRESHOLD, 0.0, 1.0
        ),
        turn_understanding_llm=_parse_bool(get("TURN_UNDERSTANDING_LLM"), True),
        turn_understanding_timeout_ms=_parse_int(
            get("TURN_UNDERSTANDING_TIMEOUT_MS"), DEFAULT_TURN_UNDERSTANDING_TIMEOUT_MS, 200
        ),
        verifier_mode=verifier_mode,
        trusted_proxies=_parse_trusted_proxies(get("TRUSTED_PROXIES")),
        semantic_cache_threshold=_parse_float(
            get("SEMANTIC_CACHE_THRESHOLD"), DEFAULT_SEMANTIC_CACHE_THRESHOLD, 0.0, 1.0
        ),
        exact_cache_ttl_seconds=_parse_int(
            get("EXACT_CACHE_TTL_SECONDS"), DEFAULT_EXACT_CACHE_TTL_SECONDS, 60
        ),
        update_manifest_url=_clean_str(get("UPDATE_MANIFEST_URL")) or DEFAULT_UPDATE_MANIFEST_URL,
        max_agent_steps=_parse_int(get("MAX_AGENT_STEPS"), DEFAULT_MAX_AGENT_STEPS, 1),
        tool_timeout_ms=_parse_int(get("TOOL_TIMEOUT_MS"), DEFAULT_TOOL_TIMEOUT_MS, 100),
        hot_data_max_total_chars=_parse_int(
            get("HOT_DATA_MAX_TOTAL_CHARS"), DEFAULT_HOT_DATA_MAX_TOTAL_CHARS, 500
        ),
        hot_data_fetch_timeout_ms=_parse_int(
            get("HOT_DATA_FETCH_TIMEOUT_MS"), DEFAULT_HOT_DATA_FETCH_TIMEOUT_MS, 1000
        ),
        hot_data_webhook_secrets={
            "HOT_DATA_WEBHOOK_SECRET": _clean_str(get("HOT_DATA_WEBHOOK_SECRET")),
            "HOT_DATA_WEBHOOK_SECRET_1": _clean_str(get("HOT_DATA_WEBHOOK_SECRET_1")),
            "HOT_DATA_WEBHOOK_SECRET_2": _clean_str(get("HOT_DATA_WEBHOOK_SECRET_2")),
            "HOT_DATA_WEBHOOK_SECRET_3": _clean_str(get("HOT_DATA_WEBHOOK_SECRET_3")),
        },
    )


def load_config() -> AppConfig:
    """Load AppConfig from `.env` + process environment via pydantic-settings."""
    raw = RawEnvSettings()
    return parse_config(raw.model_dump())
