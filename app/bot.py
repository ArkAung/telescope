"""Generic Bot DM notification sender and localized button-first webhook handler."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import httpx

from app.config import Settings
from app.matcher import normalize_identifier, normalize_name

logger = logging.getLogger(__name__)

# Backward-compatible English button constants
BTN_SEARCH = "🔍 Search a Name"
BTN_WATCH = "🔔 Watch a Name"
BTN_LIST = "📋 My Alerts"
BTN_STOP = "🛑 Stop Alerts"
BTN_SKIP_ID = "✅ Skip (Name Only)"
BTN_CANCEL = "✖️ Cancel"

_BUTTONS: dict[str, dict[str, str]] = {
    "en": {
        "search": BTN_SEARCH,
        "watch": BTN_WATCH,
        "list": BTN_LIST,
        "stop": BTN_STOP,
        "skip_id": BTN_SKIP_ID,
        "cancel": BTN_CANCEL,
    },
    "my": {
        "search": "🔍 အမည်ရှာရန်",
        "watch": "🔔 စောင့်ကြည့်ရန်",
        "list": "📋 ကျွန်ုပ်၏ စာရင်း",
        "stop": "🛑 ရပ်တန့်ရန်",
        "skip_id": "✅ မထည့်ပါ (အမည်တစ်ခုတည်း)",
        "cancel": "✖️ ပယ်ဖျက်ရန်",
    },
}

_ALL_BTN_SEARCH = {m["search"] for m in _BUTTONS.values()}
_ALL_BTN_WATCH = {m["watch"] for m in _BUTTONS.values()}
_ALL_BTN_LIST = {m["list"] for m in _BUTTONS.values()}
_ALL_BTN_STOP = {m["stop"] for m in _BUTTONS.values()}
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


def format_match_dm(
    entry: dict[str, Any],
    source_label: str,
    app_name: str = "Telescope",
    locale: str = "en",
) -> str:
    """Format a concise direct-message notification for a matched entry."""
    name = entry.get("raw_name") or entry.get("normalized_name") or "Unknown"
    if locale == "my":
        identifier = entry.get("masked_identifier") or "မပါဝင်ပါ"
        list_date = entry.get("list_date") or "မူရင်းပို့စ်တွင် ကြည့်ပါ"
        list_label = _LIST_TYPE_LABELS_MY.get(entry.get("list_type", ""), "ထုတ်ပြန်ထားသော စာရင်း")
        lines = [
            f"စာရင်းထဲမှာ တွေ့ရှိပါပြီ! 🎉 ({app_name})",
            "",
            f"အမည်: {name}",
            f"နံပါတ် (အတို): {identifier}",
            f"စာရင်းအမျိုးအစား: {list_label}",
        ]
        if entry.get("from_category") and entry.get("to_category"):
            lines.append(f"အမျိုးအစားပြောင်းလဲမှု: {entry['from_category']} → {entry['to_category']}")
        lines.append(f"ရက်စွဲ: {list_date}")
        if entry.get("source_url"):
            lines.append(f"မူရင်းပို့စ်: {entry['source_url']}")
        lines.extend([
            "",
            "မူရင်းဓာတ်ပုံကို ဖွင့်ပြီး ထပ်မံတိုက်ဆိုင်စစ်ဆေးပေးပါ။",
            "နောက်ထပ်သတိပေးချက်များ ရပ်ချင်ရင် 「🛑 ရပ်တန့်ရန်」 ကိုနှိပ်နိုင်ပါတယ်။",
        ])
        return "\n".join(lines)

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
        ])
    return "\n".join([
        f"Welcome to {app_name} ({source_label})!",
        "",
        "Tap a button below to get started:",
        f"• {b['search']} — check if a name is already on an indexed list",
        f"• {b['watch']} — get an alert here when a name appears",
        f"• {b['list']} — view your active alerts",
        f"• {b['stop']} — pause all active alerts",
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


async def _handle_link(settings: Settings, db: Any, chat_id: str, code: str) -> str:
    locale = settings.app_locale
    linked = db.link_bot_chat(code.strip(), chat_id)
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


async def handle_bot_update_rich(
    settings: Settings,
    db: Any,
    payload: dict[str, Any],
) -> BotReply | None:
    """Process an incoming webhook update and return a localized BotReply with keyboard markup."""
    message = payload.get("message") or payload.get("edited_message") or {}
    chat = message.get("chat") or {}
    chat_id_raw = chat.get("id")
    text = (message.get("text") or "").strip()[:200]
    if chat_id_raw is None or not text:
        return None

    chat_id = str(chat_id_raw)
    locale = settings.app_locale
    app_name = settings.app_name
    menu = main_menu_markup(locale)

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

    # 3. Slash commands (kept as power-user / deep-link shortcuts)
    if text.startswith("/"):
        db.clear_bot_session(chat_id)
        parts = text.split(maxsplit=1)
        cmd = parts[0].split("@")[0].lower()
        args = parts[1].strip() if len(parts) > 1 else ""

        if cmd == "/start":
            if args:
                return BotReply(chat_id, await _handle_link(settings, db, chat_id, args), menu)
            return BotReply(chat_id, _help_text(settings.source_label, app_name, locale), menu)

        if cmd == "/help":
            return BotReply(chat_id, _help_text(settings.source_label, app_name, locale), menu)

        if cmd == "/link":
            if not args:
                msg = "အသုံးပြုနည်း: /link CODE" if locale == "my" else "Usage: /link CODE"
                return BotReply(chat_id, msg, menu)
            return BotReply(chat_id, await _handle_link(settings, db, chat_id, args), menu)

        if cmd == "/watch":
            if not args:
                db.set_bot_session(chat_id, "awaiting_watch_name")
                return BotReply(chat_id, _prompt_watch_name(locale), cancel_markup(locale))
            raw_name, masked_id = _split_name_and_optional_id(args)
            if len(normalize_name(raw_name)) < 2:
                return BotReply(chat_id, _prompt_short_name(locale), menu)
            reply_text = await _create_watch_reply(settings, db, chat_id, raw_name, masked_id)
            return BotReply(chat_id, reply_text, menu)

        if cmd == "/search":
            if not args:
                db.set_bot_session(chat_id, "awaiting_search")
                return BotReply(chat_id, _prompt_search(locale, settings.id_label_my), cancel_markup(locale))
            return BotReply(chat_id, _run_search_reply(db, args, locale), menu)

        if cmd == "/list":
            return BotReply(chat_id, _list_alerts_reply(db, chat_id, locale), menu)

        if cmd == "/stop":
            return BotReply(chat_id, _stop_alerts_reply(db, chat_id, locale), menu)

        return BotReply(chat_id, _help_text(settings.source_label, app_name, locale), menu)

    # 4. Active guided conversation steps
    session = db.get_bot_session(chat_id)
    if session:
        state = session.get("state")

        if state == "awaiting_search":
            db.clear_bot_session(chat_id)
            return BotReply(chat_id, _run_search_reply(db, text, locale), menu)

        if state == "awaiting_watch_name":
            raw_name, masked_id = _split_name_and_optional_id(text)
            if len(normalize_name(raw_name)) < 2:
                return BotReply(chat_id, _prompt_short_name(locale), cancel_markup(locale))
            clean_name = raw_name.upper().strip()
            if masked_id is not None:
                db.clear_bot_session(chat_id)
                reply_text = await _create_watch_reply(settings, db, chat_id, clean_name, masked_id)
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
                reply_text = await _create_watch_reply(settings, db, chat_id, pending_name, None)
                return BotReply(chat_id, reply_text, menu)

            masked_id = normalize_identifier(text)
            if not masked_id:
                return BotReply(chat_id, _prompt_invalid_id(locale), id_choice_markup(locale))

            db.clear_bot_session(chat_id)
            reply_text = await _create_watch_reply(settings, db, chat_id, pending_name, masked_id)
            return BotReply(chat_id, reply_text, menu)

    # 5. Plain text outside any active flow -> show friendly button menu
    return BotReply(chat_id, _help_text(settings.source_label, app_name, locale), menu)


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
