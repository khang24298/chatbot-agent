"""Hot-data parsers: URL norm, SSRF guard, RFC-4180 CSV/TSV, .xlsx ZIP+XML, JSONPath -> Markdown."""

from __future__ import annotations

import html
import io
import json
import math
import re
import zipfile
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import parse_qs, quote, urlencode, urlsplit, urlunsplit

from app.hot_data.types import (
    DEFAULT_HOT_DATA_MAX_CHARS,
    DEFAULT_HOT_DATA_MAX_ROWS,
    MAX_XLSX_BYTES,
    MAX_XLSX_UNCOMPRESSED_XML_BYTES,
    HotDataDetectedFormat,
    ParsedHotDataResult,
)

_PRIVATE_HOST_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^localhost$", re.IGNORECASE),
    re.compile(r"\.local$", re.IGNORECASE),
    re.compile(r"\.internal$", re.IGNORECASE),
    re.compile(r"^127\."),
    re.compile(r"^10\."),
    re.compile(r"^192\.168\."),
    re.compile(r"^169\.254\."),
    re.compile(r"^0\."),
    re.compile(r"^172\.(1[6-9]|2\d|3[0-1])\."),
    re.compile(r"^\[?::1\]?$"),
    re.compile(r"^\[?fc", re.IGNORECASE),
    re.compile(r"^\[?fd", re.IGNORECASE),
    re.compile(r"^\[?fe80:", re.IGNORECASE),
)

_GSHEET_RE = re.compile(
    r"^https://docs\.google\.com/spreadsheets/d/([a-zA-Z0-9_-]{10,})(?:/|$)",
    re.IGNORECASE,
)
_GPUB_PATH_RE = re.compile(r"/spreadsheets/d/e/[^/]+/pub(html)?$", re.IGNORECASE)
_GDRIVE_FILE_RE = re.compile(
    r"^https://drive\.google\.com/file/d/([a-zA-Z0-9_-]{10,})(?:/|$)",
    re.IGNORECASE,
)
_GH_BLOB_RE = re.compile(
    r"^https://github\.com/([^/]+)/([^/]+)/blob/([^/]+)/(.+)$",
    re.IGNORECASE,
)
_GID_HASH_RE = re.compile(r"gid=(\d+)")

_SI_RE = re.compile(r"<si\b[^>]*>([\s\S]*?)</si>")
_T_RE = re.compile(r"<t\b[^>]*>([\s\S]*?)</t>")
_SHEET_RE = re.compile(r'<sheet\b[^>]*name="([^"]+)"[^>]*sheetId="(\d+)"')
_ROW_RE = re.compile(r"<row\b[^>]*>([\s\S]*?)</row>")
_CELL_RE = re.compile(r"<c\b([^>]*)>([\s\S]*?)</c>")
_REF_RE = re.compile(r'\br="([A-Z]+)\d+"')
_TYPE_RE = re.compile(r'\bt="([^"]+)"')
_V_RE = re.compile(r"<v\b[^>]*>([\s\S]*?)</v>")


@dataclass(slots=True)
class ParseOptions:
    max_rows: int | None = None
    max_chars: int | None = None
    sheet_name: str | None = None
    json_path: str | None = None
    delimiter: str | None = None


@dataclass(slots=True)
class NormalizedHotDataUrl:
    fetch_url: str
    is_google_drive_api: bool
    google_file_id: str | None = None
    format_hint: HotDataDetectedFormat | None = None


def assert_safe_hot_data_url(raw_url: str) -> str:
    """Validate that a remote Hot-Data URL is HTTPS and not localhost/private/link-local."""
    trimmed = raw_url.strip()
    parsed = urlsplit(trimmed)
    if not parsed.scheme or not parsed.netloc:
        raise ValueError("Invalid URL format")

    if parsed.scheme.lower() != "https":
        raise ValueError("Only https:// URLs are allowed for Hot-Data sources")

    host = (parsed.hostname or "").lower()
    if not host or any(pat.search(host) for pat in _PRIVATE_HOST_PATTERNS):
        raise ValueError(f"Blocked private or disallowed host: {host}")

    return trimmed


def normalize_hot_data_url(
    raw_url: str,
    use_service_account: bool = False,
) -> NormalizedHotDataUrl:
    """Normalize Google Sheets, Google Drive, and GitHub blob URLs to direct download URLs."""
    href = assert_safe_hot_data_url(raw_url)
    parsed = urlsplit(href)

    # 1. Google Sheets standard edit/view URL
    gsheet_match = _GSHEET_RE.match(href)
    if gsheet_match and "/spreadsheets/d/e/" not in href:
        spreadsheet_id = gsheet_match.group(1)
        qs = parse_qs(parsed.query)
        gid_from_query = qs.get("gid", [None])[0]
        gid_hash_match = _GID_HASH_RE.search(parsed.fragment or "")
        gid_from_hash = gid_hash_match.group(1) if gid_hash_match else None
        gid = gid_from_query or gid_from_hash or "0"

        if use_service_account:
            return NormalizedHotDataUrl(
                fetch_url=(
                    f"https://www.googleapis.com/drive/v3/files/"
                    f"{quote(spreadsheet_id, safe='')}/export?mimeType=text/csv"
                ),
                is_google_drive_api=True,
                google_file_id=spreadsheet_id,
                format_hint="csv",
            )

        return NormalizedHotDataUrl(
            fetch_url=(
                f"https://docs.google.com/spreadsheets/d/"
                f"{quote(spreadsheet_id, safe='')}/export?format=csv&gid={quote(gid, safe='')}"
            ),
            is_google_drive_api=False,
            google_file_id=spreadsheet_id,
            format_hint="csv",
        )

    # 2. Google Sheets published-to-web URL: .../d/e/<PUB_ID>/pubhtml -> output=csv
    if (parsed.hostname or "").lower() == "docs.google.com" and _GPUB_PATH_RE.search(parsed.path):
        new_path = re.sub(r"/pubhtml$", "/pub", parsed.path, flags=re.IGNORECASE)
        qs = parse_qs(parsed.query, keep_blank_values=True)
        if "output" not in qs:
            qs["output"] = ["csv"]
        new_query = urlencode(qs, doseq=True)
        rewritten = urlunsplit((parsed.scheme, parsed.netloc, new_path, new_query, parsed.fragment))
        return NormalizedHotDataUrl(
            fetch_url=rewritten,
            is_google_drive_api=False,
            format_hint="csv",
        )

    # 3. Google Drive file share link
    gdrive_match = _GDRIVE_FILE_RE.match(href)
    if gdrive_match:
        file_id = gdrive_match.group(1)
        if use_service_account:
            return NormalizedHotDataUrl(
                fetch_url=(
                    f"https://www.googleapis.com/drive/v3/files/{quote(file_id, safe='')}?alt=media"
                ),
                is_google_drive_api=True,
                google_file_id=file_id,
            )
        return NormalizedHotDataUrl(
            fetch_url=f"https://drive.google.com/uc?export=download&id={quote(file_id, safe='')}",
            is_google_drive_api=False,
            google_file_id=file_id,
        )

    # 4. GitHub blob URL -> raw.githubusercontent.com
    gh_match = _GH_BLOB_RE.match(href)
    if gh_match:
        owner, repo, branch, file_path = gh_match.groups()
        return NormalizedHotDataUrl(
            fetch_url=f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{file_path}",
            is_google_drive_api=False,
        )

    return NormalizedHotDataUrl(fetch_url=href, is_google_drive_api=False)


def _clamp_max_chars(value: int | None) -> int:
    if value is None or not math.isfinite(value) or value <= 0:
        return DEFAULT_HOT_DATA_MAX_CHARS
    return max(200, min(12000, int(value)))


def _clamp_max_rows(value: int | None) -> int:
    if value is None or not math.isfinite(value) or value <= 0:
        return DEFAULT_HOT_DATA_MAX_ROWS
    return max(1, min(200, int(value)))


def truncate_hot_content(
    text: str,
    max_chars: int,
    extra_rows_remaining: int = 0,
) -> tuple[str, bool]:
    normalized = re.sub(r"\r\n?", "\n", text)
    normalized = re.sub(r"\n{3,}", "\n\n", normalized).strip()
    if len(normalized) <= max_chars and extra_rows_remaining <= 0:
        return normalized, False

    footer = (
        f"\n\n... [truncated: {extra_rows_remaining} more rows]"
        if extra_rows_remaining > 0
        else "\n\n... [truncated]"
    )
    budget = max(64, max_chars - len(footer))
    sliced = normalized[:budget].rstrip() if len(normalized) > budget else normalized
    return f"{sliced}{footer}", True


def _escape_md_cell(cell: Any) -> str:
    raw = "" if cell is None else str(cell)
    cleaned = re.sub(r"\r\n?", " ", raw)
    cleaned = cleaned.replace("\n", " ").replace("|", "\\|")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def format_matrix_to_markdown(
    matrix: list[list[Any]],
    *,
    max_rows: int | None = None,
    max_chars: int | None = None,
) -> tuple[str, int, bool]:
    """Format a 2D matrix into a compact Markdown table, dropping empty rows/trailing columns."""
    clamped_rows = _clamp_max_rows(max_rows)
    clamped_chars = _clamp_max_chars(max_chars)

    non_empty_rows = [[_escape_md_cell(cell) for cell in row] for row in matrix]
    non_empty_rows = [row for row in non_empty_rows if any(len(c) > 0 for c in row)]
    if not non_empty_rows:
        return "", 0, False

    col_count = 0
    for row in non_empty_rows:
        for c in range(len(row) - 1, col_count - 1, -1):
            if len(row[c]) > 0:
                col_count = c + 1
                break
    if col_count == 0:
        return "", 0, False

    header = non_empty_rows[0]
    data_rows = non_empty_rows[1:]
    kept_data_rows = data_rows[:clamped_rows]
    extra_rows = max(0, len(data_rows) - len(kept_data_rows))

    def pad_row(r: list[str]) -> list[str]:
        return [r[i] if i < len(r) else "" for i in range(col_count)]

    lines = [
        f"| {' | '.join(pad_row(header))} |",
        f"| {' | '.join(['---'] * col_count)} |",
    ]
    for row in kept_data_rows:
        lines.append(f"| {' | '.join(pad_row(row))} |")

    content, truncated = truncate_hot_content("\n".join(lines), clamped_chars, extra_rows)
    return content, len(kept_data_rows), truncated


def parse_delimited_text(
    input_text: str,
    delimiter: str = ",",
    max_rows_to_parse: int = 250,
) -> list[list[str]]:
    """RFC-4180 CSV/TSV parser supporting UTF-8 Vietnamese, quoted commas/newlines, escaped quotes."""
    text = input_text.lstrip("\ufeff")
    rows: list[list[str]] = []
    row: list[str] = []
    field_chars: list[str] = []
    in_quotes = False
    i = 0
    n = len(text)

    while i < n:
        ch = text[i]
        if in_quotes:
            if ch == '"':
                if i + 1 < n and text[i + 1] == '"':
                    field_chars.append('"')
                    i += 2
                    continue
                in_quotes = False
            else:
                field_chars.append(ch)
            i += 1
            continue

        if ch == '"' and not field_chars:
            in_quotes = True
            i += 1
            continue

        if ch == delimiter:
            row.append("".join(field_chars))
            field_chars = []
            i += 1
            continue

        if ch in ("\r", "\n"):
            if ch == "\r" and i + 1 < n and text[i + 1] == "\n":
                i += 1
            row.append("".join(field_chars))
            rows.append(row)
            row = []
            field_chars = []
            if len(rows) >= max_rows_to_parse + 1:
                break
            i += 1
            continue

        field_chars.append(ch)
        i += 1

    if field_chars or row:
        row.append("".join(field_chars))
        rows.append(row)

    return rows


def parse_csv_to_hot_data(
    input_text: str,
    options: ParseOptions | None = None,
) -> ParsedHotDataResult:
    opts = options or ParseOptions()
    delimiter = opts.delimiter or ","
    max_rows = _clamp_max_rows(opts.max_rows)
    matrix = parse_delimited_text(input_text, delimiter, max_rows + 20)
    content, row_count, truncated = format_matrix_to_markdown(
        matrix,
        max_rows=max_rows,
        max_chars=opts.max_chars,
    )
    return ParsedHotDataResult(
        detected_format="csv",
        content=content,
        row_count=row_count,
        truncated=truncated,
    )


def _extract_json_path(data: Any, path: str | None) -> tuple[bool, Any]:
    if not path or not path.strip():
        return True, data
    cleaned = re.sub(r"^\$\.?", "", path.strip())
    segments = [s.strip() for s in cleaned.split(".") if s.strip()]
    current: Any = data
    for seg in segments:
        if current is None:
            return False, None
        if isinstance(current, list):
            try:
                idx = int(seg, 10)
            except ValueError:
                return False, None
            if idx < 0 or idx >= len(current):
                return False, None
            current = current[idx]
        elif isinstance(current, dict):
            if seg not in current:
                return False, None
            current = current[seg]
        else:
            return False, None
    return True, current


def _format_object_compact(value: Any, indent: int = 0, depth: int = 0) -> str:
    pad = "  " * indent
    if value is None:
        return f"{pad}null"
    if isinstance(value, bool):
        return f"{pad}{'true' if value else 'false'}"
    if not isinstance(value, (dict, list)):
        return f"{pad}{value}"
    if depth >= 4:
        return f"{pad}{json.dumps(value, ensure_ascii=False)}"

    if isinstance(value, list):
        lines: list[str] = []
        for item in value:
            if isinstance(item, (dict, list)):
                lines.append(f"{pad}-\n{_format_object_compact(item, indent + 1, depth + 1)}")
            else:
                lines.append(f"{pad}- {item}")
        return "\n".join(lines)

    lines = []
    for k, v in value.items():
        if isinstance(v, (dict, list)):
            lines.append(f"{pad}{k}:\n{_format_object_compact(v, indent + 1, depth + 1)}")
        elif isinstance(v, bool):
            lines.append(f"{pad}{k}: {'true' if v else 'false'}")
        else:
            lines.append(f"{pad}{k}: {v}")
    return "\n".join(lines)


def parse_json_to_hot_data(
    input_data: str | Any,
    options: ParseOptions | None = None,
) -> ParsedHotDataResult:
    opts = options or ParseOptions()
    max_rows = _clamp_max_rows(opts.max_rows)
    max_chars = _clamp_max_chars(opts.max_chars)

    parsed = json.loads(input_data) if isinstance(input_data, str) else input_data
    found, target = _extract_json_path(parsed, opts.json_path)
    if not found:
        raise ValueError(f'jsonPath "{opts.json_path}" not found in JSON payload')

    # Array of flat objects -> compact Markdown table
    if (
        isinstance(target, list)
        and len(target) > 0
        and all(isinstance(item, dict) for item in target)
    ):
        keys: list[str] = []
        seen: set[str] = set()
        for item in target[:max_rows]:
            for key in item:
                if key not in seen:
                    seen.add(key)
                    keys.append(key)
        matrix: list[list[Any]] = [keys]
        for item in target:
            row: list[Any] = []
            for k in keys:
                v = item.get(k)
                if isinstance(v, (dict, list)):
                    row.append(json.dumps(v, ensure_ascii=False))
                elif isinstance(v, bool):
                    row.append("true" if v else "false")
                else:
                    row.append(v)
            matrix.append(row)
        content, row_count, truncated = format_matrix_to_markdown(
            matrix, max_rows=max_rows, max_chars=max_chars
        )
        return ParsedHotDataResult(
            detected_format="json",
            content=content,
            row_count=row_count,
            truncated=truncated,
        )

    # Array of arrays -> Markdown table
    if isinstance(target, list) and len(target) > 0 and isinstance(target[0], list):
        content, row_count, truncated = format_matrix_to_markdown(
            target, max_rows=max_rows, max_chars=max_chars
        )
        return ParsedHotDataResult(
            detected_format="json",
            content=content,
            row_count=row_count,
            truncated=truncated,
        )

    compact = _format_object_compact(target)
    content, truncated = truncate_hot_content(compact, max_chars)
    return ParsedHotDataResult(
        detected_format="json",
        content=content,
        row_count=len(target) if isinstance(target, list) else 1,
        truncated=truncated,
    )


def parse_text_to_hot_data(
    input_text: str,
    fmt: Literal["markdown", "text"] = "markdown",
    options: ParseOptions | None = None,
) -> ParsedHotDataResult:
    opts = options or ParseOptions()
    max_chars = _clamp_max_chars(opts.max_chars)
    content, truncated = truncate_hot_content(input_text, max_chars)
    line_count = len(content.split("\n")) if content else 0
    return ParsedHotDataResult(
        detected_format=fmt,
        content=content,
        row_count=line_count,
        truncated=truncated,
    )


def _read_zip_text_bounded(zf: zipfile.ZipFile, name: str) -> str:
    info = zf.getinfo(name)
    if info.file_size > MAX_XLSX_UNCOMPRESSED_XML_BYTES:
        raise ValueError(
            f'Excel XML entry "{name}" exceeds '
            f"{round(MAX_XLSX_UNCOMPRESSED_XML_BYTES / 1024)} KB safety limit."
        )
    with zf.open(info, "r") as stream:
        raw = stream.read(MAX_XLSX_UNCOMPRESSED_XML_BYTES + 1)
        if len(raw) > MAX_XLSX_UNCOMPRESSED_XML_BYTES:
            raise ValueError(
                f"Excel XML entry exceeds "
                f"{round(MAX_XLSX_UNCOMPRESSED_XML_BYTES / 1024)} KB safety limit. "
                "Export as CSV for larger sheets."
            )
    return raw.decode("utf-8", errors="replace")


def _parse_shared_strings_xml(xml: str) -> list[str]:
    strings: list[str] = []
    for si_match in _SI_RE.finditer(xml):
        inner = si_match.group(1)
        parts = [html.unescape(t.group(1)) for t in _T_RE.finditer(inner)]
        strings.append("".join(parts))
    return strings


def _col_letters_to_index(letters: str) -> int:
    idx = 0
    for ch in letters:
        idx = idx * 26 + (ord(ch) - 64)
    return max(0, idx - 1)


def _resolve_worksheet_entry_name(
    names: set[str],
    workbook_xml: str | None,
    sheet_name: str | None,
) -> str:
    if workbook_xml and sheet_name:
        target = sheet_name.strip().lower()
        for idx, m in enumerate(_SHEET_RE.finditer(workbook_xml), start=1):
            if html.unescape(m.group(1)).lower() == target:
                candidate = f"xl/worksheets/sheet{idx}.xml"
                if candidate in names:
                    return candidate

    if "xl/worksheets/sheet1.xml" in names:
        return "xl/worksheets/sheet1.xml"

    for name in sorted(names):
        if re.match(r"^xl/worksheets/sheet\d+\.xml$", name, re.IGNORECASE):
            return name

    raise ValueError("No worksheet found inside .xlsx archive")


def parse_xlsx_to_hot_data(
    data: bytes,
    options: ParseOptions | None = None,
) -> ParsedHotDataResult:
    """Lightweight ZIP+XML .xlsx parser with 128 KB compressed & 512 KB XML safety caps."""
    if len(data) > MAX_XLSX_BYTES:
        raise ValueError(
            f"Excel .xlsx file ({round(len(data) / 1024)} KB) exceeds "
            f"{round(MAX_XLSX_BYTES / 1024)} KB safety limit. Export as CSV for larger sheets."
        )

    opts = options or ParseOptions()
    max_rows = _clamp_max_rows(opts.max_rows)

    try:
        zf = zipfile.ZipFile(io.BytesIO(data), "r")
    except zipfile.BadZipFile as exc:
        raise ValueError("Invalid .xlsx archive: missing ZIP central directory") from exc

    with zf:
        names = set(zf.namelist())
        shared_xml = (
            _read_zip_text_bounded(zf, "xl/sharedStrings.xml")
            if "xl/sharedStrings.xml" in names
            else None
        )
        workbook_xml = (
            _read_zip_text_bounded(zf, "xl/workbook.xml") if "xl/workbook.xml" in names else None
        )
        shared_strings = _parse_shared_strings_xml(shared_xml) if shared_xml else []
        sheet_path = _resolve_worksheet_entry_name(names, workbook_xml, opts.sheet_name)
        sheet_xml = _read_zip_text_bounded(zf, sheet_path)

    matrix: list[list[str]] = []
    total_rows_seen = 0

    for row_match in _ROW_RE.finditer(sheet_xml):
        total_rows_seen += 1
        if len(matrix) >= max_rows + 2:
            break

        row_body = row_match.group(1)
        row_cells: list[str] = []
        for cell_match in _CELL_RE.finditer(row_body):
            attrs = cell_match.group(1)
            body = cell_match.group(2)
            ref_match = _REF_RE.search(attrs)
            type_match = _TYPE_RE.search(attrs)
            col_idx = _col_letters_to_index(ref_match.group(1)) if ref_match else len(row_cells)
            cell_type = type_match.group(1) if type_match else ""

            val = ""
            if cell_type == "inlineStr":
                t_match = _T_RE.search(body)
                val = html.unescape(t_match.group(1)) if t_match else ""
            else:
                v_match = _V_RE.search(body)
                raw_val = html.unescape(v_match.group(1)) if v_match else ""
                if cell_type == "s":
                    try:
                        s_idx = int(raw_val, 10)
                        val = shared_strings[s_idx] if 0 <= s_idx < len(shared_strings) else ""
                    except ValueError:
                        val = ""
                elif cell_type == "b":
                    val = "TRUE" if raw_val == "1" else "FALSE"
                else:
                    val = raw_val

            while len(row_cells) <= col_idx:
                row_cells.append("")
            row_cells[col_idx] = val

        if any(c.strip() for c in row_cells):
            matrix.append(row_cells)

    content, row_count, truncated = format_matrix_to_markdown(
        matrix, max_rows=max_rows, max_chars=opts.max_chars
    )
    return ParsedHotDataResult(
        detected_format="xlsx",
        content=content,
        row_count=row_count,
        truncated=truncated or total_rows_seen > max_rows + 2,
    )


def is_zip_magic_bytes(data: bytes) -> bool:
    return len(data) >= 4 and data[:4] == b"PK\x03\x04"


def detect_format_from_metadata_and_bytes(
    data: bytes,
    *,
    content_type: str | None = None,
    file_name: str | None = None,
    url: str | None = None,
    format_hint: HotDataDetectedFormat | None = None,
) -> tuple[HotDataDetectedFormat, str | None]:
    if is_zip_magic_bytes(data):
        return "xlsx", None
    if format_hint is not None:
        return format_hint, None

    ct = (content_type or "").lower()
    hint_name = f"{file_name or ''} {url or ''}".lower()

    if "spreadsheetml" in ct or re.search(r"\.xlsx(\b|\?|$)", hint_name):
        return "xlsx", None
    if "tab-separated-values" in ct or re.search(r"\.tsv(\b|\?|$)", hint_name):
        return "csv", "\t"
    if (
        "text/csv" in ct
        or re.search(r"\.csv(\b|\?|$)", hint_name)
        or "format=csv" in hint_name
        or "output=csv" in hint_name
    ):
        return "csv", ","
    if "application/json" in ct or re.search(r"\.json(\b|\?|$)", hint_name):
        return "json", None
    if "text/markdown" in ct or re.search(r"\.(md|markdown)(\b|\?|$)", hint_name):
        return "markdown", None

    sample = data[:2048].decode("utf-8", errors="replace").lstrip("\ufeff").lstrip()
    if sample.startswith(("{", "[")):
        try:
            json.loads(data.decode("utf-8"))
            return "json", None
        except Exception:  # noqa: BLE001
            pass

    first_lines = re.split(r"\r?\n", sample)[:3]
    if len(first_lines) >= 2:
        commas0 = first_lines[0].count(",")
        commas1 = first_lines[1].count(",")
        if (
            commas0 >= 1
            and commas1 >= 1
            and not first_lines[0].startswith("#")
            and not first_lines[0].startswith("|")
        ):
            return "csv", ","
        tabs0 = first_lines[0].count("\t")
        tabs1 = first_lines[1].count("\t")
        if tabs0 >= 1 and tabs1 >= 1:
            return "csv", "\t"

    if re.search(r"^#{1,6}\s|^\|.+\|", sample, re.MULTILINE):
        return "markdown", None

    return "text", None
