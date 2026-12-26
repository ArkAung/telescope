"""Pluggable notification sender supporting Bot DM (default) and Email (console, Resend, SMTP)."""

from __future__ import annotations

import html
import logging
import smtplib
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Any

import httpx

from app.bot import LIST_TYPE_LABELS, format_match_dm, send_bot_dm
from app.config import Settings
from app.utils import redact_id

logger = logging.getLogger(__name__)


@dataclass
class SendResult:
    status: str  # "sent" | "logged_only" | "pending_link" | "failed"
    error_message: str | None = None
    dm_text: str | None = None


def build_match_email(
    subscription: dict[str, Any],
    entry: dict[str, Any],
    source_label: str,
    base_url: str,
) -> tuple[str, str, str]:
    """Return (subject, plain_text, html_body) for a matched entry."""
    name = entry.get("raw_name") or entry.get("normalized_name") or "Unknown"
    identifier = entry.get("masked_identifier") or "Not listed"
    list_date = entry.get("list_date") or "See source post"
    list_label = LIST_TYPE_LABELS.get(entry.get("list_type", ""), "Published List")
    category_transition = ""
    if entry.get("from_category") and entry.get("to_category"):
        category_transition = f"{entry['from_category']} → {entry['to_category']}"

    source_url = entry.get("source_url") or ""
    image_url = entry.get("image_url") or source_url
    unsubscribe_url = f"{base_url.rstrip('/')}/unsubscribe?token={subscription['unsubscribe_token']}"

    subject = f"[Telescope] Match found on {source_label}: {name}"
    lines = [
        f"A matching entry for your Telescope alert was found on {source_label}.",
        "",
        f"Name: {name}",
        f"Identifier (masked): {identifier}",
        f"List Format: {list_label}",
    ]
    if category_transition:
        lines.append(f"Category: {category_transition}")
    lines.append(f"List Date: {list_date}")
    if source_url:
        lines.append(f"Source Post: {source_url}")
    if image_url:
        lines.append(f"Original Image: {image_url}")
    lines.extend([
        "",
        "Please double-check details directly on the original published image.",
        "",
        f"Unsubscribe from this alert: {unsubscribe_url}",
    ])
    plain_text = "\n".join(lines)

    cat_row = (
        f'<tr><td style="padding:6px 12px;color:#64748b;">Category</td>'
        f'<td style="padding:6px 12px;font-weight:600;">{html.escape(category_transition)}</td></tr>'
        if category_transition
        else ""
    )
    cta_html = (
        f'<div style="margin:22px 0 12px;">'
        f'<a href="{html.escape(source_url)}" style="display:inline-block;background:#0f766e;color:#ffffff;'
        f'text-decoration:none;padding:10px 18px;border-radius:8px;font-weight:600;font-size:14px;">View Source Post</a>'
        f"</div>"
        if source_url
        else ""
    )

    html_body = f"""<!doctype html>
<html>
<body style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;background:#f8fafc;padding:24px;color:#0f172a;">
  <div style="max-width:560px;margin:0 auto;background:#ffffff;border:1px solid #e2e8f0;border-radius:12px;overflow:hidden;">
    <div style="background:#0f766e;color:#ffffff;padding:20px 24px;">
      <div style="font-size:12px;letter-spacing:0.08em;text-transform:uppercase;opacity:0.85;">Telescope Alert</div>
      <h1 style="margin:6px 0 0;font-size:20px;font-weight:700;">Match found on {html.escape(source_label)}</h1>
    </div>
    <div style="padding:24px;">
      <p style="margin:0 0 16px;font-size:14px;line-height:1.5;color:#334155;">
        A newly indexed document image from <strong>{html.escape(source_label)}</strong> matched your alert subscription.
      </p>
      <table style="width:100%;border-collapse:collapse;background:#f8fafc;border-radius:8px;overflow:hidden;font-size:14px;">
        <tr><td style="padding:6px 12px;color:#64748b;width:40%;">Name</td><td style="padding:6px 12px;font-weight:700;">{html.escape(name)}</td></tr>
        <tr><td style="padding:6px 12px;color:#64748b;">Identifier (masked)</td><td style="padding:6px 12px;font-family:monospace;">{html.escape(identifier)}</td></tr>
        <tr><td style="padding:6px 12px;color:#64748b;">List Format</td><td style="padding:6px 12px;">{html.escape(list_label)}</td></tr>
        {cat_row}
        <tr><td style="padding:6px 12px;color:#64748b;">List Date</td><td style="padding:6px 12px;font-weight:600;">{html.escape(list_date)}</td></tr>
      </table>
      {cta_html}
      <p style="margin:12px 0 0;font-size:12px;color:#64748b;line-height:1.5;">
        Always verify details directly on the original published image.
        <br>
        <a href="{html.escape(unsubscribe_url)}" style="color:#0f766e;">Unsubscribe from this alert</a>
      </p>
    </div>
  </div>
</body>
</html>"""
    return subject, plain_text, html_body


async def send_match_notification(
    settings: Settings,
    subscription: dict[str, Any],
    entry: dict[str, Any],
) -> SendResult:
    """Dispatch match notification via Bot DM or configured Email provider."""
    channel = subscription.get("notify_channel") or "email"
    if channel == "bot_dm":
        dm_text = format_match_dm(
            entry,
            settings.source_label,
            app_name=settings.app_name,
            locale=settings.app_locale,
            bot_username=subscription.get("bot_username"),
            notify_once=bool(subscription.get("notify_once", True)),
        )
        res = await send_bot_dm(settings, subscription.get("bot_chat_id"), dm_text)
        return SendResult(status=res.status, error_message=res.error_message, dm_text=dm_text)

    subject, plain_text, html_body = build_match_email(
        subscription=subscription,
        entry=entry,
        source_label=settings.source_label,
        base_url=settings.base_url,
    )
    recipient = subscription.get("email") or ""
    if not recipient:
        return SendResult(status="failed", error_message="Missing email address")

    provider = settings.email_provider
    if (
        provider == "console"
        or (provider == "resend" and not settings.resend_api_key)
        or (provider == "smtp" and not settings.smtp_host)
    ):
        logger.info(
            "NOTIFICATION [console] recipient=%s subject_len=%d",
            redact_id(recipient),
            len(subject),
        )
        return SendResult(status="logged_only")

    if provider == "resend":
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(
                    "https://api.resend.com/emails",
                    headers={"Authorization": f"Bearer {settings.resend_api_key}"},
                    json={
                        "from": settings.email_from,
                        "to": [recipient],
                        "subject": subject,
                        "text": plain_text,
                        "html": html_body,
                    },
                )
                resp.raise_for_status()
            return SendResult(status="sent")
        except Exception as exc:
            logger.exception("Resend delivery failed for %s", recipient)
            return SendResult(status="failed", error_message=str(exc))

    if provider == "smtp":
        try:
            msg = EmailMessage()
            msg["Subject"] = subject
            msg["From"] = settings.email_from
            msg["To"] = recipient
            msg.set_content(plain_text)
            msg.add_alternative(html_body, subtype="html")
            with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as server:
                server.starttls()
                if settings.smtp_user and settings.smtp_pass:
                    server.login(settings.smtp_user, settings.smtp_pass)
                server.send_message(msg)
            return SendResult(status="sent")
        except Exception as exc:
            logger.exception("SMTP delivery failed for %s", recipient)
            return SendResult(status="failed", error_message=str(exc))

    return SendResult(status="failed", error_message=f"Unsupported email provider: {provider}")
