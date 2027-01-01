"""Generic Bot DM notification sender and localized button-first webhook handler."""

from __future__ import annotations

import logging
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

from app.config import Settings
from app.matcher import normalize_identifier, normalize_name
from app.utils import utc_now_iso

logger = logging.getLogger(__name__)

_SUPPORTED_MIME_TYPES = {"image/jpeg", "image/png", "image/webp", "application/pdf"}
_EXT_TO_MIME = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".pdf": "application/pdf",
}
_MAX_BOT_FILE_BYTES = 15_000_000

# Backward-compatible English button constants
BTN_SEARCH = "🔍 Search a Name"
BTN_WATCH = "🔔 Watch a Name"
BTN_LIST = "📋 My Alerts"
BTN_STOP = "🛑 Stop Alerts"
BTN_STATUS = "📊 Latest Post"
BTN_SKIP_ID = "✅ Skip (Name Only)"
BTN_CANCEL = "✖️ Cancel"

_BUTTONS: dict[str, dict[str, str]] = {
    "en": {
        "search": BTN_SEARCH,
        "watch": BTN_WATCH,
        "list": BTN_LIST,
        "stop": BTN_STOP,
        "status": BTN_STATUS,
        "skip_id": BTN_SKIP_ID,
        "cancel": BTN_CANCEL,
    },
    "my": {
        "search": "🔍 အမည်ရှာရန်",
        "watch": "🔔 စောင့်ကြည့်ရန်",
        "list": "📋 ကျွန်ုပ်၏ စာရင်း",
        "stop": "🛑 ရပ်တန့်ရန်",
        "status": "📊 နောက်ဆုံး ရရှိ ပို့စ်",
        "skip_id": "✅ မထည့်ပါ (အမည်တစ်ခုတည်း)",
        "cancel": "✖️ ပယ်ဖျက်ရန်",
    },
}

_ALL_BTN_SEARCH = {m["search"] for m in _BUTTONS.values()}
_ALL_BTN_WATCH = {m["watch"] for m in _BUTTONS.values()}
_ALL_BTN_LIST = {m["list"] for m in _BUTTONS.values()}
_ALL_BTN_STOP = {m["stop"] for m in _BUTTONS.values()}
_ALL_BTN_STATUS = {m["status"] for m in _BUTTONS.values()}
_ALL_BTN_SKIP_ID = {m["skip_id"] for m in _BUTTONS.values()}
_ALL_BTN_CANCEL = {m["cancel"] for m in _BUTTONS.values()}

LIST_TYPE_LABELS = {
    "category_table": "Category Table",
    "id_table": "ID Table",
    "dated_id_table": "Dated ID Table",
    "numbered_list": "Numbered List",
    "non_list": "Notice",
    "unknown": "Published List",
}

_LIST_TYPE_LABELS_MY = {
    "category_table": "အမျိုးအစားပြောင်း စာရင်း",
    "id_table": "နံပါတ်ပါ စာရင်း",
    "dated_id_table": "ရက်စွဲပါ စာရင်း",
    "numbered_list": "အမှတ်စဉ် စာရင်း",
    "non_list": "အသိပေးချက်",
    "unknown": "ထုတ်ပြန်ထားသော စာရင်း",
}


def _btns(locale: str) -> dict[str, str]:
    return _BUTTONS.get(locale, _BUTTONS["en"])


def main_menu_markup(locale: str = "en") -> dict[str, Any]:
    b = _btns(locale)
    return {
        "keyboard": [
            [{"text": b["search"]}, {"text": b["watch"]}],
            [{"text": b["list"]}, {"text": b["stop"]}],
            [{"text": b["status"]}],
        ],
        "resize_keyboard": True,
        "is_persistent": True,
    }


def cancel_markup(locale: str = "en") -> dict[str, Any]:
    b = _btns(locale)
    return {
        "keyboard": [[{"text": b["cancel"]}]],
        "resize_keyboard": True,
        "one_time_keyboard": False,
    }


def id_choice_markup(locale: str = "en") -> dict[str, Any]:
    b = _btns(locale)
    return {
        "keyboard": [
            [{"text": b["skip_id"]}],
            [{"text": b["cancel"]}],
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


def _normalize_bot_username(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip().lstrip("@")
    if re.fullmatch(r"[A-Za-z0-9_]{3,64}", cleaned):
        return cleaned
    return None


def format_match_dm(
    entry: dict[str, Any],
    source_label: str,
    app_name: str = "Telescope",
    locale: str = "en",
    bot_username: str | None = None,
    notify_once: bool = True,
) -> str:
    """Format a concise direct-message notification for a matched entry."""
    name = entry.get("raw_name") or entry.get("normalized_name") or "Unknown"
    handle = _normalize_bot_username(bot_username)
    mention = f"@{handle} " if handle else ""
    if locale == "my":
        identifier = entry.get("masked_identifier") or "မပါဝင်ပါ"
        list_date = entry.get("list_date") or "မူရင်းပို့စ်တွင် ကြည့်ပါ"
        list_label = _LIST_TYPE_LABELS_MY.get(entry.get("list_type", ""), "ထုတ်ပြန်ထားသော စာရင်း")
        footer_line = (
            "ဒီအမည်အတွက် သတိပေးချက်ကို အလိုအလျောက် ပိတ်ပြီးပါပြီ။ "
            "အမည်တူလူလွဲဖြစ်နေရင် (သို့) နောက်ထပ်အမည် စောင့်ကြည့်ချင်ရင် "
            "「🔔 စောင့်ကြည့်ရန်」 ကိုနှိပ်ပြီး ပြန်ထည့်နိုင်ပါတယ်။"
            if notify_once
            else "နောက်ထပ်သတိပေးချက်များ ရပ်ချင်ရင် 「🛑 ရပ်တန့်ရန်」 ကိုနှိပ်နိုင်ပါတယ်။"
        )
        lines = [
            f"🎉🎉🎉 {mention}စာရင်းထဲမှာ တွေ့ရှိပါပြီ! 🎉🎉🎉",
            "",
            f"🎊 အမည်: {name}",
            f"🆔 နံပါတ် (အတို): {identifier}",
            f"📋 စာရင်းအမျိုးအစား: {list_label}",
        ]
        if entry.get("from_category") and entry.get("to_category"):
            lines.append(f"🔄 အမျိုးအစားပြောင်းလဲမှု: {entry['from_category']} → {entry['to_category']}")
        lines.append(f"📅 ရက်စွဲ: {list_date}")
        if entry.get("source_url"):
            lines.append(f"🔗 မူရင်းပို့စ်: {entry['source_url']}")
        lines.extend([
            "",
            f"🎉 မူရင်းဓာတ်ပုံကို ဖွင့်ပြီး ထပ်မံတိုက်ဆိုင်စစ်ဆေးပေးပါ။ ({app_name})",
            footer_line,
        ])
        return "\n".join(lines)

    identifier = entry.get("masked_identifier") or "Not listed"
    list_date = entry.get("list_date") or "See source post"
    list_label = LIST_TYPE_LABELS.get(entry.get("list_type", ""), "Published List")
    footer_line = (
        "This alert has been automatically completed. Tap Watch a Name if this was someone else with the same name or you want to watch another name."
        if notify_once
        else "Tap Stop Alerts anytime to pause future alerts."
    )
    lines = [
        f"🎉🎉🎉 {mention}Match found on {source_label}! 🎉🎉🎉",
        "",
        f"🎊 Name: {name}",
        f"🆔 ID (masked): {identifier}",
        f"📋 List: {list_label}",
    ]
    if entry.get("from_category") and entry.get("to_category"):
        lines.append(f"🔄 Category: {entry['from_category']} -> {entry['to_category']}")
    lines.append(f"📅 Date: {list_date}")
    if entry.get("source_url"):
        lines.append(f"🔗 Source: {entry['source_url']}")
    lines.extend([
        "",
        "🎉 Please double-check the original published image.",
        footer_line,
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
        from app.utils import redact_id

        logger.info("BOT_DM [logged_only] chat=%s", redact_id(chat_id))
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
        from app.utils import redact_id

        logger.exception("Bot DM delivery failed for chat=%s", redact_id(chat_id))
        return BotSendResult(status="failed", error_message=str(exc))


def _help_text(source_label: str, app_name: str = "Telescope", locale: str = "en") -> str:
    b = _btns(locale)
    if locale == "my":
        return "\n".join([
            f"မင်္ဂလာပါ! {app_name} မှ ကြိုဆိုပါတယ်။ 👋",
            "",
            "အောက်ပါ ခလုတ်များကို နှိပ်ပြီး အလွယ်တကူ အသုံးပြုနိုင်ပါတယ် —",
            "",
            f"• {b['search']} — စာရင်းထဲမှာ မိမိအမည် ပါဝင်ပြီးပြီလား ချက်ချင်းရှာရန်",
            f"• {b['watch']} — စာရင်းအသစ်ထွက်လာရင် ချက်ချင်းအကြောင်းကြားပေးဖို့ မှတ်ထားရန်",
            f"• {b['list']} — လက်ရှိစောင့်ကြည့်နေတဲ့ အမည်များကို ကြည့်ရန်",
            f"• {b['stop']} — သတိပေးချက်များ အားလုံးကို ရပ်ထားရန်",
            f"• {b['status']} — နောက်ဆုံး စစ်ဆေးချိန်နှင့် မူရင်းပို့စ်လင့်ခ် ကြည့်ရန်",
        ])
    return "\n".join([
        f"Welcome to {app_name} ({source_label})!",
        "",
        "Tap a button below to get started:",
        f"• {b['search']} — check if a name is already on an indexed list",
        f"• {b['watch']} — get an alert here when a name appears",
        f"• {b['list']} — view your active alerts",
        f"• {b['stop']} — pause all active alerts",
        f"• {b['status']} — see last check time and latest source post link",
    ])


def _prompt_search(locale: str, id_label_my: str = "") -> str:
    if locale == "my":
        label = id_label_my.strip() or "နံပါတ်အတို"
        return (
            "ဘယ်အမည်ကို ရှာချင်ပါသလဲ?\n\n"
            "အင်္ဂလိပ်လို အမည်ရိုက်ထည့်ပေးပါ (ဥပမာ - ALEX MORGAN)။\n"
            f"{label} ထပ်ထည့်ပြီးလည်း ရှာနိုင်ပါတယ် (ဥပမာ - ALEX MORGAN AB1256)။"
        )
    return (
        "Who would you like to search for?\n\n"
        "Type the English name (e.g. ALEX MORGAN), or add an optional partial ID at the end "
        "(e.g. ALEX MORGAN AB1256)."
    )


def _prompt_watch_name(locale: str) -> str:
    if locale == "my":
        return (
            "ဘယ်အမည်ကို စောင့်ကြည့်ပေးရမလဲ?\n\n"
            "အင်္ဂလိပ်လို အမည်အပြည့်အစုံ ရိုက်ထည့်ပေးပါ (ဥပမာ - ALEX MORGAN)။"
        )
    return "What English name should I watch for you?\n\nJust type the full name (e.g. ALEX MORGAN)."


def _prompt_short_name(locale: str) -> str:
    if locale == "my":
        return "အင်္ဂလိပ်အမည် အပြည့်အစုံ (အနည်းဆုံး စာလုံး ၂ လုံး) ရိုက်ထည့်ပေးပါ။"
    return "Please enter a full English name (at least 2 letters)."


def _prompt_watch_id(clean_name: str, locale: str, id_label_my: str = "") -> str:
    b = _btns(locale)
    if locale == "my":
        label = id_label_my.strip() or "နံပါတ်အတို"
        return (
            f"မှတ်ထားပါပြီ: {clean_name} ✅\n\n"
            f"နာမည်တူတွေနဲ့ မမှားအောင် {label} "
            "(ရှေ့စာလုံး ၂ လုံး + ဂဏန်း ၂ လုံး + နောက်ဆုံးဂဏန်း ၂ လုံး၊ ဥပမာ - AB1256) "
            "ထပ်ထည့်ချင်ပါသလား?\n\n"
            f"မထည့်ချင်ရင် 「{b['skip_id']}」 ကိုနှိပ်ပါ (သို့) {label} ရိုက်ထည့်ပေးပါ —"
        )
    return (
        f"Got it: {clean_name}\n\n"
        "Want to add an optional partial ID (first 2 letters + 2 digits + last 2 digits, "
        "e.g. AB1256) to avoid false matches if others share your name?\n\n"
        f"Tap {b['skip_id']} or type your 6-character partial ID now:"
    )


def _prompt_invalid_id(locale: str) -> str:
    b = _btns(locale)
    if locale == "my":
        return (
            "နံပါတ်ပုံစံ မမှန်သေးပါ။ ဥပမာ AB1256 (သို့) AB12**56 လို ၆ လုံးရိုက်ထည့်ပေးပါ။\n"
            f"မထည့်ချင်ရင် 「{b['skip_id']}」 ကိုနှိပ်နိုင်ပါတယ်။"
        )
    return (
        "I couldn't recognize that ID format. Enter 6 visible characters like AB1256 "
        f"(or AB12**56), or tap {b['skip_id']}."
    )


def _cancel_text(locale: str) -> str:
    if locale == "my":
        return "ပယ်ဖျက်လိုက်ပါပြီ။ အောက်က ခလုတ်များကို အချိန်မရွေး ပြန်နှိပ်နိုင်ပါတယ်။"
    return "Cancelled. Tap a button below anytime."


def _split_name_and_optional_id(args: str) -> tuple[str, str | None]:
    tokens = args.strip().split()
    if not tokens:
        return "", None
    if len(tokens) >= 2:
        maybe_id = normalize_identifier(tokens[-1])
        if maybe_id:
            return " ".join(tokens[:-1]), maybe_id
    return " ".join(tokens), None


def _run_search_reply(db: Any, args: str, locale: str = "en") -> str:
    b = _btns(locale)
    raw_name, masked_id = _split_name_and_optional_id(args)
    if len(normalize_name(raw_name)) < 3 and not masked_id:
        if locale == "my":
            return "အနည်းဆုံး စာလုံး ၃ လုံး (သို့) နံပါတ် ရိုက်ထည့်ပြီး ရှာပေးပါ။"
        return "Please enter at least 3 letters (or include a partial ID)."
    results = db.search_entries(query=raw_name, masked_identifier=masked_id, limit=8)
    if not results:
        if locale == "my":
            return (
                "လက်ရှိစာရင်းများထဲတွင် မတွေ့သေးပါ။\n\n"
                f"စာရင်းအသစ်ထွက်လာရင် အလိုအလျောက် အကြောင်းကြားပေးဖို့ 「{b['watch']}」 ကိုနှိပ်ထားနိုင်ပါတယ်။"
            )
        return (
            "No matches found in recently indexed lists.\n\n"
            f"Tap {b['watch']} below to get alerted automatically if the name appears."
        )
    if locale == "my":
        lines = [f"တွေ့ရှိသည့် အရေအတွက် - {len(results)} ခု —"]
        for r in results:
            id_str = r.get("masked_identifier") or "နံပါတ်မပါ"
            date_str = r.get("list_date") or "ရက်စွဲမပါ"
            src = f"\n  မူရင်းပို့စ်: {r['source_url']}" if r.get("source_url") else ""
            lines.append(f"• {r['raw_name']} ({id_str}) | {date_str}{src}")
        return "\n".join(lines)

    lines = [f"Found {len(results)} match(es):"]
    for r in results:
        id_str = r.get("masked_identifier") or "No ID"
        date_str = r.get("list_date") or "No date"
        src = f" — {r['source_url']}" if r.get("source_url") else ""
        lines.append(f"• {r['raw_name']} ({id_str}) | {date_str}{src}")
    return "\n".join(lines)


MAX_ACTIVE_ALERTS_PER_CHAT = 10


async def _create_watch_reply(
    settings: Settings,
    db: Any,
    chat_id: str,
    raw_name: str,
    masked_id: str | None,
    bot_username: str | None = None,
) -> str:
    locale = settings.app_locale
    b = _btns(locale)
    norm_name = normalize_name(raw_name)
    display_name = raw_name.upper().strip()

    existing = db.list_subscriptions_by_chat_id(chat_id)
    for s in existing:
        if (
            s.get("normalized_name") == norm_name
            and (s.get("masked_identifier") or None) == masked_id
        ):
            if locale == "my":
                id_note = f" (နံပါတ်: {masked_id})" if masked_id else " (အမည်တစ်ခုတည်း)"
                return f"ဒီအမည်ကို စောင့်ကြည့်စာရင်းထဲမှာ ထည့်ထားပြီးသား ဖြစ်ပါတယ်။ ✅\n\nအမည်: {display_name}{id_note}"
            id_note = f" (ID: {masked_id})" if masked_id else " (name-only)"
            return f"You are already watching {display_name}{id_note}."

    if len(existing) >= MAX_ACTIVE_ALERTS_PER_CHAT:
        if locale == "my":
            return (
                "စောင့်ကြည့်စာရင်း အများဆုံး ၁၀ ခု ပြည့်နေပါပြီ။ "
                f"အသစ်ထည့်ချင်ရင် 「{b['stop']}」 ကိုနှိပ်ပြီး အရင်ရှင်းပေးပါ။"
            )
        return (
            f"You already have the maximum of {MAX_ACTIVE_ALERTS_PER_CHAT} active alerts. "
            f"Tap {b['stop']} to clear them before adding more."
        )

    sub = db.create_subscription(
        name=display_name,
        normalized_name=norm_name,
        masked_identifier=masked_id,
        email="",
        notify_channel="bot_dm",
        bot_chat_id=chat_id,
        bot_username=bot_username,
        notify_once=True,
    )
    from app.pipeline import match_and_notify_for_entries

    matches = await match_and_notify_for_entries(
        settings, db, db.list_entries(limit=50000), subscriptions=[sub]
    )
    if locale == "my":
        id_note = f" (နံပါတ်: {masked_id})" if masked_id else " (အမည်တစ်ခုတည်း)"
        if matches:
            return (
                f"{sub['name']}{id_note} ကို မှတ်ထားလိုက်ပါပြီ — စာရင်းထဲမှာ တွေ့ရှိပြီးသား ဖြစ်ပါတယ်။ 🎉\n\n"
                f"{matches[0].get('dm_text', '')}"
            )
        return (
            f"စောင့်ကြည့်ပေးနေပါပြီ! ✅\n\n"
            f"အမည်: {sub['name']}{id_note}\n"
            "စာရင်းအသစ်ထွက်လာလို့ အမည်ပါလာတာနဲ့ ဒီမှာ ချက်ချင်း အကြောင်းကြားပေးပါမယ်။\n\n"
            f"ရပ်ချင်ရင် 「{b['stop']}」 ကို အချိန်မရွေး နှိပ်နိုင်ပါတယ်။"
        )

    id_note = f" (ID: {masked_id})" if masked_id else " (name-only)"
    if matches:
        return f"Alert saved for {sub['name']}{id_note} — already found a match!\n\n{matches[0].get('dm_text', '')}"
    return (
        f"Alert active for {sub['name']}{id_note}.\n"
        f"I'll message you here as soon as it appears on {settings.source_label}.\n"
        f"Tap {b['stop']} anytime to pause alerts."
    )


def _list_alerts_reply(db: Any, chat_id: str, locale: str = "en") -> str:
    b = _btns(locale)
    active = db.list_subscriptions_by_chat_id(chat_id)
    if locale == "my":
        if not active:
            return f"လက်ရှိ စောင့်ကြည့်နေတဲ့ အမည် မရှိသေးပါ။\n\nစတင်ဖို့ 「{b['watch']}」 ကိုနှိပ်ပါ။"
        lines = [f"လက်ရှိ စောင့်ကြည့်နေတဲ့ စာရင်း ({len(active)} ခု):"]
        for s in active:
            id_str = s.get("masked_identifier") or "အမည်တစ်ခုတည်း"
            lines.append(f"• {s['name']} ({id_str})")
        lines.append(f"\nအားလုံးရပ်ချင်ရင် 「{b['stop']}」 ကိုနှိပ်နိုင်ပါတယ်။")
        return "\n".join(lines)

    if not active:
        return f"You have no active alerts.\n\nTap {b['watch']} below to start."
    lines = [f"Active alerts ({len(active)}):"]
    for s in active:
        id_str = s.get("masked_identifier") or "name-only"
        lines.append(f"• {s['name']} ({id_str})")
    lines.append(f"\nTap {b['stop']} to pause all alerts.")
    return "\n".join(lines)


def _stop_alerts_reply(db: Any, chat_id: str, locale: str = "en") -> str:
    count = db.unsubscribe_by_chat_id(chat_id)
    if locale == "my":
        if count == 0:
            return "လက်ရှိ စောင့်ကြည့်နေတဲ့ အမည် မရှိသေးပါ။"
        return f"သတိပေးချက် {count} ခုလုံးကို ရပ်တန့်လိုက်ပါပြီ။ ✅"
    if count == 0:
        return "You had no active alerts."
    return f"Stopped {count} active alert(s)."


_UTC_PLUS_8 = timezone(timedelta(hours=8))


def _format_status_timestamp(raw_iso: str | None) -> str:
    if not raw_iso:
        return "—"
    try:
        dt = datetime.fromisoformat(str(raw_iso))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.astimezone(_UTC_PLUS_8).strftime("%Y-%m-%d %H:%M (UTC+8)")
    except ValueError:
        return str(raw_iso)


def _status_reply(db: Any, app_name: str = "Telescope", locale: str = "en") -> str:
    stats = db.get_stats() or {}
    last_scan = stats.get("last_scan") if isinstance(stats.get("last_scan"), dict) else None
    checked_raw = (last_scan.get("finished_at") or last_scan.get("started_at")) if last_scan else None
    last_status = str(last_scan.get("status") or "").lower() if last_scan else ""

    posts_count = int(stats.get("posts_count", 0) or 0)
    entries_count = int(stats.get("entries_count", 0) or 0)

    source_url = ""
    list_date = ""
    posted_at = ""
    latest_entries = db.list_entries(limit=1)
    if latest_entries:
        top = latest_entries[0]
        source_url = str(top.get("source_url") or "").strip()
        list_date = str(top.get("list_date") or "").strip()
        posted_at = str(top.get("posted_at") or "").strip()
    else:
        recent_posts = db.list_recent_posts(limit=1)
        if recent_posts:
            top_post = recent_posts[0]
            source_url = str(top_post.get("source_url") or "").strip()
            posted_at = str(top_post.get("posted_at") or "").strip()
            list_dates = top_post.get("list_dates") or []
            if list_dates:
                list_date = str(list_dates[-1]).strip()

    if locale == "my":
        checked_str = _format_status_timestamp(checked_raw) if checked_raw else "မစစ်ဆေးရသေးပါ"
        lines = [
            f"📊 {app_name} အခြေအနေ",
            "",
            f"🕒 နောက်ဆုံး စစ်ဆေးချိန်: {checked_str}",
            f"📋 စာရင်းအရေအတွက်: {posts_count:,} ပို့စ် · အမည် {entries_count:,} ခု",
        ]
        if list_date:
            lines.append(f"📅 နောက်ဆုံးစာရင်း ရက်စွဲ: {list_date}")
        if posted_at:
            lines.append(f"🗓 နောက်ဆုံးပို့စ် တင်ချိန်: {_format_status_timestamp(posted_at)}")
        if source_url:
            lines.append(f"🔗 နောက်ဆုံး မူရင်းပို့စ်: {source_url}")
        if last_status == "failed":
            lines.append("\n⚠️ နောက်ဆုံး စစ်ဆေးမှု မအောင်မြင်ပါ။ မကြာမီ ပြန်လည်စစ်ဆေးပါမယ်။")
        return "\n".join(lines)

    checked_str = _format_status_timestamp(checked_raw) if checked_raw else "Not checked yet"
    lines = [
        f"📊 {app_name} Status",
        "",
        f"🕒 Last checked: {checked_str}",
        f"📋 Indexed: {posts_count:,} posts · {entries_count:,} names",
    ]
    if list_date:
        lines.append(f"📅 Latest list date: {list_date}")
    if posted_at:
        lines.append(f"🗓 Latest post time: {_format_status_timestamp(posted_at)}")
    if source_url:
        lines.append(f"🔗 Latest source post: {source_url}")
    if last_status == "failed":
        lines.append("\n⚠️ The last check failed and will retry on the next run.")
    return "\n".join(lines)


async def _handle_link(
    settings: Settings,
    db: Any,
    chat_id: str,
    code: str,
    bot_username: str | None = None,
) -> str:
    locale = settings.app_locale
    linked = db.link_bot_chat(code.strip(), chat_id, bot_username=bot_username)
    if not linked:
        if locale == "my":
            return "ဒီချိတ်ဆက်ကုဒ်ကို ရှာမတွေ့ပါ (သို့) ပယ်ဖျက်ပြီးသား ဖြစ်နေပါတယ်။"
        return "That link code was not found or has already been unsubscribed."
    from app.pipeline import match_and_notify_for_entries

    matches = await match_and_notify_for_entries(
        settings, db, db.list_entries(limit=50000), subscriptions=[linked]
    )
    if locale == "my":
        id_note = f" (နံပါတ်: {linked['masked_identifier']})" if linked.get("masked_identifier") else " (အမည်တစ်ခုတည်း)"
        if matches:
            return (
                f"{linked['name']}{id_note} နှင့် ချိတ်ဆက်ပြီးပါပြီ — စာရင်းထဲမှာ တွေ့ရှိပြီးသား ဖြစ်ပါတယ်။ 🎉\n\n"
                f"{matches[0].get('dm_text', '')}"
            )
        return "\n".join([
            f"{settings.app_name} စတင်စောင့်ကြည့်နေပါပြီ! ✅",
            "",
            f"အမည်: {linked['name']}{id_note}",
            "",
            "စာရင်းအသစ်ထွက်လာလို့ အမည်ပါလာတာနဲ့ ဒီမှာ ချက်ချင်း အကြောင်းကြားပေးပါမယ်။",
            "",
            "အောက်ပါ ခလုတ်များကို နှိပ်ပြီး အချိန်မရွေး ရှာဖွေနိုင် / ထပ်မှတ်နိုင်ပါတယ်။",
        ])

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


def is_admin_chat(settings: Settings, chat_id: str) -> bool:
    """Return True when chat_id matches the configured ADMIN_CHAT_ID in constant time."""
    admin_id = (settings.admin_chat_id or "").strip()
    if not admin_id:
        return False
    return secrets.compare_digest(str(chat_id).strip(), admin_id)


async def download_bot_file(
    settings: Settings,
    file_id: str,
    max_bytes: int = _MAX_BOT_FILE_BYTES,
) -> bytes:
    """Fetch a file uploaded or forwarded to the bot via getFile + file download endpoint."""
    base_url = settings.bot_api_base_url.rstrip("/")
    token = settings.bot_token or ""
    if not base_url or not token:
        raise RuntimeError("BOT_API_BASE_URL and BOT_TOKEN must be configured to download files.")

    async with httpx.AsyncClient(timeout=30.0) as client:
        meta_resp = await client.get(f"{base_url}/bot{token}/getFile", params={"file_id": file_id})
        meta_resp.raise_for_status()
        meta_json = meta_resp.json()
        file_path = str((meta_json.get("result") or {}).get("file_path") or "").strip()
        if not file_path or file_path.startswith("/") or ".." in file_path or "://" in file_path:
            raise ValueError("Invalid file_path returned by Bot API getFile.")

        file_resp = await client.get(f"{base_url}/file/bot{token}/{file_path}")
        file_resp.raise_for_status()
        raw_len = file_resp.headers.get("content-length")
        if raw_len and raw_len.isdigit() and int(raw_len) > max_bytes:
            raise ValueError(f"File size exceeds limit ({max_bytes} bytes).")
        if len(file_resp.content) > max_bytes:
            raise ValueError(f"File size exceeds limit ({max_bytes} bytes).")
        return file_resp.content


def _extract_media_attachment(message: dict[str, Any]) -> dict[str, Any] | None:
    doc = message.get("document")
    if isinstance(doc, dict) and doc.get("file_id"):
        file_name = str(doc.get("file_name") or "document").strip()
        mime_type = str(doc.get("mime_type") or "").strip().lower()
        if mime_type not in _SUPPORTED_MIME_TYPES:
            ext = Path(file_name).suffix.lower()
            mime_type = _EXT_TO_MIME.get(ext, "")
        if mime_type in _SUPPORTED_MIME_TYPES:
            return {
                "file_id": str(doc["file_id"]),
                "file_name": file_name,
                "mime_type": mime_type,
                "file_size": int(doc.get("file_size") or 0),
            }

    photos = message.get("photo")
    if isinstance(photos, list) and photos:
        largest = photos[-1]
        if isinstance(largest, dict) and largest.get("file_id"):
            return {
                "file_id": str(largest["file_id"]),
                "file_name": "photo.jpg",
                "mime_type": "image/jpeg",
                "file_size": int(largest.get("file_size") or 0),
            }
    return None


def _extract_forward_metadata(settings: Settings, message: dict[str, Any]) -> dict[str, Any]:
    username = ""
    fwd_msg_id: int | None = None
    fwd_date: int | None = None

    origin = message.get("forward_origin")
    if isinstance(origin, dict) and origin.get("type") == "channel":
        chat_obj = origin.get("chat") or {}
        username = str(chat_obj.get("username") or "").strip()
        if origin.get("message_id") is not None:
            fwd_msg_id = int(origin["message_id"])
        if origin.get("date") is not None:
            fwd_date = int(origin["date"])
    else:
        fwd_chat = message.get("forward_from_chat")
        if isinstance(fwd_chat, dict):
            username = str(fwd_chat.get("username") or "").strip()
        if message.get("forward_from_message_id") is not None:
            fwd_msg_id = int(message["forward_from_message_id"])
        if message.get("forward_date") is not None:
            fwd_date = int(message["forward_date"])

    post_id = fwd_msg_id if fwd_msg_id is not None else 1_000_000 + int(message.get("message_id") or 0)
    source_name = username or "forwarded"
    deep_base = settings.bot_deep_link_base.rstrip("/")
    source_url = f"{deep_base}/{username}/{fwd_msg_id}" if (username and fwd_msg_id is not None and deep_base) else ""
    raw_ts = fwd_date if fwd_date is not None else message.get("date")
    if raw_ts is not None:
        posted_at = datetime.fromtimestamp(int(raw_ts), tz=UTC).isoformat()
    else:
        posted_at = utc_now_iso()

    return {
        "post_id": post_id,
        "source_name": source_name,
        "source_url": source_url,
        "posted_at": posted_at,
    }


async def _handle_admin_media_ingest(
    settings: Settings,
    db: Any,
    chat_id: str,
    message: dict[str, Any],
    attachment: dict[str, Any],
) -> BotReply:
    menu = main_menu_markup(settings.app_locale)
    file_name = attachment["file_name"]
    mime_type = attachment["mime_type"]
    file_size = int(attachment.get("file_size") or 0)

    if file_size > _MAX_BOT_FILE_BYTES:
        return BotReply(chat_id, f"Skipped {file_name}: file exceeds 15 MB limit.", menu)
    if not settings.bot_api_base_url.strip() or not settings.bot_token:
        return BotReply(
            chat_id,
            "Cannot download forwarded file: BOT_API_BASE_URL and BOT_TOKEN are not configured on the server.",
            menu,
        )

    from app.ocr import compute_image_sha256, extract_with_gemini, extract_with_rapidocr
    from app.pipeline import ingest_posts

    try:
        file_bytes = await download_bot_file(settings, attachment["file_id"])
    except Exception as exc:
        logger.warning("Admin media download failed for %s: %s", file_name, exc)
        return BotReply(chat_id, f"Download failed for {file_name}: {exc}", menu)

    try:
        if mime_type == "application/pdf":
            if not settings.gemini_api_key:
                return BotReply(
                    chat_id,
                    f"Cannot process PDF ({file_name}): GEMINI_API_KEY is not configured on the server.",
                    menu,
                )
            ocr_res = await extract_with_gemini(
                file_bytes,
                api_key=settings.gemini_api_key,
                model=settings.gemini_model,
                mime_type="application/pdf",
            )
        elif settings.gemini_api_key:
            ocr_res = await extract_with_gemini(
                file_bytes,
                api_key=settings.gemini_api_key,
                model=settings.gemini_model,
                mime_type=mime_type,
            )
        else:
            try:
                ocr_res = extract_with_rapidocr(file_bytes)
            except ImportError:
                return BotReply(
                    chat_id,
                    f"Cannot OCR {file_name}: GEMINI_API_KEY is required in lightweight cloud mode.",
                    menu,
                )
    except Exception as exc:
        logger.warning("Admin media OCR failed for %s: %s", file_name, exc)
        return BotReply(chat_id, f"OCR failed for {file_name}: {exc}", menu)

    meta = _extract_forward_metadata(settings, message)
    caption = str(message.get("caption") or "").strip()
    img_sha = compute_image_sha256(file_bytes)
    post_payload = {
        "post_id": meta["post_id"],
        "source_name": meta["source_name"],
        "source_url": meta["source_url"],
        "posted_at": meta["posted_at"],
        "caption": caption,
        "context_caption": caption,
        "photo_count": 1,
        "doc_count": 1 if mime_type == "application/pdf" else 0,
        "status": "processed",
        "images": [
            {
                "image_index": 0,
                "image_url": "",
                "image_sha256": img_sha,
                "message_url": meta["source_url"],
                "doc_type": ocr_res.doc_type,
                "list_date": ocr_res.list_date,
                "ocr_engine": ocr_res.ocr_engine,
                "entries": [e.to_dict() for e in ocr_res.entries],
            }
        ],
    }
    res = await ingest_posts(settings, db, [post_payload], notify=True)
    summary = (
        f"Processed {file_name}\n"
        f"Post ID: {meta['post_id']}\n"
        f"Type: {ocr_res.doc_type}\n"
        f"Date: {ocr_res.list_date or 'none'}\n"
        f"Entries: {res.get('entries_ingested', 0)}\n"
        f"Matches: {res.get('matches_found', 0)}"
    )
    return BotReply(chat_id, summary, menu)


def _action_rate_limit_text(locale: str) -> str:
    if locale == "my":
        return "တောင်းဆိုမှု အကြိမ်အရေအတွက် များနေပါပြီ။ ခဏနေပြီး ပြန်လည် စမ်းကြည့်ပေးပါ။"
    return "You've reached the limit for this action. Please wait a bit and try again."


def _check_chat_limit(
    limiter: Any,
    settings: Settings,
    chat_id: str,
    bucket: str,
    limit: int,
    window_seconds: int,
) -> bool:
    if limiter is None or not settings.rate_limit_enabled or is_admin_chat(settings, chat_id):
        return True
    allowed, _ = limiter.check(bucket, chat_id, limit=limit, window_seconds=window_seconds)
    return bool(allowed)


async def handle_bot_update_rich(
    settings: Settings,
    db: Any,
    payload: dict[str, Any],
    limiter: Any = None,
) -> BotReply | None:
    """Process an incoming webhook update and return a localized BotReply with keyboard markup."""
    message = payload.get("message") or payload.get("edited_message") or {}
    chat = message.get("chat") or {}
    chat_id_raw = chat.get("id")
    if chat_id_raw is None:
        return None

    chat_id = str(chat_id_raw)
    sender = message.get("from") or {}
    bot_username = _normalize_bot_username(sender.get("username") or chat.get("username"))
    locale = settings.app_locale
    app_name = settings.app_name
    menu = main_menu_markup(locale)

    # Admin-only forwarded media/document ingestion (ignored safely for non-admin chats)
    attachment = _extract_media_attachment(message)
    if attachment is not None:
        if is_admin_chat(settings, chat_id):
            return await _handle_admin_media_ingest(settings, db, chat_id, message, attachment)
        return BotReply(chat_id, _help_text(settings.source_label, app_name, locale), menu)

    text = (message.get("text") or "").strip()[:200]
    if not text:
        return None

    # Zero-DB helper command to look up chat ID (works even during quota exhaustion)
    if text.startswith("/"):
        cmd_first = text.split(maxsplit=1)[0].split("@")[0].lower()
        if cmd_first in ("/id", "/myid"):
            return BotReply(chat_id, f"Chat ID: {chat_id}", menu)

    # 1. Cancel always clears state and returns to the main menu
    if text in _ALL_BTN_CANCEL or text.split()[0].split("@")[0].lower() == "/cancel":
        db.clear_bot_session(chat_id)
        return BotReply(chat_id, _cancel_text(locale), menu)

    # 2. Persistent main-menu button taps always reset any previous prompt
    if text in _ALL_BTN_SEARCH:
        db.set_bot_session(chat_id, "awaiting_search")
        return BotReply(chat_id, _prompt_search(locale, settings.id_label_my), cancel_markup(locale))

    if text in _ALL_BTN_WATCH:
        db.set_bot_session(chat_id, "awaiting_watch_name")
        return BotReply(chat_id, _prompt_watch_name(locale), cancel_markup(locale))

    if text in _ALL_BTN_LIST:
        db.clear_bot_session(chat_id)
        return BotReply(chat_id, _list_alerts_reply(db, chat_id, locale), menu)

    if text in _ALL_BTN_STOP:
        db.clear_bot_session(chat_id)
        return BotReply(chat_id, _stop_alerts_reply(db, chat_id, locale), menu)

    if text in _ALL_BTN_STATUS:
        db.clear_bot_session(chat_id)
        if not _check_chat_limit(limiter, settings, chat_id, "bot_status_min", limit=10, window_seconds=60):
            return BotReply(chat_id, _action_rate_limit_text(locale), menu)
        return BotReply(chat_id, _status_reply(db, app_name, locale), menu)

    def _allow_search() -> bool:
        return (
            _check_chat_limit(limiter, settings, chat_id, "bot_search_min", limit=10, window_seconds=60)
            and _check_chat_limit(limiter, settings, chat_id, "bot_search_day", limit=50, window_seconds=86_400)
        )

    def _allow_link() -> bool:
        return (
            _check_chat_limit(limiter, settings, chat_id, "bot_link_min", limit=5, window_seconds=60)
            and _check_chat_limit(limiter, settings, chat_id, "bot_link_day", limit=15, window_seconds=86_400)
        )

    def _allow_watch() -> bool:
        return _check_chat_limit(limiter, settings, chat_id, "bot_watch_day", limit=15, window_seconds=86_400)

    # 3. Slash commands (kept as power-user / deep-link shortcuts)
    if text.startswith("/"):
        db.clear_bot_session(chat_id)
        parts = text.split(maxsplit=1)
        cmd = parts[0].split("@")[0].lower()
        args = parts[1].strip() if len(parts) > 1 else ""

        if cmd == "/start":
            if args:
                if not _allow_link():
                    return BotReply(chat_id, _action_rate_limit_text(locale), menu)
                return BotReply(
                    chat_id,
                    await _handle_link(settings, db, chat_id, args, bot_username=bot_username),
                    menu,
                )
            return BotReply(chat_id, _help_text(settings.source_label, app_name, locale), menu)

        if cmd == "/help":
            return BotReply(chat_id, _help_text(settings.source_label, app_name, locale), menu)

        if cmd == "/link":
            if not args:
                msg = "အသုံးပြုနည်း: /link CODE" if locale == "my" else "Usage: /link CODE"
                return BotReply(chat_id, msg, menu)
            if not _allow_link():
                return BotReply(chat_id, _action_rate_limit_text(locale), menu)
            return BotReply(
                chat_id,
                await _handle_link(settings, db, chat_id, args, bot_username=bot_username),
                menu,
            )

        if cmd == "/watch":
            if not args:
                db.set_bot_session(chat_id, "awaiting_watch_name")
                return BotReply(chat_id, _prompt_watch_name(locale), cancel_markup(locale))
            raw_name, masked_id = _split_name_and_optional_id(args)
            if len(normalize_name(raw_name)) < 2:
                return BotReply(chat_id, _prompt_short_name(locale), menu)
            if not _allow_watch():
                return BotReply(chat_id, _action_rate_limit_text(locale), menu)
            reply_text = await _create_watch_reply(
                settings, db, chat_id, raw_name, masked_id, bot_username=bot_username
            )
            return BotReply(chat_id, reply_text, menu)

        if cmd == "/search":
            if not args:
                db.set_bot_session(chat_id, "awaiting_search")
                return BotReply(chat_id, _prompt_search(locale, settings.id_label_my), cancel_markup(locale))
            if not _allow_search():
                return BotReply(chat_id, _action_rate_limit_text(locale), menu)
            return BotReply(chat_id, _run_search_reply(db, args, locale), menu)

        if cmd == "/list":
            return BotReply(chat_id, _list_alerts_reply(db, chat_id, locale), menu)

        if cmd == "/stop":
            return BotReply(chat_id, _stop_alerts_reply(db, chat_id, locale), menu)

        if cmd == "/status":
            if not _check_chat_limit(limiter, settings, chat_id, "bot_status_min", limit=10, window_seconds=60):
                return BotReply(chat_id, _action_rate_limit_text(locale), menu)
            return BotReply(chat_id, _status_reply(db, app_name, locale), menu)

        return BotReply(chat_id, _help_text(settings.source_label, app_name, locale), menu)

    # 4. Active guided conversation steps
    session = db.get_bot_session(chat_id)
    if session:
        state = session.get("state")

        if state == "awaiting_search":
            db.clear_bot_session(chat_id)
            if not _allow_search():
                return BotReply(chat_id, _action_rate_limit_text(locale), menu)
            return BotReply(chat_id, _run_search_reply(db, text, locale), menu)

        if state == "awaiting_watch_name":
            raw_name, masked_id = _split_name_and_optional_id(text)
            if len(normalize_name(raw_name)) < 2:
                return BotReply(chat_id, _prompt_short_name(locale), cancel_markup(locale))
            clean_name = raw_name.upper().strip()
            if masked_id is not None:
                db.clear_bot_session(chat_id)
                if not _allow_watch():
                    return BotReply(chat_id, _action_rate_limit_text(locale), menu)
                reply_text = await _create_watch_reply(
                    settings, db, chat_id, clean_name, masked_id, bot_username=bot_username
                )
                return BotReply(chat_id, reply_text, menu)

            db.set_bot_session(chat_id, "awaiting_watch_id", pending_name=clean_name)
            return BotReply(
                chat_id,
                _prompt_watch_id(clean_name, locale, settings.id_label_my),
                id_choice_markup(locale),
            )

        if state == "awaiting_watch_id":
            pending_name = (session.get("pending_name") or "").strip()
            if not pending_name:
                db.clear_bot_session(chat_id)
                return BotReply(chat_id, _help_text(settings.source_label, app_name, locale), menu)

            if text in _ALL_BTN_SKIP_ID or text.lower() in ("skip", "none", "no", "မထည့်ပါ"):
                db.clear_bot_session(chat_id)
                if not _allow_watch():
                    return BotReply(chat_id, _action_rate_limit_text(locale), menu)
                reply_text = await _create_watch_reply(
                    settings, db, chat_id, pending_name, None, bot_username=bot_username
                )
                return BotReply(chat_id, reply_text, menu)

            masked_id = normalize_identifier(text)
            if not masked_id:
                return BotReply(chat_id, _prompt_invalid_id(locale), id_choice_markup(locale))

            db.clear_bot_session(chat_id)
            if not _allow_watch():
                return BotReply(chat_id, _action_rate_limit_text(locale), menu)
            reply_text = await _create_watch_reply(
                settings, db, chat_id, pending_name, masked_id, bot_username=bot_username
            )
            return BotReply(chat_id, reply_text, menu)

    # 5. Plain text outside any active flow -> show friendly button menu
    return BotReply(chat_id, _help_text(settings.source_label, app_name, locale), menu)


async def handle_bot_update(
    settings: Settings,
    db: Any,
    payload: dict[str, Any],
    limiter: Any = None,
) -> tuple[str | None, str | None]:
    """Backward-compatible wrapper returning (chat_id, reply_text)."""
    res = await handle_bot_update_rich(settings, db, payload, limiter=limiter)
    if res is None:
        return None, None
    return res.chat_id, res.text
