"""What happens after an answer, the same for the website and every channel."""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from urllib.parse import quote

from app.agent.handoff_guard import contains_phone_number
from app.agent.loop import ChatHistoryMessage, SupportAgentResult
from app.conversations.lead_memory import update_lead_state_for_turn
from app.conversations.store import (
    ConversationOrigin,
    StoredMessage,
    flag_conversation,
    iso_utc,
    record_conversation_turn,
    record_unanswered_message,
)
from app.llm.types import SupportLang
from app.notify.email import LeadAlert, notify_lead_once
from app.routes import AppRuntime

logger = logging.getLogger(__name__)


_UNANSWERED_NOTE = "(Tin nhắn trên chưa được trả lời.)"


def to_chat_history(rows: Sequence[StoredMessage]) -> list[ChatHistoryMessage]:
    """Unanswered messages leave customer turns in a row, but some models want strict turns."""
    history: list[ChatHistoryMessage] = []
    for row in rows:
        if history and history[-1].role == row.role:
            history[-1].content += f"\n{row.content}"
        else:
            history.append(ChatHistoryMessage(role=row.role, content=row.content))
    if history and history[-1].role == "user":
        history.append(ChatHistoryMessage(role="assistant", content=_UNANSWERED_NOTE))
    return history


async def record_agent_turn(
    rt: AppRuntime,
    result: SupportAgentResult,
    *,
    session_id: str,
    origin: ConversationOrigin,
    user_message_id: str,
    assistant_message_id: str,
    user_text: str,
    image_count: int,
    own_contacts: Sequence[str] = (),
) -> None:
    """Log the turn and update what the default bot remembers of the customer. Never raises.

    `own_contacts`, here and below: the shop's, which are not the customer's when they quote them.
    """
    sales_stage = result.decision.sales_stage if result.decision is not None else None
    await record_conversation_turn(
        rt.db,
        session_id=session_id,
        lang=result.lang,
        user_message_id=user_message_id,
        assistant_message_id=assistant_message_id,
        user_content=user_text,
        image_count=image_count,
        assistant_content=result.answer,
        layer=result.layer,
        provider=result.provider_used,
        model=result.model_used,
        fallback_used=result.fallback_used,
        sources=result.sources,
        tools_used=result.tools_used,
        decision_json=(
            json.dumps(result.decision.to_api_dict(), ensure_ascii=False)
            if result.decision is not None
            else None
        ),
        tier_used=result.tier_used,
        est_cost_usd=result.est_cost_usd,
        sales_stage=sales_stage,
        origin=origin,
        now=rt.now_dt(),
    )
    if result.finish_reason == "error":
        # The customer got the agent's "please contact us" text instead of an answer.
        try:
            await flag_conversation(
                rt.db,
                session_id=session_id,
                reason="Bot không trả lời được vì model gặp lỗi",
                now=rt.now_dt(),
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("chat: failed to flag a failed answer: %s", exc)
    if origin.agent_id is not None:
        return
    try:
        await update_lead_state_for_turn(
            rt.db,
            session_id=session_id,
            user_text=user_text,
            assistant_text=result.answer,
            sales_stage=sales_stage,
            now=rt.now_dt(),
            policy_state=result.turn_plan.next_state if result.turn_plan else None,
            own_contacts=own_contacts,
        )
    except Exception as exc:  # noqa: BLE001
        # Must cost neither the customer the reply nor the owner the lead alert.
        logger.warning("chat: failed to update lead memory: %s", exc)


async def _send_lead_alert(
    rt: AppRuntime,
    *,
    session_id: str,
    origin: ConversationOrigin,
    intent: str,
    title: str,
    summary: str,
    user_text: str,
    base_url: str,
    force: bool,
) -> None:
    try:
        await notify_lead_once(
            rt.config,
            rt.kv,
            LeadAlert(
                session_id=session_id,
                intent=intent,
                title=title,
                summary=(
                    f"Khách: {origin.customer_name}. {summary}" if origin.customer_name else summary
                ),
                user_message=user_text,
                admin_url=f"{base_url}/admin#conversations/{quote(session_id, safe='')}",
                timestamp=iso_utc(rt.now_dt()),
            ),
            http_client=rt.http_client,
            force=force,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("lead-notify: %s", exc)


async def notify_lead_for_turn(
    rt: AppRuntime,
    result: SupportAgentResult,
    *,
    session_id: str,
    origin: ConversationOrigin,
    user_text: str,
    base_url: str,
    own_contacts: Sequence[str] = (),
) -> None:
    """Tell the owner when the bot passed a customer on. Never raises."""
    card = result.handoff_card
    if card is None or result.layer == "budget_degraded":
        return
    await _send_lead_alert(
        rt,
        session_id=session_id,
        origin=origin,
        intent=card.intent,
        title=card.title,
        summary=card.summary,
        user_text=user_text,
        base_url=base_url,
        force=contains_phone_number(user_text, own_contacts),
    )


async def notify_unanswered_phone(
    rt: AppRuntime,
    *,
    session_id: str,
    origin: ConversationOrigin,
    user_text: str,
    reason: str,
    base_url: str,
    own_contacts: Sequence[str] = (),
) -> None:
    """A customer left a phone number in a message the bot did not answer.

    At most one alert an hour per chat: a customer over the limit may write a lot. Never raises.
    """
    if not contains_phone_number(user_text, own_contacts):
        return
    await _send_lead_alert(
        rt,
        session_id=session_id,
        origin=origin,
        intent="unanswered_message",
        title="Khách để lại số điện thoại, bot chưa trả lời",
        summary=reason,
        user_text=user_text,
        base_url=base_url,
        force=False,
    )


async def keep_unanswered(
    rt: AppRuntime,
    *,
    session_id: str,
    origin: ConversationOrigin,
    lang: SupportLang,
    user_message_id: str,
    user_text: str,
    reason: str,
    base_url: str,
    flag: bool = True,
    own_contacts: Sequence[str] = (),
) -> None:
    """Keep a message the customer got no answer to, and report a phone number in it."""
    await record_unanswered_message(
        rt.db,
        session_id=session_id,
        message_id=user_message_id,
        lang=lang,
        content=user_text,
        origin=origin,
        flag_reason=reason if flag else None,
        now=rt.now_dt(),
    )
    await notify_unanswered_phone(
        rt,
        session_id=session_id,
        origin=origin,
        user_text=user_text,
        reason=reason,
        base_url=base_url,
        own_contacts=own_contacts,
    )
