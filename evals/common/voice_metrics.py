"""Conversation-level voice measurements: how the bot sounds over several turns.

`customer_address` shares its detector with the bot, so `wrongAddress` shows whether the bot
obeyed what the code understood, not whether the code understood the customer.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from itertools import groupby
from typing import NamedTuple

from app.agent.voice import read_voice_cues

_BOTH_RE = re.compile(r"\b(?:anh\s*/\s*chị|chị\s*/\s*anh|anh chị)\b", re.IGNORECASE)
_THIRD_PARTY_BEFORE = r"(?<!hỏi )(?<!bạn )(?<!vợ )(?<!người )"
_OTHER_RE = {
    mine: re.compile(
        rf"{_THIRD_PARTY_BEFORE}\b{other}\b(?! (?:ấy|kia|đó|kế toán|em)\b)", re.IGNORECASE
    )
    for mine, other in (("anh", "chị"), ("chị", "anh"))
}


class _Turn(NamedTuple):
    role: str
    content: str


def customer_address(customer_messages: Sequence[str]) -> str | None:
    """How the customer asks to be addressed after the last of these messages."""
    *earlier, latest = customer_messages
    history = [_Turn("user", text) for text in earlier]
    return read_voice_cues(latest, history, "vi").customer_address


def uses_wrong_address(reply: str, address: str) -> bool:
    text = _BOTH_RE.sub("", unicodedata.normalize("NFC", reply))
    return bool(_OTHER_RE[address].search(text))


def question_streak(ends_with_question: Sequence[bool]) -> int:
    """Longest run of replies in a row that end with a question."""
    return max((len(list(run)) for asked, run in groupby(ends_with_question) if asked), default=0)
