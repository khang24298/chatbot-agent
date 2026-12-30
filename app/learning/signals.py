"""Real-time signal capture & implicit dissatisfaction/praise detection."""

from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import UTC, datetime

from app.decision.turn_plan import TurnUnderstanding
from app.decision.types import DecisionOutcome
from app.learning.config_store import load_learning_config
from app.learning.types import ImplicitSignalDetection, SignalPolarity, SignalType
from app.rag.vietnamese import fold_vietnamese
from app.storage.db import Database

logger = logging.getLogger(__name__)

_SIGNAL_PRIORITY: dict[SignalType, tuple[int, SignalPolarity]] = {
    "flagged": (3, "negative"),
    "rating_down": (3, "negative"),
    "implicit_dissatisfied": (2, "negative"),
    "rating_up": (2, "positive"),
    "implicit_positive": (1, "positive"),
}

_DISSATISFIED_PHRASES: tuple[str, ...] = (
    # Vietnamese (accent-folded)
    "tra loi sai",
    "khong dung y",
    "chua dung y",
    "noi chung chung",
    "tra loi chung chung",
    "tra loi vong vo",
    "vong vo",
    "bot ngu",
    "khong giup duoc",
    "van loi hoai",
    "van khong duoc",
    "van bi loi",
    "chua giai quyet duoc",
    "lam theo van loi",
    "khong hieu y",
    "tra loi lac de",
    # English
    "still not working",
    "still broken",
    "still fails",
    "wrong answer",
    "you didn't answer",
    "you didnt answer",
    "did not answer",
    "didn't help",
    "didnt help",
    "not helpful",
    "useless",
    "talking in circles",
    "too vague",
    "off topic",
)

_POSITIVE_PHRASES: tuple[str, ...] = (
    # Vietnamese (accent-folded)
    "chuan qua",
    "chay duoc roi",
    "ok roi cam on",
    "duoc roi cam on",
    "thanh cong roi",
    "cam on rat nhieu",
    "huu ich qua",
    "giai thich de hieu",
    "tuyet voi",
    "cam on ban nhieu",
    "qua chuan",
    # English
    "that worked",
    "it works now",
    "fixed it",
    "problem solved",
    "very helpful",
    "super clear",
    "thank you so much",
    "awesome thanks",
)

_WORD_WORKED_RE = re.compile(r"\bworked\s*!")


def _iso_utc(dt: datetime | None = None) -> str:
    value = dt if dt is not None else datetime.now(UTC)
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def detect_implicit_turn_signal(
    *,
    user_text: str,
    decision: DecisionOutcome | None = None,
    understanding: TurnUnderstanding | None = None,
    has_prior_assistant_turn: bool = True,
) -> ImplicitSignalDetection | None:
    """Detect implicit dissatisfaction or praise targeting the prior assistant reply.

    Stage 1 of the two-stage detector (zero extra LLM cost on live chat).
    """
    if not has_prior_assistant_turn:
        return None
    stripped = (user_text or "").strip()
    if not stripped:
        return None

    folded = fold_vietnamese(stripped)
    reasons: list[str] = []
    confidence = 0.0

    # 1. Lexicon dissatisfaction match
    matched_neg = [p for p in _DISSATISFIED_PHRASES if p in folded]
    if matched_neg:
        reasons.append(f"phrase:{matched_neg[0]}")
        confidence = max(confidence, 0.85)

    # 2. Decision & TurnUnderstanding dissatisfaction signals
    if understanding is not None and understanding.intent == "complaint":
        reasons.append("intent:complaint")
        confidence = max(confidence, 0.85)
    elif decision is not None and decision.turn_intent == "complaint":
        reasons.append("turn_intent:complaint")
        confidence = max(confidence, 0.85)

    if decision is not None:
        if decision.sales_stage == "support_escalation":
            reasons.append("sales_stage:support_escalation")
            confidence = max(confidence, 0.8)
        if decision.needs_human and decision.needs_human_prob >= 0.65:
            reasons.append(f"needs_human:{decision.needs_human_prob:.2f}")
            confidence = max(confidence, min(0.95, float(decision.needs_human_prob)))
        if decision.tone == "empathetic":
            reasons.append("tone:empathetic")
            confidence = max(confidence, 0.7)

    if reasons:
        return ImplicitSignalDetection(
            signal_type="implicit_dissatisfied",
            polarity="negative",
            confidence=confidence,
            reason=", ".join(reasons),
        )

    # 3. Implicit positive (explicit praise / resolution after prior reply)
    matched_pos = [p for p in _POSITIVE_PHRASES if p in folded]
    if matched_pos:
        return ImplicitSignalDetection(
            signal_type="implicit_positive",
            polarity="positive",
            confidence=0.75,
            reason=f"phrase:{matched_pos[0]}",
        )
    if _WORD_WORKED_RE.search(folded):
        return ImplicitSignalDetection(
            signal_type="implicit_positive",
            polarity="positive",
            confidence=0.75,
            reason="phrase:worked!",
        )

    return None


async def record_learning_signal(
    db: Database,
    *,
    session_id: str,
    signal_type: SignalType,
    message_id: str | None = None,
    trigger_message_id: str | None = None,
    lang: str = "vi",
    channel: str = "website",
    confidence: float = 1.0,
    reason: str | None = None,
    user_question: str | None = None,
    assistant_answer: str | None = None,
    followup_text: str | None = None,
    decision_json: str | None = None,
    now: datetime | None = None,
) -> str | None:
    """Idempotently insert a learning signal. Returns signal ID or None if deduplicated."""
    priority, polarity = _SIGNAL_PRIORITY[signal_type]
    signal_id = f"sig_{uuid.uuid4().hex[:16]}"
    created_at = _iso_utc(now)

    cursor = await db.execute(
        """INSERT INTO learning_signals (
             id, session_id, message_id, trigger_message_id,
             lang, channel, signal_type, polarity, priority, confidence,
             reason, user_question, assistant_answer, followup_text, decision_json,
             status, created_at
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'new', ?)
           ON CONFLICT DO NOTHING""",
        (
            signal_id,
            session_id,
            message_id,
            trigger_message_id,
            lang or "vi",
            channel or "website",
            signal_type,
            polarity,
            priority,
            max(0.0, min(1.0, float(confidence))),
            reason[:500] if reason else None,
            user_question[:2000] if user_question else None,
            assistant_answer[:4000] if assistant_answer else None,
            followup_text[:2000] if followup_text else None,
            decision_json,
            created_at,
        ),
        commit=True,
    )
    if cursor.rowcount and cursor.rowcount > 0:
        return signal_id
    return None


async def capture_implicit_turn_signal(
    db: Database,
    *,
    session_id: str,
    user_text: str,
    trigger_message_id: str,
    current_assistant_message_id: str | None = None,
    lang: str = "vi",
    channel: str = "website",
    decision: DecisionOutcome | None = None,
    understanding: TurnUnderstanding | None = None,
    now: datetime | None = None,
) -> str | None:
    """Inspect a live turn and record an implicit signal targeting the prior assistant reply.

    Safe to call from post-turn hooks: never raises, respects `implicitSignalsEnabled`.
    """
    try:
        cfg = await load_learning_config(db)
        if not cfg.enabled or not cfg.implicit_signals_enabled:
            return None

        # Find the immediately preceding assistant message (before the current turn's messages).
        excluded = [trigger_message_id]
        if current_assistant_message_id:
            excluded.append(current_assistant_message_id)
        placeholders = ", ".join("?" for _ in excluded)
        prior_assistant = await db.fetchone(
            f"""SELECT id, rowid, content, created_at
                FROM conversation_messages
                WHERE session_id = ?
                  AND role = 'assistant'
                  AND id NOT IN ({placeholders})
                  AND rowid < COALESCE(
                    (SELECT rowid FROM conversation_messages WHERE id = ?),
                    9223372036854775807
                  )
                ORDER BY created_at DESC, rowid DESC
                LIMIT 1""",
            (session_id, *excluded, trigger_message_id),
        )
        if prior_assistant is None:
            return None

        detection = detect_implicit_turn_signal(
            user_text=user_text,
            decision=decision,
            understanding=understanding,
            has_prior_assistant_turn=True,
        )
        if detection is None:
            return None

        prior_user = await db.fetchone(
            """SELECT content
               FROM conversation_messages
               WHERE session_id = ?
                 AND role = 'user'
                 AND rowid < ?
               ORDER BY created_at DESC, rowid DESC
               LIMIT 1""",
            (session_id, prior_assistant["rowid"]),
        )

        decision_str = (
            json.dumps(decision.to_api_dict(), ensure_ascii=False) if decision is not None else None
        )

        return await record_learning_signal(
            db,
            session_id=session_id,
            signal_type=detection.signal_type,
            message_id=str(prior_assistant["id"]),
            trigger_message_id=trigger_message_id,
            lang=lang,
            channel=channel,
            confidence=detection.confidence,
            reason=detection.reason,
            user_question=str(prior_user["content"]) if prior_user else None,
            assistant_answer=str(prior_assistant["content"]),
            followup_text=user_text,
            decision_json=decision_str,
            now=now,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("learning-signals: failed to capture implicit turn signal: %s", exc)
        return None
