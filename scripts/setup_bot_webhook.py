"""Generic helper to register the bot webhook URL and slash-command menu."""

from __future__ import annotations

import os
import sys

import httpx

COMMANDS = [
    {"command": "watch", "description": "Watch a name (optional partial ID)"},
    {"command": "search", "description": "Search indexed lists right now"},
    {"command": "list", "description": "View your active alerts"},
    {"command": "stop", "description": "Pause all active alerts"},
    {"command": "help", "description": "Show alert commands"},
]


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
        wh_resp = client.post(f"{base}/bot{token}/setWebhook", json=webhook_payload)
        wh_resp.raise_for_status()
        wh_data = wh_resp.json()
        print(f"Webhook registered -> {webhook_url} (ok={wh_data.get('ok')})")

        cmd_resp = client.post(f"{base}/bot{token}/setMyCommands", json={"commands": COMMANDS})
        cmd_resp.raise_for_status()
        cmd_data = cmd_resp.json()
        print(f"Bot commands updated (ok={cmd_data.get('ok')})")

        if not wh_data.get("ok") or not cmd_data.get("ok"):
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
