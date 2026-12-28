"""Who is asking, and which documents they may read. Set by code, never by the model or the chat."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Literal

# Policy of documents anyone chatting with the public widget may read.
PUBLIC_POLICY = "public"

Assurance = Literal["none", "channel", "verified"]


@dataclass(frozen=True, slots=True)
class Principal:
    subject: str
    # Document policies this person may read. Empty means nothing is readable.
    policy_ids: frozenset[str]
    assurance: Assurance = "none"
    role_id: str = "guest"

    @property
    def cache_scope(self) -> str:
        """Answers may only be reused between people who can read the same documents."""
        joined = "\n".join(sorted(self.policy_ids))
        return hashlib.sha256(joined.encode()).hexdigest()[:8]


def public_visitor(session_id: str | None = None) -> Principal:
    return Principal(
        subject=f"visitor:{session_id or 'anonymous'}", policy_ids=frozenset({PUBLIC_POLICY})
    )
