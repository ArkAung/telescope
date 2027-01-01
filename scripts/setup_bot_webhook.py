"""Generic helper to register the bot webhook URL and localized slash-command menu."""

from __future__ import annotations

import os
import sys

import httpx

COMMANDS_BY_LOCALE = {
    "en": [
        {"command": "start", "description": "Start and open menu buttons"},
        {"command": "search", "description": "Search indexed lists right now"},
        {"command": "watch", "description": "Watch a name (optional partial ID)"},
        {"command": "list", "description": "View your active alerts"},
        {"command": "stop", "description": "Pause all active alerts"},
        {"command": "status", "description": "Show last check time and latest post link"},
        {"command": "help", "description": "Show alert instructions"},
    ],
    "my": [
        {"command": "start", "description": "စတင်ရန် / ခလုတ်များဖွင့်ရန်"},
        {"command": "search", "description": "အမည်ရှာရန်"},
        {"command": "watch", "description": "အမည်အသစ် စောင့်ကြည့်ရန်"},
        {"command": "list", "description": "ကျွန်ုပ်၏ စောင့်ကြည့်စာရင်း"},
        {"command": "stop", "description": "သတိပေးချက်များ ရပ်ရန်"},
        {"command": "status", "description": "နောက်ဆုံးစစ်ဆေးချိန်နှင့် ပို့စ်လင့်ခ်"},
        {"command": "help", "description": "အသုံးပြုနည်းကြည့်ရန်"},
    ],
}


def _detect_locale(client: httpx.Client, telescope_url: str) -> str:
    env_locale = os.environ.get("APP_LOCALE", "").strip().lower()
    if env_locale in COMMANDS_BY_LOCALE:
        return env_locale
    try:
        resp = client.get(f"{telescope_url}/api/health", timeout=10.0)
        if resp.status_code == 200:
            detected = str(resp.json().get("app_locale") or "").strip().lower()
            if detected in COMMANDS_BY_LOCALE:
                return detected
    except Exception as exc:
        print(f"Could not detect remote app_locale ({exc}); defaulting to 'en'.")
    return "en"


def main() -> int:
    base = os.environ.get("BOT_API_BASE_URL", "").strip().rstrip("/")
    token = os.environ.get("BOT_TOKEN", "").strip()
    telescope_url = os.environ.get("TELESCOPE_URL", "").strip().rstrip("/")
    webhook_secret = os.environ.get("BOT_WEBHOOK_SECRET", "").strip()

    if not base or not token or not telescope_url:
        print("Bot webhook env vars not fully configured; skipping webhook registration.")
        return 0

    webhook_url = f"{telescope_url}/api/bot/webhook"
    webhook_payload: dict[str, object] = {
        "url": webhook_url,
        "allowed_updates": ["message"],
    }
    if webhook_secret:
        webhook_payload["secret_token"] = webhook_secret

    with httpx.Client(timeout=20.0) as client:
        locale = _detect_locale(client, telescope_url)
        commands = COMMANDS_BY_LOCALE[locale]

        wh_resp = client.post(f"{base}/bot{token}/setWebhook", json=webhook_payload)
        wh_resp.raise_for_status()
        wh_data = wh_resp.json()
        print(f"Webhook registered -> {webhook_url} (ok={wh_data.get('ok')})")

        cmd_resp = client.post(f"{base}/bot{token}/setMyCommands", json={"commands": commands})
        cmd_resp.raise_for_status()
        cmd_data = cmd_resp.json()
        print(f"Bot commands updated (locale={locale}, ok={cmd_data.get('ok')})")

        if not wh_data.get("ok") or not cmd_data.get("ok"):
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
