"""Hot-data v2 types, constants, and Pydantic validation schemas (parity with src/hot-data/types.ts)."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.rag.chunker import KbLang

HotDataInputMode = Literal["url", "file", "webhook"]
HotDataDetectedFormat = Literal["csv", "xlsx", "json", "markdown", "text"]
HotDataInjectMode = Literal["always", "keyword", "on-demand"]
HotDataCachePolicy = Literal["versioned", "bypass"]
HotDataUpdateMode = Literal["replace", "prepend"]
WebhookSecretEnvName = Literal[
    "HOT_DATA_WEBHOOK_SECRET",
    "HOT_DATA_WEBHOOK_SECRET_1",
    "HOT_DATA_WEBHOOK_SECRET_2",
    "HOT_DATA_WEBHOOK_SECRET_3",
]

HOT_DATA_INPUT_MODES: tuple[HotDataInputMode, ...] = ("url", "file", "webhook")
HOT_DATA_DETECTED_FORMATS: tuple[HotDataDetectedFormat, ...] = (
    "csv",
    "xlsx",
    "json",
    "markdown",
    "text",
)
HOT_DATA_INJECT_MODES: tuple[HotDataInjectMode, ...] = ("always", "keyword", "on-demand")
HOT_DATA_CACHE_POLICIES: tuple[HotDataCachePolicy, ...] = ("versioned", "bypass")
HOT_DATA_UPDATE_MODES: tuple[HotDataUpdateMode, ...] = ("replace", "prepend")
ALLOWED_WEBHOOK_SECRET_ENVS: tuple[WebhookSecretEnvName, ...] = (
    "HOT_DATA_WEBHOOK_SECRET",
    "HOT_DATA_WEBHOOK_SECRET_1",
    "HOT_DATA_WEBHOOK_SECRET_2",
    "HOT_DATA_WEBHOOK_SECRET_3",
)

DEFAULT_HOT_DATA_VERSION = "h0"
KV_HOT_VERSION_KEY = "meta:hot_version"
DEFAULT_HOT_DATA_MAX_CHARS = 4000
DEFAULT_HOT_DATA_MAX_TOTAL_CHARS = 8000
DEFAULT_HOT_DATA_MAX_ROWS = 80
MAX_HOT_DATA_ROWS = 200
MAX_REMOTE_BODY_BYTES = 256 * 1024  # 256 KB
MAX_FILE_UPLOAD_BYTES = 512 * 1024  # 512 KB
MAX_XLSX_BYTES = 128 * 1024  # 128 KB compressed
MAX_XLSX_UNCOMPRESSED_XML_BYTES = 512 * 1024  # 512 KB per XML entry
MAX_CRON_HOT_DATA_SYNCS_PER_RUN = 10

_HOT_DATA_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,63}$")
_HOT_DATA_TAG_RE = re.compile(r"^[a-z0-9][a-z0-9:_-]{0,31}$")


def validate_hot_data_id(raw_id: str) -> str:
    cleaned = raw_id.strip()
    if not _HOT_DATA_ID_RE.match(cleaned):
        raise ValueError("Hot-data ID must be 2–64 lowercase chars (a-z, 0-9, ., _, -)")
    return cleaned


def is_valid_hot_data_id(raw_id: str) -> bool:
    return bool(_HOT_DATA_ID_RE.match(raw_id.strip()))


class HotDataSourceConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    url: str | None = Field(default=None, max_length=2048)
    use_service_account: bool | None = Field(default=None, alias="useServiceAccount")
    sheet_name: str | None = Field(default=None, alias="sheetName", max_length=120)
    json_path: str | None = Field(default=None, alias="jsonPath", max_length=200)
    max_rows: int | None = Field(default=None, alias="maxRows", ge=1, le=MAX_HOT_DATA_ROWS)
    file_name: str | None = Field(default=None, alias="fileName", max_length=200)
    webhook_enabled: bool | None = Field(default=None, alias="webhookEnabled")
    webhook_adapter: str | None = Field(default=None, alias="webhookAdapter", max_length=64)
    webhook_secret_env: WebhookSecretEnvName | None = Field(default=None, alias="webhookSecretEnv")
    update_mode: HotDataUpdateMode | None = Field(default=None, alias="updateMode")

    @field_validator(
        "url", "sheet_name", "json_path", "file_name", "webhook_adapter", mode="before"
    )
    @classmethod
    def _strip_optional_str(cls, v: Any) -> Any:
        if isinstance(v, str):
            return v.strip()
        return v

    def to_api_dict(self) -> dict[str, Any]:
        return self.model_dump(by_alias=True, exclude_none=True)


class UpsertHotDataSourceInput(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(..., min_length=1, max_length=160)
    policy_id: str = Field(default="public", min_length=1, max_length=64, alias="policyId")
    input_mode: HotDataInputMode = Field(default="url", alias="inputMode")
    tags: list[str] = Field(default_factory=list, max_length=12)
    lang: KbLang = "bilingual"
    inject_mode: HotDataInjectMode = Field(default="always", alias="injectMode")
    trigger_keywords: list[str] = Field(
        default_factory=list, alias="triggerKeywords", max_length=30
    )
    cache_policy: HotDataCachePolicy = Field(default="versioned", alias="cachePolicy")
    source_config: HotDataSourceConfig = Field(
        default_factory=HotDataSourceConfig, alias="sourceConfig"
    )
    priority: int = Field(default=100, ge=1, le=999)
    max_chars: int = Field(default=DEFAULT_HOT_DATA_MAX_CHARS, alias="maxChars", ge=200, le=12000)
    refresh_interval_minutes: int = Field(
        default=15, alias="refreshIntervalMinutes", ge=0, le=10080
    )
    enabled: bool = True
    inline_content: str | None = Field(
        default=None, alias="inlineContent", max_length=MAX_FILE_UPLOAD_BYTES
    )
    sync_now: bool | None = Field(default=None, alias="syncNow")

    @field_validator("name", "policy_id", mode="before")
    @classmethod
    def _strip_name(cls, v: Any) -> Any:
        if isinstance(v, str):
            return v.strip()
        return v

    @field_validator("tags", mode="before")
    @classmethod
    def _validate_tags(cls, v: Any) -> Any:
        if v is None:
            return []
        if not isinstance(v, list):
            raise ValueError("tags must be a list of strings")
        out: list[str] = []
        for item in v:
            if not isinstance(item, str):
                raise ValueError("Invalid tag format")
            clean = item.strip().lower()
            if not _HOT_DATA_TAG_RE.match(clean):
                raise ValueError(f"Invalid tag format: {item}")
            out.append(clean)
        return out

    @field_validator("trigger_keywords", mode="before")
    @classmethod
    def _validate_keywords(cls, v: Any) -> Any:
        if v is None:
            return []
        if not isinstance(v, list):
            raise ValueError("triggerKeywords must be a list of strings")
        out: list[str] = []
        for item in v:
            if not isinstance(item, str):
                raise ValueError("Invalid keyword")
            clean = item.strip()
            if not clean or len(clean) > 80:
                raise ValueError("Each trigger keyword must be 1–80 chars")
            out.append(clean)
        return out


class PreviewHotDataInput(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    url: str | None = Field(default=None, min_length=1, max_length=2048)
    use_service_account: bool | None = Field(default=None, alias="useServiceAccount")
    file_name: str | None = Field(default=None, alias="fileName", max_length=200)
    content_base64: str | None = Field(
        default=None,
        alias="contentBase64",
        max_length=math.ceil((MAX_FILE_UPLOAD_BYTES * 4) / 3) + 64,
    )
    text: str | None = Field(default=None, max_length=MAX_FILE_UPLOAD_BYTES)
    sheet_name: str | None = Field(default=None, alias="sheetName", max_length=120)
    json_path: str | None = Field(default=None, alias="jsonPath", max_length=200)
    max_rows: int | None = Field(default=None, alias="maxRows", ge=1, le=MAX_HOT_DATA_ROWS)
    max_chars: int | None = Field(default=None, alias="maxChars", ge=200, le=12000)

    @field_validator("url", "file_name", "sheet_name", "json_path", mode="before")
    @classmethod
    def _strip_optional(cls, v: Any) -> Any:
        if isinstance(v, str):
            trimmed = v.strip()
            return trimmed if trimmed else None
        return v

    @model_validator(mode="after")
    def _require_one_source(self) -> PreviewHotDataInput:
        if not (self.url or self.content_base64 or self.text is not None):
            raise ValueError("Provide one of url, contentBase64, or text to preview")
        return self


@dataclass(slots=True)
class HotDataSource:
    id: str
    name: str
    input_mode: HotDataInputMode
    detected_format: HotDataDetectedFormat
    tags: list[str]
    lang: KbLang
    inject_mode: HotDataInjectMode
    trigger_keywords: list[str]
    cache_policy: HotDataCachePolicy
    source_config: HotDataSourceConfig
    priority: int
    max_chars: int
    refresh_interval_minutes: int
    enabled: bool
    cached_content: str
    content_hash: str
    row_count: int
    last_checked_at: str | None
    last_synced_at: str | None
    last_sync_origin: str | None
    last_error: str | None
    last_error_at: str | None
    created_at: str
    updated_at: str
    policy_id: str = "public"

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "policyId": self.policy_id,
            "inputMode": self.input_mode,
            "detectedFormat": self.detected_format,
            "tags": list(self.tags),
            "lang": self.lang,
            "injectMode": self.inject_mode,
            "triggerKeywords": list(self.trigger_keywords),
            "cachePolicy": self.cache_policy,
            "sourceConfig": self.source_config.to_api_dict(),
            "priority": self.priority,
            "maxChars": self.max_chars,
            "refreshIntervalMinutes": self.refresh_interval_minutes,
            "enabled": self.enabled,
            "cachedContent": self.cached_content,
            "contentHash": self.content_hash,
            "rowCount": self.row_count,
            "lastCheckedAt": self.last_checked_at,
            "lastSyncedAt": self.last_synced_at,
            "lastSyncOrigin": self.last_sync_origin,
            "lastError": self.last_error,
            "lastErrorAt": self.last_error_at,
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
        }

    def to_summary_dict(self) -> dict[str, Any]:
        data = self.to_api_dict()
        cached = data.pop("cachedContent")
        data["cachedChars"] = len(cached)
        return data


@dataclass(slots=True)
class ParsedHotDataResult:
    detected_format: HotDataDetectedFormat
    content: str
    row_count: int
    truncated: bool


@dataclass(slots=True)
class HotDataSyncResult:
    id: str
    ok: bool
    changed: bool
    hot_version: str
    detected_format: HotDataDetectedFormat | None = None
    chars: int | None = None
    row_count: int | None = None
    error: str | None = None
    adapter: str | None = None

    def to_api_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "ok": self.ok,
            "changed": self.changed,
            "hotVersion": self.hot_version,
        }
        if self.detected_format is not None:
            out["detectedFormat"] = self.detected_format
        if self.chars is not None:
            out["chars"] = self.chars
        if self.row_count is not None:
            out["rowCount"] = self.row_count
        if self.error is not None:
            out["error"] = self.error
        if self.adapter is not None:
            out["adapter"] = self.adapter
        return out


@dataclass(slots=True)
class ResolvedHotDataItem:
    id: str
    name: str
    tags: list[str]
    updated_at: str
    content: str
    reason: Literal["always", "keyword", "kb_ref"] = "always"


@dataclass(slots=True)
class HotDataCatalogEntry:
    id: str
    name: str
    tags: list[str]


@dataclass(slots=True)
class ResolvedHotDataContext:
    items: list[ResolvedHotDataItem] = field(default_factory=list)
    catalog: list[HotDataCatalogEntry] = field(default_factory=list)
    total_chars: int = 0
