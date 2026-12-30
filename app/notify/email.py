"""Email & webhook alert delivery on negative feedback and handoff leads.

Parity with local-mcp-support-agent/src/notify/email.ts (Resend + optional SMTP + webhook).
"""

from __future__ import annotations

import asyncio
import contextlib
import html
import logging
import smtplib
from dataclasses import dataclass
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any, Literal

import httpx

from app.config import AppConfig
from app.storage.kv_store import KVStore

logger = logging.getLogger(__name__)

LEAD_ALERT_TTL_SECONDS = 3600
LEAD_ALERT_KV_NAMESPACE = "lead_alert"


@dataclass(slots=True)
class FlaggedConversationAlert:
    session_id: str
    message_id: str
    lang: str
    rating: Literal["up", "down"]
    user_question: str
    assistant_answer: str
    timestamp: str
    note: str | None = None
    provider: str | None = None
    model: str | None = None
    admin_url: str | None = None

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "sessionId": self.session_id,
            "messageId": self.message_id,
            "lang": self.lang,
            "rating": self.rating,
            "note": self.note,
            "userQuestion": self.user_question,
            "assistantAnswer": self.assistant_answer,
            "provider": self.provider,
            "model": self.model,
            "adminUrl": self.admin_url,
            "timestamp": self.timestamp,
        }


@dataclass(slots=True)
class LeadAlert:
    session_id: str
    intent: str
    title: str
    summary: str
    user_message: str
    admin_url: str
    timestamp: str

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "sessionId": self.session_id,
            "intent": self.intent,
            "title": self.title,
            "summary": self.summary,
            "userMessage": self.user_message,
            "adminUrl": self.admin_url,
            "timestamp": self.timestamp,
        }


@dataclass(slots=True)
class NotifyDeliveryResult:
    sent: bool
    channel: Literal["resend", "smtp", "webhook", "none"]
    recipient: str | None
    error: str | None = None


@dataclass(slots=True)
class AdminMessage:
    event: Literal[
        "conversation.flagged",
        "conversation.rated",
        "lead.created",
        "channel.quota_exceeded",
        "learning.daily_digest",
    ]
    subject: str
    html: str
    text: str
    payload: dict[str, Any]


def _esc(text: str) -> str:
    return html.escape(text, quote=True)


def _delivery_channel(config: AppConfig) -> Literal["resend", "smtp", "webhook", "none"]:
    if config.admin_notify_email and config.resend_api_key:
        return "resend"
    if config.admin_notify_email and config.smtp_host:
        return "smtp"
    return "webhook" if config.notify_webhook_url else "none"


def get_email_notification_status(config: AppConfig) -> dict[str, Any]:
    channel = _delivery_channel(config)
    missing = None
    if channel == "none":
        missing = "recipient" if config.resend_api_key or config.smtp_host else "channel"
    return {
        "configured": channel != "none",
        "channel": channel,
        "recipient": config.admin_notify_email,
        # What the owner has to set before any alert can be sent.
        "missing": missing,
    }


def build_alert_email_html(alert: FlaggedConversationAlert) -> str:
    link_html = (
        f'<p style="margin:16px 0"><a href="{_esc(alert.admin_url)}" '
        'style="display:inline-block;padding:10px 16px;background:#2563eb;color:#fff;'
        'text-decoration:none;border-radius:6px;font-weight:600">'
        "Mở hội thoại trong Admin Console</a></p>"
        if alert.admin_url
        else ""
    )
    note_html = (
        '<div style="background:#fef2f2;border-left:4px solid #dc2626;padding:10px 14px;margin:12px 0">'
        f"<strong>Ghi chú của user:</strong><br/>{_esc(alert.note)}</div>"
        if alert.note
        else ""
    )
    good = alert.rating == "up"
    title = "Khách đánh giá tốt (👍)" if good else "Hội thoại bị flag (👎)"
    return (
        '<div style="font-family:system-ui,-apple-system,sans-serif;max-width:640px;'
        'color:#0f172a;line-height:1.5">\n'
        f'  <h2 style="margin:0 0 12px;color:{"#16a34a" if good else "#dc2626"}">'
        f"[Local MCP Support] {title}</h2>\n"
        '  <p style="margin:0 0 12px;color:#475569;font-size:13px">\n'
        f"    Session: <code>{_esc(alert.session_id)}</code> · Lang: <strong>{_esc(alert.lang)}</strong> ·\n"
        f"    Model: <code>{_esc(alert.provider or 'unknown')}/{_esc(alert.model or 'unknown')}</code> ·\n"
        f"    Time: {_esc(alert.timestamp)}\n"
        "  </p>\n"
        f"  {note_html}\n"
        '  <div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:12px 14px;margin:12px 0">\n'
        '    <div style="font-size:12px;font-weight:600;color:#64748b;margin-bottom:4px">CÂU HỎI CỦA USER</div>\n'
        f'    <div style="white-space:pre-wrap">{_esc(alert.user_question[:1500])}</div>\n'
        "  </div>\n"
        '  <div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:12px 14px;margin:12px 0">\n'
        f'    <div style="font-size:12px;font-weight:600;color:#64748b;margin-bottom:4px">CÂU TRẢ LỜI ĐƯỢC ĐÁNH GIÁ ({alert.rating.upper()})</div>\n'
        f'    <div style="white-space:pre-wrap">{_esc(alert.assistant_answer[:2000])}</div>\n'
        "  </div>\n"
        f"  {link_html}\n"
        "</div>"
    ).strip()


def build_alert_plain_text(alert: FlaggedConversationAlert) -> str:
    lines = [
        f"[Local MCP Support] {'Good Rating' if alert.rating == 'up' else 'Flagged Conversation'}"
        f" ({alert.rating.upper()})",
        f"Session: {alert.session_id}",
        f"Lang: {alert.lang} | Model: {alert.provider or 'unknown'}/{alert.model or 'unknown'}",
        f"Time: {alert.timestamp}",
    ]
    if alert.note:
        lines.extend(["", f"User Note: {alert.note}"])
    lines.extend(
        [
            "",
            "--- User Question ---",
            alert.user_question[:1500],
            "",
            "--- Bot Answer ---",
            alert.assistant_answer[:2000],
        ]
    )
    if alert.admin_url:
        lines.extend(["", f"Admin Console: {alert.admin_url}"])
    return "\n".join(lines)


def build_lead_plain_text(alert: LeadAlert) -> str:
    return "\n".join(
        [
            f"[Local MCP Support] Khách cần liên hệ: {alert.title}",
            f"Nhu cầu: {alert.intent}",
            f"Phiên chat: {alert.session_id}",
            f"Thời gian: {alert.timestamp}",
            "",
            "--- Khách nhắn ---",
            alert.user_message[:4000],
            "",
            "--- Tóm tắt trên phiếu ---",
            alert.summary[:600],
            "",
            f"Mở hội thoại: {alert.admin_url}",
        ]
    )


def _send_smtp_sync(
    config: AppConfig,
    *,
    recipient: str,
    subject: str,
    html_body: str,
    text_body: str,
) -> None:
    assert config.smtp_host is not None
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = config.notify_from_email
    msg["To"] = recipient
    msg.attach(MIMEText(text_body, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    with smtplib.SMTP(config.smtp_host, config.smtp_port, timeout=10) as server:
        if config.smtp_use_tls:
            server.starttls()
        if config.smtp_user and config.smtp_pass:
            server.login(config.smtp_user, config.smtp_pass)
        server.sendmail(config.notify_from_email, [recipient], msg.as_string())


async def deliver_to_admin(
    config: AppConfig,
    message: AdminMessage,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> NotifyDeliveryResult:
    """Shared admin delivery channel (Resend -> SMTP -> Webhook) for flagged & lead alerts."""
    recipient = config.admin_notify_email
    channel = _delivery_channel(config)

    if channel == "resend":
        own_client = http_client is None
        client = http_client or httpx.AsyncClient(timeout=10.0)
        try:
            res = await client.post(
                "https://api.resend.com/emails",
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {config.resend_api_key}",
                },
                json={
                    "from": config.notify_from_email,
                    "to": [recipient],
                    "subject": message.subject,
                    "html": message.html,
                    "text": message.text,
                },
            )
            if res.status_code < 200 or res.status_code >= 300:
                return NotifyDeliveryResult(
                    sent=False,
                    channel="resend",
                    recipient=recipient,
                    error=f"Resend HTTP {res.status_code}: {res.text[:300]}",
                )
            return NotifyDeliveryResult(sent=True, channel="resend", recipient=recipient)
        except Exception as exc:  # noqa: BLE001
            return NotifyDeliveryResult(
                sent=False,
                channel="resend",
                recipient=recipient,
                error=str(exc),
            )
        finally:
            if own_client:
                await client.aclose()

    if channel == "smtp":
        assert recipient is not None
        try:
            await asyncio.to_thread(
                _send_smtp_sync,
                config,
                recipient=recipient,
                subject=message.subject,
                html_body=message.html,
                text_body=message.text,
            )
            return NotifyDeliveryResult(sent=True, channel="smtp", recipient=recipient)
        except Exception as exc:  # noqa: BLE001
            return NotifyDeliveryResult(
                sent=False,
                channel="smtp",
                recipient=recipient,
                error=str(exc),
            )

    if channel == "webhook":
        assert config.notify_webhook_url is not None
        own_client = http_client is None
        client = http_client or httpx.AsyncClient(timeout=10.0)
        try:
            headers: dict[str, str] = {"Content-Type": "application/json"}
            if config.notify_webhook_secret:
                headers["X-Notify-Secret"] = config.notify_webhook_secret
            res = await client.post(
                config.notify_webhook_url,
                headers=headers,
                json={
                    "event": message.event,
                    "to": recipient,
                    "subject": message.subject,
                    "text": message.text,
                    "alert": message.payload,
                },
            )
            if res.status_code < 200 or res.status_code >= 300:
                return NotifyDeliveryResult(
                    sent=False,
                    channel="webhook",
                    recipient=recipient,
                    error=f"Webhook HTTP {res.status_code}: {res.text[:300]}",
                )
            return NotifyDeliveryResult(sent=True, channel="webhook", recipient=recipient)
        except Exception as exc:  # noqa: BLE001
            return NotifyDeliveryResult(
                sent=False,
                channel="webhook",
                recipient=recipient,
                error=str(exc),
            )
        finally:
            if own_client:
                await client.aclose()

    error = (
        "ADMIN_NOTIFY_EMAIL is not set."
        if config.resend_api_key or config.smtp_host
        else "Email delivery not configured (set RESEND_API_KEY, SMTP_HOST, or NOTIFY_WEBHOOK_URL)."
    )
    logger.warning("notify: %s not delivered: %s", message.event, error)
    return NotifyDeliveryResult(
        sent=False,
        channel="none",
        recipient=recipient,
        error=error,
    )


async def send_flagged_conversation_alert(
    config: AppConfig,
    alert: FlaggedConversationAlert,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> NotifyDeliveryResult:
    return await deliver_to_admin(
        config,
        AdminMessage(
            event="conversation.rated" if alert.rating == "up" else "conversation.flagged",
            subject=(
                f"[Local MCP Support] {'Good rating' if alert.rating == 'up' else 'Flagged conversation'}"
                f" ({alert.session_id[:8]})"
            ),
            html=build_alert_email_html(alert),
            text=build_alert_plain_text(alert),
            payload=alert.to_api_dict(),
        ),
        http_client=http_client,
    )


async def send_lead_alert(
    config: AppConfig,
    alert: LeadAlert,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> NotifyDeliveryResult:
    """Notify shop owner when bot creates a handoff card, via the same channel as flagged alerts."""
    text = build_lead_plain_text(alert)
    return await deliver_to_admin(
        config,
        AdminMessage(
            event="lead.created",
            subject=f"[Local MCP Support] Khách cần liên hệ: {alert.title}"[:180],
            html=f'<pre style="font-family:system-ui,sans-serif;white-space:pre-wrap">{_esc(text)}</pre>',
            text=text,
            payload=alert.to_api_dict(),
        ),
        http_client=http_client,
    )


async def send_channel_quota_alert(
    config: AppConfig,
    *,
    connection_name: str,
    admin_url: str,
    timestamp: str,
    http_client: httpx.AsyncClient | None = None,
) -> NotifyDeliveryResult:
    subject = f"[Local MCP Support] {connection_name} đã hết hạn mức tin nhắn"
    text = "\n".join(
        [
            subject,
            f"Thời gian: {timestamp}",
            "",
            "Kênh chat không cho bot gửi thêm tin, nên khách nhắn vào sẽ không nhận được trả lời.",
            "Tin của khách vẫn được lưu và gắn cờ trong trang quản trị. Vài giờ một lần bot thử",
            "gửi lại, khi gửi được thì tự hoạt động bình thường.",
            "",
            f"Mở trang quản trị: {admin_url}",
        ]
    )
    return await deliver_to_admin(
        config,
        AdminMessage(
            event="channel.quota_exceeded",
            subject=subject[:180],
            html=f'<pre style="font-family:system-ui,sans-serif;white-space:pre-wrap">{_esc(text)}</pre>',
            text=text,
            payload={"connection": connection_name, "adminUrl": admin_url, "timestamp": timestamp},
        ),
        http_client=http_client,
    )


async def notify_lead_once(
    config: AppConfig,
    kv: KVStore,
    alert: LeadAlert,
    *,
    http_client: httpx.AsyncClient | None = None,
    force: bool = False,
) -> NotifyDeliveryResult | None:
    """Send at most one alert per (session_id, intent) per hour, unless `force=True` (phone number)."""
    key = f"lead_alert:{alert.session_id}:{alert.intent}"
    if not force:
        try:
            existing = await kv.get(LEAD_ALERT_KV_NAMESPACE, key)
            if existing:
                return None
        except Exception:  # noqa: BLE001
            pass

    delivery = await send_lead_alert(config, alert, http_client=http_client)
    if delivery.sent:
        with contextlib.suppress(Exception):
            await kv.put(
                LEAD_ALERT_KV_NAMESPACE,
                key,
                "1",
                ttl_seconds=LEAD_ALERT_TTL_SECONDS,
            )
    else:
        logger.warning("lead-notify: %s", delivery.error)
    return delivery


@dataclass(slots=True)
class LearningDigestProposalSummary:
    id: str
    kind: str
    target_type: str
    priority: str
    title: str


@dataclass(slots=True)
class LearningDailyDigest:
    run_id: str
    local_date: str
    signals_scanned: int
    signals_confirmed: int
    signals_dismissed: int
    proposals_created: int
    proposals_merged: int
    proposals: list[LearningDigestProposalSummary]
    admin_url: str | None = None
    timestamp: str = ""

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "runId": self.run_id,
            "localDate": self.local_date,
            "signalsScanned": self.signals_scanned,
            "signalsConfirmed": self.signals_confirmed,
            "signalsDismissed": self.signals_dismissed,
            "proposalsCreated": self.proposals_created,
            "proposalsMerged": self.proposals_merged,
            "proposals": [
                {
                    "id": p.id,
                    "kind": p.kind,
                    "targetType": p.target_type,
                    "priority": p.priority,
                    "title": p.title,
                }
                for p in self.proposals
            ],
            "adminUrl": self.admin_url,
            "timestamp": self.timestamp,
        }


async def send_learning_digest_email(
    config: AppConfig,
    digest: LearningDailyDigest,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> NotifyDeliveryResult:
    """Send daily Active Learning synthesis digest email to admin."""
    subject = (
        f"[Local MCP Support] Active Learning Digest ({digest.local_date}): "
        f"{digest.proposals_created} new proposal(s)"
    )[:180]
    lines = [
        subject,
        f"Run ID: {digest.run_id}",
        f"Signals: {digest.signals_scanned} scanned, {digest.signals_confirmed} confirmed, "
        f"{digest.signals_dismissed} dismissed",
        f"Proposals: {digest.proposals_created} created, {digest.proposals_merged} merged",
    ]
    if digest.proposals:
        lines.append("")
        lines.append("Pending proposals:")
        for p in digest.proposals[:15]:
            lines.append(
                f"- [{p.priority.upper()}][{p.kind}:{p.target_type}] {p.title} ({p.id[:8]})"
            )
    if digest.admin_url:
        lines.append("")
        lines.append(f"Review in Admin Console: {digest.admin_url}")

    items_html = "".join(
        f"<li><strong>[{_esc(p.priority.upper())}] [{_esc(p.kind)}:{_esc(p.target_type)}]</strong> "
        f"{_esc(p.title)} <code>{_esc(p.id[:8])}</code></li>"
        for p in digest.proposals[:15]
    )
    link_html = (
        f'<p style="margin:16px 0"><a href="{_esc(digest.admin_url)}" '
        'style="display:inline-block;padding:10px 16px;background:#2563eb;color:#fff;'
        'text-decoration:none;border-radius:6px;font-weight:600">'
        "Mở Active Learning trong Admin Console</a></p>"
        if digest.admin_url
        else ""
    )
    html_body = (
        '<div style="font-family:system-ui,-apple-system,sans-serif;max-width:640px;'
        'color:#0f172a;line-height:1.5">\n'
        f'  <h2 style="margin:0 0 12px;color:#2563eb">{_esc(subject)}</h2>\n'
        f'  <p style="margin:0 0 12px;color:#475569;font-size:13px">Run: <code>{_esc(digest.run_id)}</code></p>\n'
        "  <ul>"
        f"    <li>Signals scanned: <strong>{digest.signals_scanned}</strong> "
        f"(confirmed: {digest.signals_confirmed}, dismissed: {digest.signals_dismissed})</li>"
        f"    <li>Proposals created: <strong>{digest.proposals_created}</strong>, "
        f"merged: <strong>{digest.proposals_merged}</strong></li>"
        "  </ul>\n"
        f"  {f'<ul>{items_html}</ul>' if items_html else ''}\n"
        f"  {link_html}\n"
        "</div>"
    )
    return await deliver_to_admin(
        config,
        AdminMessage(
            event="learning.daily_digest",
            subject=subject,
            html=html_body,
            text="\n".join(lines),
            payload=digest.to_api_dict(),
        ),
        http_client=http_client,
    )
