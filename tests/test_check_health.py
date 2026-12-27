"""Unit tests for scripts/check_health.py."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx

from scripts import check_health


def _make_mock_client(
    *,
    health_status: int = 200,
    health_body: dict[str, Any] | None = None,
    search_status: int = 200,
    search_body: dict[str, Any] | None = None,
    webhook_status: int = 200,
    webhook_body: dict[str, Any] | None = None,
    dm_status: int = 200,
    dm_body: dict[str, Any] | None = None,
    captured_posts: list[tuple[str, dict[str, Any]]] | None = None,
) -> httpx.Client:
    default_health = {
        "status": "ok",
        "posts_count": 79,
        "entries_count": 7287,
        "active_subscriptions": 7,
        "matched_subscriptions": 11,
        "last_scan": {"status": "completed"},
    }
    default_search = {"results": [], "count": 0}
    default_webhook = {
        "ok": True,
        "result": {
            "url": "https://service.example/api/bot/webhook",
            "pending_update_count": 0,
        },
    }
    default_dm = {"ok": True}

    def _handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/health":
            return httpx.Response(health_status, json=health_body if health_body is not None else default_health)
        if path == "/api/search":
            return httpx.Response(search_status, json=search_body if search_body is not None else default_search)
        if path.endswith("/getWebhookInfo"):
            return httpx.Response(webhook_status, json=webhook_body if webhook_body is not None else default_webhook)
        if path.endswith("/sendMessage"):
            if captured_posts is not None:
                captured_posts.append((str(request.url), json.loads(request.content.decode("utf-8"))))
            return httpx.Response(dm_status, json=dm_body if dm_body is not None else default_dm)
        return httpx.Response(404, json={"error": "not found"})

    return httpx.Client(transport=httpx.MockTransport(_handler))


def test_healthy_full_check_and_report() -> None:
    summary = {
        "status": "up_to_date",
        "posts_ingested": 0,
        "entries_ingested": 0,
        "matches_found": 0,
        "dms_sent": 0,
        "dms_failed": 0,
        "errors": 0,
    }
    with _make_mock_client() as client:
        report = check_health.run_health_checks(
            client,
            telescope_url="https://service.example",
            scan_outcome="success",
            summary=summary,
            bot_api_base_url="https://botapi.example",
            bot_token="tok-123",
            now_ts=1_800_000_000.0,
        )
    assert report["healthy"] is True
    assert report["issues"] == []
    assert report["search_ok"] is True
    assert report["webhook"]["checked"] is True
    assert report["webhook"]["ok"] is True
    assert report["health"]["posts_count"] == 79
    msg = check_health.format_admin_report(report, run_url="https://github.com/org/repo/actions/runs/1")
    assert msg.startswith("✅ Telescope Health Check OK")
    assert "search=ok | webhook=ok (pending=0)" in msg
    assert "https://github.com/org/repo/actions/runs/1" in msg


def test_webhook_stale_error_ignored_but_recent_pending_and_mismatch_fail() -> None:
    now = 1_800_000_000.0

    # Stale error (> 2h old) with pending=0 must NOT cause a false alarm
    with _make_mock_client(
        webhook_body={
            "ok": True,
            "result": {
                "url": "https://service.example/api/bot/webhook",
                "pending_update_count": 0,
                "last_error_message": "old timeout",
                "last_error_date": int(now - 9000),
            },
        }
    ) as client:
        stale = check_health.run_health_checks(
            client,
            telescope_url="https://service.example",
            scan_outcome="success",
            summary=None,
            bot_api_base_url="https://botapi.example",
            bot_token="tok-123",
            now_ts=now,
        )
    assert stale["healthy"] is True
    assert stale["webhook"]["has_recent_error"] is False

    # Recent error (< 2h old) MUST fail
    with _make_mock_client(
        webhook_body={
            "ok": True,
            "result": {
                "url": "https://service.example/api/bot/webhook",
                "pending_update_count": 0,
                "last_error_message": "bad gateway",
                "last_error_date": int(now - 300),
            },
        }
    ) as client:
        recent = check_health.run_health_checks(
            client,
            telescope_url="https://service.example",
            scan_outcome="success",
            summary=None,
            bot_api_base_url="https://botapi.example",
            bot_token="tok-123",
            now_ts=now,
        )
    assert recent["healthy"] is False
    assert "webhook has recent delivery error" in recent["issues"]

    # High pending count + URL mismatch MUST fail without leaking raw URL
    with _make_mock_client(
        webhook_body={
            "ok": True,
            "result": {
                "url": "https://other.example/hook",
                "pending_update_count": 12,
            },
        }
    ) as client:
        mismatch = check_health.run_health_checks(
            client,
            telescope_url="https://service.example",
            scan_outcome="success",
            summary=None,
            bot_api_base_url="https://botapi.example",
            bot_token="tok-123",
            now_ts=now,
        )
    assert mismatch["healthy"] is False
    assert "webhook URL mismatch" in mismatch["issues"]
    assert "webhook pending_update_count=12" in mismatch["issues"]
    assert "https://service.example" not in " ".join(mismatch["issues"])
    assert "https://other.example" not in " ".join(mismatch["issues"])


def test_degraded_health_search_and_scan_errors_fail_and_force_notify() -> None:
    bad_summary = {
        "status": "completed",
        "errors": 2,
        "dms_failed": 1,
        "cleaned_up": False,
    }
    with _make_mock_client(health_status=503, search_status=503) as client:
        report = check_health.run_health_checks(
            client,
            telescope_url="https://service.example",
            scan_outcome="failure",
            summary=bad_summary,
            bot_api_base_url="https://botapi.example",
            bot_token="tok-123",
            now_ts=1_800_000_000.0,
        )
    assert report["healthy"] is False
    assert "scan step outcome=failure" in report["issues"]
    assert "scan errors=2" in report["issues"]
    assert "dm failures=1" in report["issues"]
    assert "smoke-test cleanup failed" in report["issues"]
    assert "health endpoint HTTP 503" in report["issues"]
    assert "search endpoint HTTP 503" in report["issues"]
    assert check_health.should_notify_admin(report, "errors_only") is True
    assert check_health.format_admin_report(report).startswith("❌ Telescope Health Check FAILED")


def test_should_notify_admin_modes_and_send_report(tmp_path: Path) -> None:
    idle_report = {"healthy": True, "summary": {"posts_ingested": 0, "matches_found": 0, "dms_sent": 0, "doc_alerts_sent": 0}}
    active_report = {"healthy": True, "summary": {"posts_ingested": 1, "matches_found": 0, "dms_sent": 0, "doc_alerts_sent": 0}}

    assert check_health.should_notify_admin(idle_report, "always") is True
    assert check_health.should_notify_admin(idle_report, "changes_or_errors") is False
    assert check_health.should_notify_admin(active_report, "changes_or_errors") is True
    assert check_health.should_notify_admin(idle_report, "errors_only") is False
    assert check_health.should_notify_admin(active_report, "errors_only") is False

    summary_file = tmp_path / "scan-summary.json"
    summary_file.write_text(json.dumps(active_report["summary"]), encoding="utf-8")
    loaded = check_health.load_scan_summary(str(summary_file))
    assert loaded == active_report["summary"]

    sent: list[tuple[str, dict[str, Any]]] = []
    with _make_mock_client(captured_posts=sent) as client:
        status = check_health.send_admin_report(
            client,
            bot_api_base_url="https://botapi.example",
            bot_token="tok-secret",
            admin_chat_id="99999",
            text="ok",
        )
    assert status == "sent"
    assert len(sent) == 1
    assert sent[0][1]["chat_id"] == "99999"
    assert sent[0][1]["text"] == "ok"
