"""Componentized Admin Console HTML assembler served at GET /admin (Self-Hosted Docker/SQLite)."""

from __future__ import annotations

from pathlib import Path

_ADMIN_DIR = Path(__file__).resolve().parent
_STYLES_DIR = _ADMIN_DIR / "styles"
_TEMPLATES_DIR = _ADMIN_DIR / "templates"
_SCRIPTS_DIR = _ADMIN_DIR / "scripts"

_TAB_SLOTS: tuple[tuple[str, str], ...] = (
    ("{{TAB_CONVERSATIONS}}", "tab_conversations.html"),
    ("{{TAB_KB}}", "tab_kb.html"),
    ("{{TAB_LEARNING}}", "tab_learning.html"),
    ("{{TAB_BOTS}}", "tab_bots.html"),
    ("{{TAB_PERSONA}}", "tab_persona.html"),
    ("{{TAB_MODELS}}", "tab_models.html"),
    ("{{TAB_ACCESS}}", "tab_access.html"),
)

_SCRIPT_ORDER: tuple[str, ...] = (
    "core.js",
    "models.js",
    "kb.js",
    "conversations.js",
    "learning.js",
    "bots.js",
    "persona.js",
    "access.js",
)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def render_admin_page() -> str:
    """Assemble the self-contained Admin Console HTML from modular CSS, templates, and JS."""
    html = _read(_TEMPLATES_DIR / "shell.html")
    html = html.replace("{{ADMIN_CSS}}", _read(_STYLES_DIR / "admin.css"))
    for slot, filename in _TAB_SLOTS:
        html = html.replace(slot, _read(_TEMPLATES_DIR / filename))
    js_bundle = "\n".join(_read(_SCRIPTS_DIR / name) for name in _SCRIPT_ORDER)
    html = html.replace("{{ADMIN_JS}}", f"(function () {{\n{js_bundle}\n}})();")
    return html
