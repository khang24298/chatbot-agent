"""Webhook payload adapters & HMAC/Bearer/Header authentication (parity with webhook-adapters.ts)."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from app.hot_data.parsers import (
    ParseOptions,
    format_matrix_to_markdown,
    parse_json_to_hot_data,
)
from app.hot_data.reader import read_hot_data_from_bytes
from app.hot_data.types import (
    HotDataDetectedFormat,
    HotDataUpdateMode,
    ParsedHotDataResult,
)


def _get_header(headers: Mapping[str, str], name: str) -> str | None:
    target = name.lower()
    for k, v in headers.items():
        if k.lower() == target:
            return v
    return None


@dataclass(slots=True)
class NormalizedWebhookPayload:
    rows: list[list[Any]] | None = None
    raw_content: str | None = None
    format_hint: HotDataDetectedFormat | None = None
    update_mode: HotDataUpdateMode | None = None
    entry_title: str | None = None
    tags: list[str] | None = None


class WebhookPayloadAdapter(Protocol):
    id: str
    description: str

    def can_handle(self, headers: Mapping[str, str], parsed_body: Any) -> bool: ...

    def normalize(
        self,
        headers: Mapping[str, str],
        raw_body: str,
        parsed_body: Any,
    ) -> NormalizedWebhookPayload: ...


class _GoogleAppsScriptAdapter:
    id = "google-apps-script"
    description = "Google Sheets / Apps Script matrix push ({ headers, rows } or { values: [][] })"

    def can_handle(self, headers: Mapping[str, str], parsed_body: Any) -> bool:
        if (_get_header(headers, "x-hotdata-adapter") or "").lower() == "google-apps-script":
            return True
        if not isinstance(parsed_body, dict):
            return False
        if parsed_body.get("source") == "google-sheets":
            return True
        values = parsed_body.get("values")
        if isinstance(values, list) and len(values) > 0 and isinstance(values[0], list):
            return True
        return isinstance(parsed_body.get("headers"), list) and isinstance(
            parsed_body.get("rows"), list
        )

    def normalize(
        self,
        headers: Mapping[str, str],
        raw_body: str,
        parsed_body: Any,
    ) -> NormalizedWebhookPayload:
        if not isinstance(parsed_body, dict):
            raise ValueError("google-apps-script adapter requires a JSON object payload")

        matrix: list[list[Any]]
        values = parsed_body.get("values")
        hdrs = parsed_body.get("headers")
        rows = parsed_body.get("rows")

        if isinstance(values, list) and len(values) > 0 and isinstance(values[0], list):
            matrix = values
        elif isinstance(hdrs, list) and isinstance(rows, list):
            matrix = [hdrs, *rows]
        elif isinstance(rows, list) and len(rows) > 0 and isinstance(rows[0], list):
            matrix = rows
        else:
            raise ValueError(
                "google-apps-script payload must contain `values` (2D array) or `headers` + `rows`"
            )

        raw_tags = parsed_body.get("tags")
        tags = [t for t in raw_tags if isinstance(t, str)] if isinstance(raw_tags, list) else None
        return NormalizedWebhookPayload(
            rows=matrix,
            format_hint="csv",
            update_mode="prepend" if parsed_body.get("mode") == "prepend" else "replace",
            tags=tags,
        )


class _GitHubReleaseAdapter:
    id = "github-release"
    description = (
        "GitHub Release webhook — automatically formats and prepends release notes to changelog"
    )

    def can_handle(self, headers: Mapping[str, str], parsed_body: Any) -> bool:
        if (_get_header(headers, "x-github-event") or "").lower() == "release":
            return True
        return (
            isinstance(parsed_body, dict)
            and isinstance(parsed_body.get("release"), dict)
            and isinstance(parsed_body["release"].get("tag_name"), str)
        )

    def normalize(
        self,
        headers: Mapping[str, str],
        raw_body: str,
        parsed_body: Any,
    ) -> NormalizedWebhookPayload:
        if not isinstance(parsed_body, dict) or not isinstance(parsed_body.get("release"), dict):
            raise ValueError("github-release adapter expects `{ release: { tag_name, body } }`")
        rel = parsed_body["release"]
        tag = str(rel.get("tag_name") or rel.get("name") or "release").strip()
        raw_name = rel.get("name")
        if isinstance(raw_name, str) and raw_name.strip() and raw_name.strip() != tag:
            title = f"{tag} — {raw_name.strip()}"
        else:
            title = tag
        published_at = rel.get("published_at")
        date = (
            published_at[:10]
            if isinstance(published_at, str) and len(published_at) >= 10
            else datetime.now(UTC).strftime("%Y-%m-%d")
        )
        raw_rel_body = rel.get("body")
        body = (
            raw_rel_body.strip()
            if isinstance(raw_rel_body, str) and raw_rel_body.strip()
            else "No release notes provided."
        )
        html_url = rel.get("html_url")
        url_line = (
            f"\nLink: {html_url.strip()}" if isinstance(html_url, str) and html_url.strip() else ""
        )
        return NormalizedWebhookPayload(
            raw_content=f"### {title} ({date})\n{body}{url_line}",
            format_hint="markdown",
            update_mode="prepend",
            entry_title=title,
        )


class _GenericWebhookAdapter:
    id = "generic"
    description = (
        "Universal webhook adapter — accepts raw Markdown/CSV/text or JSON "
        "{ content, rows, data, mode }"
    )

    def can_handle(self, headers: Mapping[str, str], parsed_body: Any) -> bool:
        return True

    def normalize(
        self,
        headers: Mapping[str, str],
        raw_body: str,
        parsed_body: Any,
    ) -> NormalizedWebhookPayload:
        content_type = (_get_header(headers, "content-type") or "").lower()

        if isinstance(parsed_body, dict):
            raw_mode = parsed_body.get("mode")
            mode: HotDataUpdateMode | None = (
                "prepend" if raw_mode == "prepend" else "replace" if raw_mode == "replace" else None
            )
            raw_tags = parsed_body.get("tags")
            tags = (
                [t for t in raw_tags if isinstance(t, str)] if isinstance(raw_tags, list) else None
            )
            raw_fmt = parsed_body.get("format")
            format_hint: HotDataDetectedFormat | None = (
                raw_fmt if raw_fmt in ("csv", "json", "markdown", "text") else None
            )

            if isinstance(parsed_body.get("content"), str):
                return NormalizedWebhookPayload(
                    raw_content=parsed_body["content"],
                    format_hint=format_hint or "markdown",
                    update_mode=mode,
                    tags=tags,
                )
            rows = parsed_body.get("rows")
            if isinstance(rows, list) and len(rows) > 0 and isinstance(rows[0], list):
                return NormalizedWebhookPayload(
                    rows=rows,
                    format_hint="csv",
                    update_mode=mode,
                    tags=tags,
                )
            if "data" in parsed_body and parsed_body["data"] is not None:
                return NormalizedWebhookPayload(
                    raw_content=json.dumps(parsed_body["data"], ensure_ascii=False),
                    format_hint="json",
                    update_mode=mode,
                    tags=tags,
                )
            return NormalizedWebhookPayload(
                raw_content=json.dumps(parsed_body, ensure_ascii=False),
                format_hint="json",
                update_mode=mode,
                tags=tags,
            )

        fmt: HotDataDetectedFormat = "text"
        if "text/csv" in content_type:
            fmt = "csv"
        elif "text/markdown" in content_type:
            fmt = "markdown"
        elif "application/json" in content_type:
            fmt = "json"

        return NormalizedWebhookPayload(raw_content=raw_body, format_hint=fmt)


_GITHUB_RELEASE_ADAPTER = _GitHubReleaseAdapter()
_GOOGLE_APPS_SCRIPT_ADAPTER = _GoogleAppsScriptAdapter()
_GENERIC_WEBHOOK_ADAPTER = _GenericWebhookAdapter()

WEBHOOK_ADAPTER_REGISTRY: tuple[WebhookPayloadAdapter, ...] = (
    _GITHUB_RELEASE_ADAPTER,
    _GOOGLE_APPS_SCRIPT_ADAPTER,
    _GENERIC_WEBHOOK_ADAPTER,
)


def list_webhook_adapters() -> list[dict[str, str]]:
    return [{"id": a.id, "description": a.description} for a in WEBHOOK_ADAPTER_REGISTRY]


def resolve_webhook_adapter(
    preferred_id: str | None,
    headers: Mapping[str, str],
    parsed_body: Any,
) -> WebhookPayloadAdapter:
    pref = (preferred_id or "").strip().lower()
    if pref and pref != "auto":
        for adapter in WEBHOOK_ADAPTER_REGISTRY:
            if adapter.id == pref:
                return adapter
    for adapter in WEBHOOK_ADAPTER_REGISTRY:
        if adapter.can_handle(headers, parsed_body):
            return adapter
    return _GENERIC_WEBHOOK_ADAPTER


def normalize_webhook_to_hot_data(
    *,
    adapter: WebhookPayloadAdapter,
    headers: Mapping[str, str],
    raw_body: str,
    parsed_body: Any,
    parse_options: ParseOptions | None = None,
) -> tuple[ParsedHotDataResult, HotDataUpdateMode | None, list[str] | None]:
    normalized = adapter.normalize(headers, raw_body, parsed_body)

    if normalized.rows is not None:
        content, row_count, truncated = format_matrix_to_markdown(
            normalized.rows,
            max_rows=parse_options.max_rows if parse_options else None,
            max_chars=parse_options.max_chars if parse_options else None,
        )
        return (
            ParsedHotDataResult(
                detected_format="csv",
                content=content,
                row_count=row_count,
                truncated=truncated,
            ),
            normalized.update_mode,
            normalized.tags,
        )

    raw_text = normalized.raw_content or ""
    if normalized.format_hint == "json":
        return (
            parse_json_to_hot_data(raw_text, parse_options),
            normalized.update_mode,
            normalized.tags,
        )

    parsed = read_hot_data_from_bytes(
        raw_text.encode("utf-8"),
        format_hint=normalized.format_hint,
        parse_options=parse_options,
    )
    return parsed, normalized.update_mode, normalized.tags


def compute_hmac_sha256_hex(secret: str, payload: str) -> str:
    return hmac.new(
        secret.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


@dataclass(slots=True)
class WebhookAuthResult:
    ok: bool
    method: Literal["bearer", "header", "hmac"] | None = None
    reason: str | None = None


def verify_webhook_auth(
    *,
    headers: Mapping[str, str],
    raw_body: str,
    expected_secret: str | None,
) -> WebhookAuthResult:
    expected = (expected_secret or "").strip()
    if not expected:
        return WebhookAuthResult(
            ok=False,
            reason="Webhook secret env var is not configured on this server",
        )

    # 1. HMAC-SHA256 signature headers
    sig_header = _get_header(headers, "x-hotdata-signature") or _get_header(
        headers, "x-hub-signature-256"
    )
    if sig_header:
        cleaned = re.sub(r"^sha256=", "", sig_header.strip(), flags=re.IGNORECASE).lower()
        computed = compute_hmac_sha256_hex(expected, raw_body)
        if hmac.compare_digest(cleaned.encode("utf-8"), computed.encode("utf-8")):
            return WebhookAuthResult(ok=True, method="hmac")
        return WebhookAuthResult(ok=False, reason="Invalid HMAC-SHA256 webhook signature")

    # 2. X-Webhook-Secret header
    header_secret = (_get_header(headers, "x-webhook-secret") or "").strip()
    if header_secret:
        if hmac.compare_digest(header_secret.encode("utf-8"), expected.encode("utf-8")):
            return WebhookAuthResult(ok=True, method="header")
        return WebhookAuthResult(ok=False, reason="Invalid X-Webhook-Secret header")

    # 3. Authorization: Bearer <secret>
    auth = (_get_header(headers, "authorization") or "").strip()
    if auth and re.match(r"^bearer\s+", auth, re.IGNORECASE):
        token = re.sub(r"^bearer\s+", "", auth, flags=re.IGNORECASE).strip()
        if hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8")):
            return WebhookAuthResult(ok=True, method="bearer")
        return WebhookAuthResult(ok=False, reason="Invalid Bearer webhook token")

    return WebhookAuthResult(
        ok=False,
        reason=(
            "Missing webhook credentials "
            "(provide Authorization: Bearer, X-Webhook-Secret, or X-HotData-Signature)"
        ),
    )
