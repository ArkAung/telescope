"""Generic Bot DM notification sender and webhook command handler."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import httpx

from app.config import Settings
from app.matcher import normalize_identifier, normalize_name

logger = logging.getLogger(__name__)

LIST_TYPE_LABELS = {
    "category_table": "Category Table",
    "id_table": "ID Table",
    "dated_id_table": "Dated ID Table",
    "numbered_list": "Numbered List",
    "non_list": "Notice",
    "unknown": "Published List",
}


@dataclass
class BotSendResult:
    status: str  # "sent" | "logged_only" | "pending_link" | "failed"
    error_message: str | None = None


def format_match_dm(entry: dict[str, Any], source_label: str) -> str:
    """Format a concise direct-message notification for a matched entry."""
    name = entry.get("raw_name") or entry.get("normalized_name") or "Unknown"
    identifier = entry.get("masked_identifier") or "Not listed"
    list_date = entry.get("list_date") or "See source post"
    list_label = LIST_TYPE_LABELS.get(entry.get("list_type", ""), "Published List")
    lines = [
        f"Match found on {source_label}!",
        "",
        f"Name: {name}",
        f"ID (masked): {identifier}",
        f"List: {list_label}",
    ]
    if entry.get("from_category") and entry.get("to_category"):
        lines.append(f"Category: {entry['from_category']} -> {entry['to_category']}")
    lines.append(f"Date: {list_date}")
    if entry.get("source_url"):
        lines.append(f"Source: {entry['source_url']}")
    lines.extend(["", "Please double-check the original published image.", "Send /stop to pause alerts."])
    return "\n".join(lines)


async def send_bot_dm(settings: Settings, chat_id: str | None, text: str) -> BotSendResult:
    """Send a direct message via the configured Bot REST API endpoint."""
    if not chat_id:
        return BotSendResult(status="pending_link")
    base = settings.bot_api_base_url.rstrip("/")
    token = (settings.bot_token or "").strip()
    if not base or not token:
        logger.info("BOT_DM [logged_only] chat_id=%s\n%s", chat_id, text)
        return BotSendResult(status="logged_only")

    url = f"{base}/bot{token}/sendMessage"
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                url,
                json={
                    "chat_id": chat_id,
                    "text": text,
                    "disable_web_page_preview": True,
                },
            )
            resp.raise_for_status()
        return BotSendResult(status="sent")
    except Exception as exc:
        logger.exception("Bot DM delivery failed for chat_id=%s", chat_id)
        return BotSendResult(status="failed", error_message=str(exc))


def _help_text(source_label: str) -> str:
    return "\n".join([
        f"Telescope Alerts ({source_label})",
        "",
        "Commands:",
        "/watch FULL NAME — Alert when your name appears (no ID needed)",
        "/watch FULL NAME AB1256 — Optional partial ID (first 2 letters + 2 digits + last 2 digits)",
        "/search FULL NAME — Check recently indexed lists right now",
        "/link CODE — Link an alert you created on the web page",
        "/list — View your active alerts",
        "/stop — Stop all active alerts for this chat",
    ])


def _split_name_and_optional_id(args: str) -> tuple[str, str | None]:
    tokens = args.strip().split()
    if not tokens:
        return "", None
    if len(tokens) >= 2:
        maybe_id = normalize_identifier(tokens[-1])
        if maybe_id:
            return " ".join(tokens[:-1]), maybe_id
    return " ".join(tokens), None


async def handle_bot_update(
    settings: Settings,
    db: Any,
    payload: dict[str, Any],
) -> tuple[str | None, str | None]:
    """Process an incoming webhook update and return (chat_id, reply_text)."""
    message = payload.get("message") or payload.get("edited_message") or {}
    chat = message.get("chat") or {}
    chat_id_raw = chat.get("id")
    text = (message.get("text") or "").strip()
    if chat_id_raw is None or not text:
        return None, None

    chat_id = str(chat_id_raw)
    parts = text.split(maxsplit=1)
    cmd = parts[0].split("@")[0].lower()
    args = parts[1].strip() if len(parts) > 1 else ""

    if cmd == "/start":
        if args:
            return chat_id, await _handle_link(settings, db, chat_id, args)
        return chat_id, _help_text(settings.source_label)

    if cmd == "/help":
        return chat_id, _help_text(settings.source_label)

    if cmd == "/link":
        if not args:
            return chat_id, "Usage: /link CODE"
        return chat_id, await _handle_link(settings, db, chat_id, args)

    if cmd == "/watch":
        raw_name, masked_id = _split_name_and_optional_id(args)
        norm_name = normalize_name(raw_name)
        if len(norm_name) < 2:
            return (
                chat_id,
                "Usage: /watch FULL NAME or /watch FULL NAME AB1256\n(Partial ID is optional.)",
            )
        sub = db.create_subscription(
            name=raw_name.upper().strip(),
            normalized_name=norm_name,
            masked_identifier=masked_id,
            email="",
            notify_channel="bot_dm",
            bot_chat_id=chat_id,
            notify_once=True,
        )
        from app.pipeline import match_and_notify_for_entries

        matches = await match_and_notify_for_entries(
            settings, db, db.list_entries(limit=5000), subscriptions=[sub]
        )
        id_note = f" (ID: {masked_id})" if masked_id else " (name-only)"
        if matches:
            return chat_id, f"Alert saved for {sub['name']}{id_note} — already found a match!\n\n{matches[0].get('dm_text', '')}"
        return (
            chat_id,
            (
                f"Alert active for {sub['name']}{id_note}.\n"
                f"I'll message you here when it appears on {settings.source_label}. Send /stop anytime."
            ),
        )

    if cmd == "/search":
        if not args:
            return chat_id, "Usage: /search FULL NAME (optional trailing ID like AB1256)"
        raw_name, masked_id = _split_name_and_optional_id(args)
        results = db.search_entries(query=raw_name, masked_identifier=masked_id, limit=8)
        if not results:
            return chat_id, "No matches found in recently indexed lists. Use /watch to get notified automatically."
        lines = [f"Found {len(results)} match(es):"]
        for r in results:
            id_str = r.get("masked_identifier") or "No ID"
            date_str = r.get("list_date") or "No date"
            src = f" — {r['source_url']}" if r.get("source_url") else ""
            lines.append(f"• {r['raw_name']} ({id_str}) | {date_str}{src}")
        return chat_id, "\n".join(lines)

    if cmd == "/list":
        active = db.list_subscriptions_by_chat_id(chat_id)
        if not active:
            return chat_id, "You have no active alerts. Send /watch FULL NAME to start."
        lines = [f"Active alerts ({len(active)}):"]
        for s in active:
            id_str = s.get("masked_identifier") or "name-only"
            lines.append(f"• {s['name']} ({id_str})")
        lines.append("\nSend /stop to pause all alerts.")
        return chat_id, "\n".join(lines)

    if cmd == "/stop":
        count = db.unsubscribe_by_chat_id(chat_id)
        if count == 0:
            return chat_id, "You had no active alerts."
        return chat_id, f"Stopped {count} active alert(s)."

    return chat_id, _help_text(settings.source_label)


async def _handle_link(settings: Settings, db: Any, chat_id: str, code: str) -> str:
    linked = db.link_bot_chat(code.strip(), chat_id)
    if not linked:
        return "That link code was not found or has already been unsubscribed."
    from app.pipeline import match_and_notify_for_entries

    matches = await match_and_notify_for_entries(
        settings, db, db.list_entries(limit=5000), subscriptions=[linked]
    )
    id_note = f" (ID: {linked['masked_identifier']})" if linked.get("masked_identifier") else " (name-only)"
    if matches:
        return f"Connected to {linked['name']}{id_note} — already found a match!\n\n{matches[0].get('dm_text', '')}"
    return "\n".join([
        "Alert activated!",
        "",
        f"Watching: {settings.source_label}",
        f"Name: {linked['name']}{id_note}",
        "",
        "You're all set — I'll message you right here as soon as your name appears on a new list.",
        "",
        "Commands:",
        "/list — View your active alerts",
        "/search NAME — Search indexed lists right now",
        "/watch NAME — Watch another name",
        "/stop — Pause your alerts",
    ])
