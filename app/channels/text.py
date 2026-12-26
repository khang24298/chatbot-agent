"""Turning answers into chat messages. Shared by adapters."""

from __future__ import annotations

import re

from app.llm.types import HandoffCard

_LINK_RE = re.compile(r"!?\[([^\]\n]*)\]\(([^)\s]+)\)")


def _plain_link(match: re.Match[str]) -> str:
    label, url = match.groups()
    return url if not label or label == url else f"{label}: {url}"


def to_zalo_markdown(markdown: str) -> str:
    """Format Markdown for Zalo Bot `parse_mode="markdown"` rich text."""
    text = markdown.replace("\r\n", "\n")
    text = re.sub(r"^```.*$\n?", "", text, flags=re.MULTILINE)
    text = _LINK_RE.sub(_plain_link, text)
    text = re.sub(r"^#{5,6}\s+", "#### ", text, flags=re.MULTILINE)
    text = re.sub(r"^([^\S\n]*)[*+][^\S\n]+", r"\1- ", text, flags=re.MULTILINE)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def to_plain_text(markdown: str) -> str:
    """For channels that show Markdown as raw characters."""
    text = markdown.replace("\r\n", "\n")
    text = re.sub(r"^```.*$\n?", "", text, flags=re.MULTILINE)
    text = _LINK_RE.sub(_plain_link, text)
    text = re.sub(r"^#{1,6}\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"^>[^\S\n]?", "", text, flags=re.MULTILINE)
    text = re.sub(r"^([^\S\n]*)[*+][^\S\n]+", r"\1- ", text, flags=re.MULTILINE)
    text = re.sub(r"\*\*([^\n]+?)\*\*", r"\1", text)
    text = re.sub(r"(?<![\w*])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![\w*])", r"\1", text)
    text = re.sub(r"`([^`\n]+)`", r"\1", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _length(text: str) -> int:
    """Chat APIs count UTF-16 units, so an emoji is two."""
    return len(text.encode("utf-16-le")) // 2


def split_message(text: str, limit: int) -> list[str]:
    """Break at a paragraph, line or word, but never leave a tiny chunk behind."""
    chunks: list[str] = []
    rest = text.strip()
    while _length(rest) > limit:
        # Longest prefix within the limit, found on whole characters so none is cut in half.
        end = len(rest.encode("utf-16-le")[: limit * 2].decode("utf-16-le", errors="ignore"))
        window = rest[: end + 1]
        cut = next(
            (at for sep in ("\n\n", "\n", " ") if (at := window.rfind(sep)) > end / 2),
            end,
        )
        chunks.append(rest[:cut].rstrip())
        rest = rest[cut:].lstrip()
    if rest:
        chunks.append(rest)
    return chunks


def render_handoff(card: HandoffCard) -> str:
    """Chats have no contact card, so the hand-off is written under the answer."""
    contacts = [(card.contact_value, card.contact_url)]
    if card.secondary_channel is not None:
        second = card.secondary_channel
        contacts.append((second["contactValue"], second["contactUrl"]))
    lines = [f"{value}: {url}" if url.startswith("https://") else value for value, url in contacts]
    return "\n".join([f"👉 {card.title}", *lines])
