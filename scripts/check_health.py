"""Post-run live health verifier and optional admin status reporter."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import httpx

_WEBHOOK_PENDING_WARN_THRESHOLD = 10
_WEBHOOK_ERROR_STALE_SECONDS = 7200
_TRANSIENT_STATUSES = (502, 503, 504)


def load_scan_summary(path_str: str | None) -> dict[str, Any] | None:
    """Load scan summary JSON written by scripts/scan_once.py, if present."""
    if not path_str:
        return None
    path = Path(path_str)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _request_once_with_retry(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    json_body: dict[str, Any] | None = None,
    retry_delay: float = 2.0,
) -> httpx.Response:
    for attempt in range(2):
        try:
            resp = client.request(method, url, json=json_body)
            if resp.status_code in _TRANSIENT_STATUSES and attempt == 0:
                time.sleep(retry_delay)
                continue
            return resp
        except httpx.TransportError:
            if attempt == 0:
                time.sleep(retry_delay)
                continue
            raise
    raise AssertionError("unreachable")


def run_health_checks(
    client: httpx.Client,
    *,
    telescope_url: str,
    scan_outcome: str,
    summary: dict[str, Any] | None,
    bot_api_base_url: str = "",
    bot_token: str = "",
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Verify scan outcome, live /api/health, POST /api/search, and Bot API webhook state."""
    base = telescope_url.strip().rstrip("/")
    current_ts = time.time() if now_ts is None else float(now_ts)
    issues: list[str] = []

    # 1. Scan step outcome & summary counters
    outcome = (scan_outcome or "unknown").strip().lower()
    if outcome not in ("success", "unknown", ""):
        issues.append(f"scan step outcome={outcome}")
    if summary:
        if int(summary.get("errors", 0) or 0) > 0:
            issues.append(f"scan errors={int(summary['errors'])}")
        if int(summary.get("dms_failed", 0) or 0) > 0:
            issues.append(f"dm failures={int(summary['dms_failed'])}")
        if summary.get("cleaned_up") is False:
            issues.append("smoke-test cleanup failed")

    # 2. Live /api/health check
    health_info: dict[str, Any] = {"ok": False, "http_status": None}
    try:
        h_resp = _request_once_with_retry(client, "GET", f"{base}/api/health")
        health_info["http_status"] = h_resp.status_code
        if h_resp.status_code != 200:
            issues.append(f"health endpoint HTTP {h_resp.status_code}")
        else:
            h_data = h_resp.json()
            last_scan = h_data.get("last_scan") if isinstance(h_data.get("last_scan"), dict) else {}
            last_scan_status = str(last_scan.get("status") or "")
            health_info.update({
                "ok": h_data.get("status") == "ok" and last_scan_status != "failed",
                "status": h_data.get("status"),
                "posts_count": int(h_data.get("posts_count", 0) or 0),
                "entries_count": int(h_data.get("entries_count", 0) or 0),
                "active_subscriptions": int(h_data.get("active_subscriptions", 0) or 0),
                "matched_subscriptions": int(h_data.get("matched_subscriptions", 0) or 0),
                "last_scan_status": last_scan_status or "unknown",
            })
            if h_data.get("status") != "ok":
                issues.append(f"health status={h_data.get('status')}")
            if last_scan_status == "failed":
                issues.append("last_scan status=failed")
    except Exception as exc:
        issues.append(f"health check error ({type(exc).__name__})")

    # 3. Live POST /api/search check
    search_ok = False
    try:
        s_resp = _request_once_with_retry(
            client,
            "POST",
            f"{base}/api/search",
            json_body={"q": "ZZZHEALTHCHECK", "limit": 1},
        )
        if s_resp.status_code != 200:
            issues.append(f"search endpoint HTTP {s_resp.status_code}")
        else:
            s_data = s_resp.json()
            if isinstance(s_data.get("results"), list):
                search_ok = True
            else:
                issues.append("search response missing results list")
    except Exception as exc:
        issues.append(f"search check error ({type(exc).__name__})")

    # 4. Bot API getWebhookInfo check (when configured)
    webhook_info: dict[str, Any] = {"checked": False, "ok": True}
    bot_base = bot_api_base_url.strip().rstrip("/")
    token = bot_token.strip()
    if bot_base and token:
        webhook_info["checked"] = True
        webhook_info["ok"] = False
        expected_url = f"{base}/api/bot/webhook"
        try:
            w_resp = _request_once_with_retry(client, "GET", f"{bot_base}/bot{token}/getWebhookInfo")
            webhook_info["http_status"] = w_resp.status_code
            if w_resp.status_code != 200:
                issues.append(f"webhook info HTTP {w_resp.status_code}")
            else:
                w_data = w_resp.json()
                result = w_data.get("result") if isinstance(w_data.get("result"), dict) else {}
                pending = int(result.get("pending_update_count", 0) or 0)
                actual_url = str(result.get("url") or "").strip()
                last_err_msg = str(result.get("last_error_message") or "").strip()
                last_err_date = result.get("last_error_date")
                url_matches = actual_url == expected_url
                recent_err = False
                if last_err_msg and isinstance(last_err_date, (int, float)):
                    recent_err = (current_ts - float(last_err_date)) <= _WEBHOOK_ERROR_STALE_SECONDS

                webhook_info.update({
                    "url_matches": url_matches,
                    "pending_update_count": pending,
                    "has_recent_error": recent_err,
                    "ok": bool(w_data.get("ok")) and url_matches and pending < _WEBHOOK_PENDING_WARN_THRESHOLD and not recent_err,
                })
                if not w_data.get("ok"):
                    issues.append("webhook info returned ok=false")
                if not url_matches:
                    issues.append("webhook URL mismatch")
                if pending >= _WEBHOOK_PENDING_WARN_THRESHOLD:
                    issues.append(f"webhook pending_update_count={pending}")
                if recent_err:
                    issues.append("webhook has recent delivery error")
        except Exception as exc:
            issues.append(f"webhook check error ({type(exc).__name__})")

    return {
        "healthy": len(issues) == 0,
        "issues": issues,
        "scan_outcome": outcome,
        "summary": summary,
        "health": health_info,
        "search_ok": search_ok,
        "webhook": webhook_info,
    }


def should_notify_admin(report: dict[str, Any], notify_mode: str) -> bool:
    """Decide whether to send the admin status DM for this report."""
    if not report.get("healthy"):
        return True
    mode = (notify_mode or "always").strip().lower()
    if mode == "always":
        return True
    if mode == "changes_or_errors":
        summary = report.get("summary") or {}
        return any(
            int(summary.get(key, 0) or 0) > 0
            for key in ("posts_ingested", "matches_found", "dms_sent", "doc_alerts_sent")
        )
    return False


def format_admin_report(report: dict[str, Any], *, run_url: str = "") -> str:
    """Format a compact status report suitable for an admin direct message."""
    header = "✅ Telescope Health Check OK" if report.get("healthy") else "❌ Telescope Health Check FAILED"
    summary = report.get("summary") or {}
    scan_status = str(summary.get("status") or report.get("scan_outcome") or "unknown")
    posts_in = int(summary.get("posts_ingested", 0) or 0)
    entries_in = int(summary.get("entries_ingested", 0) or 0)
    matches = int(summary.get("matches_found", 0) or 0)
    dms_sent = int(summary.get("dms_sent", 0) or 0)
    errs = int(summary.get("errors", 0) or 0)

    health = report.get("health") or {}
    h_posts = health.get("posts_count", "?")
    h_entries = health.get("entries_count", "?")
    h_active = health.get("active_subscriptions", "?")

    search_label = "ok" if report.get("search_ok") else "failed"
    wh = report.get("webhook") or {}
    if wh.get("checked"):
        wh_state = "ok" if wh.get("ok") else "issue"
        wh_label = f"{wh_state} (pending={wh.get('pending_update_count', '?')})"
    else:
        wh_label = "skipped"

    lines = [
        header,
        f"Scan: {scan_status} | posts={posts_in} entries={entries_in} matches={matches} dms={dms_sent} errs={errs}",
        f"Service: posts={h_posts} entries={h_entries} active_alerts={h_active}",
        f"Checks: search={search_label} | webhook={wh_label}",
    ]
    issues = report.get("issues") or []
    if issues:
        lines.append("Issues: " + "; ".join(str(item) for item in issues))
    if run_url:
        lines.append(f"Run: {run_url}")
    return "\n".join(lines)


def send_admin_report(
    client: httpx.Client,
    *,
    bot_api_base_url: str,
    bot_token: str,
    admin_chat_id: str,
    text: str,
) -> str:
    """Send the formatted report to ADMIN_CHAT_ID via Bot API."""
    base = bot_api_base_url.strip().rstrip("/")
    token = bot_token.strip()
    chat_id = admin_chat_id.strip()
    if not base or not token or not chat_id:
        return "skipped"
    try:
        resp = client.post(
            f"{base}/bot{token}/sendMessage",
            json={
                "chat_id": chat_id,
                "text": text,
                "disable_web_page_preview": True,
            },
        )
        if resp.status_code == 200 and resp.json().get("ok"):
            return "sent"
        return "failed"
    except Exception:
        return "failed"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify live service health after a scheduled scan run")
    parser.add_argument("--telescope-url", default=os.environ.get("TELESCOPE_URL", ""))
    parser.add_argument("--bot-api-base-url", default=os.environ.get("BOT_API_BASE_URL", ""))
    parser.add_argument("--bot-token", default=os.environ.get("BOT_TOKEN", ""))
    parser.add_argument("--admin-chat-id", default=os.environ.get("ADMIN_CHAT_ID", ""))
    parser.add_argument("--notify-mode", default=os.environ.get("ADMIN_NOTIFY_MODE", "always"))
    parser.add_argument("--scan-outcome", default=os.environ.get("SCAN_OUTCOME", "unknown"))
    parser.add_argument("--summary-file", default=os.environ.get("SCAN_SUMMARY_FILE", ""))
    parser.add_argument("--run-url", default=os.environ.get("RUN_URL", ""))
    args = parser.parse_args(argv)

    telescope_url = (args.telescope_url or "").strip()
    if not telescope_url:
        print("TELESCOPE_URL is not configured; skipping live health check.")
        return 0

    summary = load_scan_summary(args.summary_file or None)
    with httpx.Client(timeout=20.0) as client:
        report = run_health_checks(
            client,
            telescope_url=telescope_url,
            scan_outcome=args.scan_outcome,
            summary=summary,
            bot_api_base_url=args.bot_api_base_url,
            bot_token=args.bot_token,
        )
        admin_dm_status = "skipped"
        if should_notify_admin(report, args.notify_mode):
            report_text = format_admin_report(report, run_url=args.run_url)
            admin_dm_status = send_admin_report(
                client,
                bot_api_base_url=args.bot_api_base_url,
                bot_token=args.bot_token,
                admin_chat_id=args.admin_chat_id,
                text=report_text,
            )

    public_report = {
        "healthy": report["healthy"],
        "issues": report["issues"],
        "scan_outcome": report["scan_outcome"],
        "health": report["health"],
        "search_ok": report["search_ok"],
        "webhook": report["webhook"],
        "admin_dm_status": admin_dm_status,
    }
    print(json.dumps(public_report, indent=2), flush=True)
    return 0 if report["healthy"] else 1


if __name__ == "__main__":
    sys.exit(main())
