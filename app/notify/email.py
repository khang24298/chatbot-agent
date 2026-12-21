"""Email & webhook alert delivery on negative feedback (Resend + optional SMTP + webhook)."""

from __future__ import annotations

import asyncio
import html
import logging
import smtplib
from dataclasses import dataclass
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any, Literal

import httpx

from app.config import AppConfig

logger = logging.getLogger(__name__)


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


@dataclass(slots=True)
class NotifyDeliveryResult:
    sent: bool
    channel: Literal["resend", "smtp", "webhook", "none"]
    recipient: str
    error: str | None = None


def _esc(text: str) -> str:
    return html.escape(text, quote=True)


def get_email_notification_status(config: AppConfig) -> dict[str, Any]:
    if config.resend_api_key:
        channel = "resend"
    elif config.smtp_host:
        channel = "smtp"
    elif config.notify_webhook_url:
        channel = "webhook"
    else:
        channel = "none"
    return {
        "configured": channel != "none",
        "channel": channel,
        "recipient": config.admin_notify_email,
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
    return (
        '<div style="font-family:system-ui,-apple-system,sans-serif;max-width:640px;'
        'color:#0f172a;line-height:1.5">\n'
        '  <h2 style="margin:0 0 12px;color:#dc2626">[Local MCP Support] Hội thoại bị flag (👎)</h2>\n'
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
        f'    <div style="font-size:12px;font-weight:600;color:#64748b;margin-bottom:4px">CÂU TRẢ LỜI BỊ RATE ({alert.rating.upper()})</div>\n'
        f'    <div style="white-space:pre-wrap">{_esc(alert.assistant_answer[:2000])}</div>\n'
        "  </div>\n"
        f"  {link_html}\n"
        "</div>"
    ).strip()


def build_alert_plain_text(alert: FlaggedConversationAlert) -> str:
    lines = [
        f"[Local MCP Support] Flagged Conversation ({alert.rating.upper()})",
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


async def send_flagged_conversation_alert(
    config: AppConfig,
    alert: FlaggedConversationAlert,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> NotifyDeliveryResult:
    recipient = config.admin_notify_email
    subject = f"[Local MCP Support] Flagged conversation ({alert.session_id[:8]})"
    html_body = build_alert_email_html(alert)
    text_body = build_alert_plain_text(alert)

    if config.resend_api_key:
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
                    "subject": subject,
                    "html": html_body,
                    "text": text_body,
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

    if config.smtp_host:
        try:
            await asyncio.to_thread(
                _send_smtp_sync,
                config,
                recipient=recipient,
                subject=subject,
                html_body=html_body,
                text_body=text_body,
            )
            return NotifyDeliveryResult(sent=True, channel="smtp", recipient=recipient)
        except Exception as exc:  # noqa: BLE001
            return NotifyDeliveryResult(
                sent=False,
                channel="smtp",
                recipient=recipient,
                error=str(exc),
            )

    if config.notify_webhook_url:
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
                    "event": "conversation.flagged",
                    "to": recipient,
                    "subject": subject,
                    "text": text_body,
                    "alert": {
                        "sessionId": alert.session_id,
                        "messageId": alert.message_id,
                        "lang": alert.lang,
                        "rating": alert.rating,
                        "note": alert.note,
                        "userQuestion": alert.user_question,
                        "assistantAnswer": alert.assistant_answer,
                        "provider": alert.provider,
                        "model": alert.model,
                        "adminUrl": alert.admin_url,
                        "timestamp": alert.timestamp,
                    },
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

    logger.warning(
        "notify: conversation %s flagged for %s, but neither RESEND_API_KEY, SMTP_HOST, nor NOTIFY_WEBHOOK_URL is configured.",
        alert.session_id,
        recipient,
    )
    return NotifyDeliveryResult(
        sent=False,
        channel="none",
        recipient=recipient,
        error="Email delivery not configured (set RESEND_API_KEY, SMTP_HOST, or NOTIFY_WEBHOOK_URL).",
    )
