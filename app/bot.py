"""Generic Bot DM notification sender and button-first webhook handler."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import httpx

from app.config import Settings
from app.matcher import normalize_identifier, normalize_name

logger = logging.getLogger(__name__)

# Persistent Reply Keyboard button labels
BTN_SEARCH = "🔍 Search a Name"
BTN_WATCH = "🔔 Watch a Name"
BTN_LIST = "📋 My Alerts"
BTN_STOP = "🛑 Stop Alerts"
BTN_SKIP_ID = "✅ Skip (Name Only)"
BTN_CANCEL = "✖️ Cancel"

LIST_TYPE_LABELS = {
    "category_table": "Category Table",
    "id_table": "ID Table",
    "dated_id_table": "Dated ID Table",
    "numbered_list": "Numbered List",
    "non_list": "Notice",
    "unknown": "Published List",
}


def main_menu_markup() -> dict[str, Any]:
    return {
        "keyboard": [
            [{"text": BTN_SEARCH}, {"text": BTN_WATCH}],
            [{"text": BTN_LIST}, {"text": BTN_STOP}],
        ],
        "resize_keyboard": True,
        "is_persistent": True,
    }


def cancel_markup() -> dict[str, Any]:
    return {
        "keyboard": [[{"text": BTN_CANCEL}]],
        "resize_keyboard": True,
        "one_time_keyboard": False,
    }


def id_choice_markup() -> dict[str, Any]:
    return {
        "keyboard": [
            [{"text": BTN_SKIP_ID}],
            [{"text": BTN_CANCEL}],
        ],
        "resize_keyboard": True,
        "one_time_keyboard": False,
    }


@dataclass
class BotSendResult:
    status: str  # "sent" | "logged_only" | "pending_link" | "failed"
    error_message: str | None = None


@dataclass
class BotReply:
    chat_id: str
    text: str
    reply_markup: dict[str, Any] | None = None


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
    lines.extend([
        "",
        "Please double-check the original published image.",
        "Tap Stop Alerts anytime to pause future alerts.",
    ])
    return "\n".join(lines)


async def send_bot_dm(
    settings: Settings,
    chat_id: str | None,
    text: str,
    reply_markup: dict[str, Any] | None = None,
) -> BotSendResult:
    """Send a direct message via the configured Bot REST API endpoint."""
    if not chat_id:
        return BotSendResult(status="pending_link")
    base = settings.bot_api_base_url.rstrip("/")
    token = (settings.bot_token or "").strip()
    if not base or not token:
        logger.info("BOT_DM [logged_only] chat_id=%s\n%s", chat_id, text)
        return BotSendResult(status="logged_only")

    url = f"{base}/bot{token}/sendMessage"
    payload: dict[str, Any] = {
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": True,
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
        return BotSendResult(status="sent")
    except Exception as exc:
        logger.exception("Bot DM delivery failed for chat_id=%s", chat_id)
        return BotSendResult(status="failed", error_message=str(exc))


def _help_text(source_label: str) -> str:
    return "\n".join([
        f"Welcome to Telescope ({source_label})!",
        "",
        "Tap a button below to get started:",
        f"• {BTN_SEARCH} — check if a name is already on an indexed list",
        f"• {BTN_WATCH} — get a free alert here when a name appears",
        f"• {BTN_LIST} — view your active alerts",
        f"• {BTN_STOP} — pause all active alerts",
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


def _run_search_reply(db: Any, args: str) -> str:
    raw_name, masked_id = _split_name_and_optional_id(args)
    results = db.search_entries(query=raw_name, masked_identifier=masked_id, limit=8)
    if not results:
        return (
            "No matches found in recently indexed lists.\n\n"
            f"Tap {BTN_WATCH} below to get alerted automatically if the name appears."
        )
    lines = [f"Found {len(results)} match(es):"]
    for r in results:
        id_str = r.get("masked_identifier") or "No ID"
        date_str = r.get("list_date") or "No date"
        src = f" — {r['source_url']}" if r.get("source_url") else ""
        lines.append(f"• {r['raw_name']} ({id_str}) | {date_str}{src}")
    return "\n".join(lines)


async def _create_watch_reply(
    settings: Settings,
    db: Any,
    chat_id: str,
    raw_name: str,
    masked_id: str | None,
) -> str:
    norm_name = normalize_name(raw_name)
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
        return f"Alert saved for {sub['name']}{id_note} — already found a match!\n\n{matches[0].get('dm_text', '')}"
    return (
        f"Alert active for {sub['name']}{id_note}.\n"
        f"I'll message you here as soon as it appears on {settings.source_label}.\n"
        f"Tap {BTN_STOP} anytime to pause alerts."
    )


def _list_alerts_reply(db: Any, chat_id: str) -> str:
    active = db.list_subscriptions_by_chat_id(chat_id)
    if not active:
        return f"You have no active alerts.\n\nTap {BTN_WATCH} below to start."
    lines = [f"Active alerts ({len(active)}):"]
    for s in active:
        id_str = s.get("masked_identifier") or "name-only"
        lines.append(f"• {s['name']} ({id_str})")
    lines.append(f"\nTap {BTN_STOP} to pause all alerts.")
    return "\n".join(lines)


def _stop_alerts_reply(db: Any, chat_id: str) -> str:
    count = db.unsubscribe_by_chat_id(chat_id)
    if count == 0:
        return "You had no active alerts."
    return f"Stopped {count} active alert(s)."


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
        "Use the buttons below anytime to search lists, watch another name, or manage your alerts.",
    ])


async def handle_bot_update_rich(
    settings: Settings,
    db: Any,
    payload: dict[str, Any],
) -> BotReply | None:
    """Process an incoming webhook update and return a BotReply with keyboard markup."""
    message = payload.get("message") or payload.get("edited_message") or {}
    chat = message.get("chat") or {}
    chat_id_raw = chat.get("id")
    text = (message.get("text") or "").strip()
    if chat_id_raw is None or not text:
        return None

    chat_id = str(chat_id_raw)
    menu = main_menu_markup()

    # 1. Cancel always clears state and returns to the main menu
    if text == BTN_CANCEL or text.split()[0].split("@")[0].lower() == "/cancel":
        db.clear_bot_session(chat_id)
        return BotReply(chat_id, "Cancelled. Tap a button below anytime.", menu)

    # 2. Persistent main-menu button taps always reset any previous prompt
    if text == BTN_SEARCH:
        db.set_bot_session(chat_id, "awaiting_search")
        return BotReply(
            chat_id,
            (
                "Who would you like to search for?\n\n"
                "Type the English name (e.g. ALEX MORGAN), or add an optional partial ID at the end "
                "(e.g. ALEX MORGAN AB1256)."
            ),
            cancel_markup(),
        )

    if text == BTN_WATCH:
        db.set_bot_session(chat_id, "awaiting_watch_name")
        return BotReply(
            chat_id,
            "What English name should I watch for you?\n\nJust type the full name (e.g. ALEX MORGAN).",
            cancel_markup(),
        )

    if text == BTN_LIST:
        db.clear_bot_session(chat_id)
        return BotReply(chat_id, _list_alerts_reply(db, chat_id), menu)

    if text == BTN_STOP:
        db.clear_bot_session(chat_id)
        return BotReply(chat_id, _stop_alerts_reply(db, chat_id), menu)

    # 3. Slash commands (kept as power-user / deep-link shortcuts)
    if text.startswith("/"):
        db.clear_bot_session(chat_id)
        parts = text.split(maxsplit=1)
        cmd = parts[0].split("@")[0].lower()
        args = parts[1].strip() if len(parts) > 1 else ""

        if cmd == "/start":
            if args:
                return BotReply(chat_id, await _handle_link(settings, db, chat_id, args), menu)
            return BotReply(chat_id, _help_text(settings.source_label), menu)

        if cmd == "/help":
            return BotReply(chat_id, _help_text(settings.source_label), menu)

        if cmd == "/link":
            if not args:
                return BotReply(chat_id, "Usage: /link CODE", menu)
            return BotReply(chat_id, await _handle_link(settings, db, chat_id, args), menu)

        if cmd == "/watch":
            if not args:
                db.set_bot_session(chat_id, "awaiting_watch_name")
                return BotReply(
                    chat_id,
                    "What English name should I watch for you?\n\nJust type the full name (e.g. ALEX MORGAN).",
                    cancel_markup(),
                )
            raw_name, masked_id = _split_name_and_optional_id(args)
            if len(normalize_name(raw_name)) < 2:
                return BotReply(
                    chat_id,
                    f"Please enter a full English name (at least 2 letters), or tap {BTN_WATCH} below.",
                    menu,
                )
            reply_text = await _create_watch_reply(settings, db, chat_id, raw_name, masked_id)
            return BotReply(chat_id, reply_text, menu)

        if cmd == "/search":
            if not args:
                db.set_bot_session(chat_id, "awaiting_search")
                return BotReply(
                    chat_id,
                    (
                        "Who would you like to search for?\n\n"
                        "Type the English name (e.g. ALEX MORGAN), or add an optional partial ID at the end."
                    ),
                    cancel_markup(),
                )
            return BotReply(chat_id, _run_search_reply(db, args), menu)

        if cmd == "/list":
            return BotReply(chat_id, _list_alerts_reply(db, chat_id), menu)

        if cmd == "/stop":
            return BotReply(chat_id, _stop_alerts_reply(db, chat_id), menu)

        return BotReply(chat_id, _help_text(settings.source_label), menu)

    # 4. Active guided conversation steps
    session = db.get_bot_session(chat_id)
    if session:
        state = session.get("state")

        if state == "awaiting_search":
            db.clear_bot_session(chat_id)
            return BotReply(chat_id, _run_search_reply(db, text), menu)

        if state == "awaiting_watch_name":
            raw_name, masked_id = _split_name_and_optional_id(text)
            if len(normalize_name(raw_name)) < 2:
                return BotReply(
                    chat_id,
                    "Please enter a full English name (at least 2 letters).",
                    cancel_markup(),
                )
            clean_name = raw_name.upper().strip()
            if masked_id is not None:
                db.clear_bot_session(chat_id)
                reply_text = await _create_watch_reply(settings, db, chat_id, clean_name, masked_id)
                return BotReply(chat_id, reply_text, menu)

            db.set_bot_session(chat_id, "awaiting_watch_id", pending_name=clean_name)
            return BotReply(
                chat_id,
                (
                    f"Got it: {clean_name}\n\n"
                    "Want to add an optional partial ID (first 2 letters + 2 digits + last 2 digits, "
                    "e.g. AB1256) to avoid false matches if others share your name?\n\n"
                    f"Tap {BTN_SKIP_ID} or type your 6-character partial ID now:"
                ),
                id_choice_markup(),
            )

        if state == "awaiting_watch_id":
            pending_name = (session.get("pending_name") or "").strip()
            if not pending_name:
                db.clear_bot_session(chat_id)
                return BotReply(chat_id, _help_text(settings.source_label), menu)

            if text == BTN_SKIP_ID or text.lower() in ("skip", "none", "no"):
                db.clear_bot_session(chat_id)
                reply_text = await _create_watch_reply(settings, db, chat_id, pending_name, None)
                return BotReply(chat_id, reply_text, menu)

            masked_id = normalize_identifier(text)
            if not masked_id:
                return BotReply(
                    chat_id,
                    (
                        "I couldn't recognize that ID format. Enter 6 visible characters like AB1256 "
                        f"(or AB12**56), or tap {BTN_SKIP_ID}."
                    ),
                    id_choice_markup(),
                )

            db.clear_bot_session(chat_id)
            reply_text = await _create_watch_reply(settings, db, chat_id, pending_name, masked_id)
            return BotReply(chat_id, reply_text, menu)

    # 5. Plain text outside any active flow -> show friendly button menu
    return BotReply(chat_id, _help_text(settings.source_label), menu)


async def handle_bot_update(
    settings: Settings,
    db: Any,
    payload: dict[str, Any],
) -> tuple[str | None, str | None]:
    """Backward-compatible wrapper returning (chat_id, reply_text)."""
    res = await handle_bot_update_rich(settings, db, payload)
    if res is None:
        return None, None
    return res.chat_id, res.text
