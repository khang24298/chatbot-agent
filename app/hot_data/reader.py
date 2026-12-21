"""Unified HTTPS link & uploaded bytes reader for Hot-Data v2 (parity with src/hot-data/reader.ts)."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

import httpx

from app.hot_data.parsers import (
    NormalizedHotDataUrl,
    ParseOptions,
    assert_safe_hot_data_url,
    detect_format_from_metadata_and_bytes,
    normalize_hot_data_url,
    parse_csv_to_hot_data,
    parse_json_to_hot_data,
    parse_text_to_hot_data,
    parse_xlsx_to_hot_data,
)
from app.hot_data.types import (
    MAX_FILE_UPLOAD_BYTES,
    MAX_REMOTE_BODY_BYTES,
    HotDataDetectedFormat,
    ParsedHotDataResult,
)
from app.rag.gdrive_auth import resolve_gdrive_auth

DEFAULT_HOT_DATA_FETCH_TIMEOUT_MS = 5000

__all__ = [
    "DEFAULT_HOT_DATA_FETCH_TIMEOUT_MS",
    "NormalizedHotDataUrl",
    "ReadUrlResult",
    "assert_safe_hot_data_url",
    "normalize_hot_data_url",
    "read_hot_data_from_bytes",
    "read_hot_data_from_url",
]


@dataclass(slots=True)
class ReadUrlResult(ParsedHotDataResult):
    fetch_url: str = ""


def read_hot_data_from_bytes(
    data: bytes,
    *,
    content_type: str | None = None,
    file_name: str | None = None,
    url: str | None = None,
    format_hint: HotDataDetectedFormat | None = None,
    parse_options: ParseOptions | None = None,
    max_bytes: int = MAX_FILE_UPLOAD_BYTES,
) -> ParsedHotDataResult:
    if len(data) > max_bytes:
        raise ValueError(
            f"Payload ({round(len(data) / 1024)} KB) exceeds {round(max_bytes / 1024)} KB limit"
        )

    detected_fmt, detected_delim = detect_format_from_metadata_and_bytes(
        data,
        content_type=content_type,
        file_name=file_name,
        url=url,
        format_hint=format_hint,
    )

    if detected_fmt == "xlsx":
        return parse_xlsx_to_hot_data(data, parse_options)

    text = data.decode("utf-8", errors="replace")

    if detected_fmt == "csv":
        base = parse_options or ParseOptions()
        opts = ParseOptions(
            max_rows=base.max_rows,
            max_chars=base.max_chars,
            sheet_name=base.sheet_name,
            json_path=base.json_path,
            delimiter=detected_delim or base.delimiter or ",",
        )
        return parse_csv_to_hot_data(text, opts)

    if detected_fmt == "json":
        return parse_json_to_hot_data(text, parse_options)

    return parse_text_to_hot_data(
        text,
        "markdown" if detected_fmt == "markdown" else "text",
        parse_options,
    )


async def read_hot_data_from_url(
    url: str,
    *,
    use_service_account: bool = False,
    service_account_email: str | None = None,
    private_key_pem: str | None = None,
    api_key: str | None = None,
    timeout_ms: int = DEFAULT_HOT_DATA_FETCH_TIMEOUT_MS,
    parse_options: ParseOptions | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> ReadUrlResult:
    normalized = normalize_hot_data_url(url, use_service_account=use_service_account)
    headers: dict[str, str] = {"User-Agent": "local-mcp-support-agent/hot-data"}
    target_url = normalized.fetch_url

    if normalized.is_google_drive_api:
        cred = await resolve_gdrive_auth(
            service_account_email=service_account_email,
            private_key_pem=private_key_pem,
            api_key=api_key,
            http_client=http_client,
        )
        headers.update(cred.headers)
        if cred.query_params:
            parts = urlsplit(target_url)
            qs = parse_qs(parts.query, keep_blank_values=True)
            for k, v in cred.query_params.items():
                qs[k] = [v]
            target_url = urlunsplit(
                (parts.scheme, parts.netloc, parts.path, urlencode(qs, doseq=True), parts.fragment)
            )

    timeout_sec = max(1.0, timeout_ms / 1000.0)
    own_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=timeout_sec, follow_redirects=True)

    try:
        try:
            response = await client.get(
                target_url,
                headers=headers,
                follow_redirects=True,
                timeout=timeout_sec,
            )
        except Exception as exc:
            raise ValueError(f"Hot-Data fetch failed: {exc}") from exc

        if response.status_code < 200 or response.status_code >= 300:
            reason = response.reason_phrase or ""
            raise ValueError(f"Hot-Data URL returned HTTP {response.status_code} {reason}".strip())

        content_length = response.headers.get("content-length")
        if content_length:
            try:
                declared = int(content_length, 10)
            except ValueError:
                declared = 0
            if declared > MAX_REMOTE_BODY_BYTES:
                raise ValueError(
                    f"Remote response ({round(declared / 1024)} KB) exceeds "
                    f"{round(MAX_REMOTE_BODY_BYTES / 1024)} KB limit"
                )

        body = response.content
        if len(body) > MAX_REMOTE_BODY_BYTES:
            raise ValueError(
                f"Remote response exceeds {round(MAX_REMOTE_BODY_BYTES / 1024)} KB limit"
            )

        content_type = response.headers.get("content-type")
        if (
            normalized.format_hint == "csv"
            and content_type is not None
            and "text/html" in content_type.lower()
        ):
            raise ValueError(
                "Google Sheet returned HTML instead of CSV — check that the sheet is shared "
                "'Anyone with the link can view' or enable Service Account."
            )

        parsed = read_hot_data_from_bytes(
            body,
            content_type=content_type,
            url=target_url,
            format_hint=normalized.format_hint,
            parse_options=parse_options,
            max_bytes=MAX_REMOTE_BODY_BYTES,
        )
        return ReadUrlResult(
            detected_format=parsed.detected_format,
            content=parsed.content,
            row_count=parsed.row_count,
            truncated=parsed.truncated,
            fetch_url=normalized.fetch_url,
        )
    finally:
        if own_client:
            await client.aclose()
