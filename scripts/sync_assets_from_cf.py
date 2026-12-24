"""Copy prebuilt widget.js and KB Markdown files from the Cloudflare reference repo (read-only).

Usage:
    uv run python scripts/sync_assets_from_cf.py [--cf-repo /path/to/local-mcp-support-agent]
"""

from __future__ import annotations

import argparse
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CF_REPO = ROOT.parent / "local-mcp-support-agent"


# There all documents share one folder. Here the folder decides who can read them, and the website
# must not read the support documents.
_SUPPORT_DOC_RE = re.compile(r"^1\d-support-")


def sync_assets(cf_repo: Path) -> None:
    if not cf_repo.is_dir():
        raise SystemExit(f"Reference repo not found: {cf_repo}")

    # 1. Copy prebuilt widget.js
    src_widget = cf_repo / "dist" / "widget.js"
    dst_widget = ROOT / "static" / "widget.js"
    dst_widget.parent.mkdir(parents=True, exist_ok=True)
    if src_widget.is_file():
        shutil.copy2(src_widget, dst_widget)
        print(f"Copied widget: {src_widget} -> {dst_widget} ({dst_widget.stat().st_size} bytes)")
    else:
        print(f"Warning: {src_widget} not found (skipping widget copy)")

    # 2. Copy kb/*.md
    src_kb = cf_repo / "kb"
    dst_kb = ROOT / "kb"
    dst_kb.mkdir(parents=True, exist_ok=True)
    if src_kb.is_dir():
        copied = 0
        for item in sorted(src_kb.iterdir()):
            if item.is_file() and item.suffix.lower() in (".md", ".markdown", ".txt"):
                folder = dst_kb / "support" if _SUPPORT_DOC_RE.match(item.name) else dst_kb
                folder.mkdir(exist_ok=True)
                shutil.copy2(item, folder / item.name)
                copied += 1
        print(f"Copied {copied} KB document(s) from {src_kb} -> {dst_kb}")
    else:
        print(f"Warning: {src_kb} not found (skipping KB copy)")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Sync static/widget.js and kb/*.md from CF reference repo."
    )
    parser.add_argument("--cf-repo", type=Path, default=DEFAULT_CF_REPO)
    args = parser.parse_args()
    sync_assets(args.cf_repo)


if __name__ == "__main__":
    main()
