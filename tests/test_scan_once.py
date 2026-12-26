"""Unit tests for the self-cleaning smoke-test mode in scripts/scan_once.py."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.bot import BotSendResult
from scripts import scan_once


def test_run_smoke_test_ingests_dispatches_dm_and_cleans_up() -> None:
    calls: list[tuple[str, str, dict | None, str | None]] = []

    async def _fake_request(
        _client: httpx.AsyncClient,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        json: dict | None = None,
        attempts: int = 3,
    ) -> httpx.Response:
        calls.append((method, url, json, headers.get("X-Admin-Key")))
        req = httpx.Request(method, url)
        if method == "POST":
            return httpx.Response(
                200,
                request=req,
                json={
                    "matches_found": 1,
                    "matches": [
                        {
                            "subscription_id": "sub_123",
                            "notify_channel": "bot_dm",
                            "notification_status": "logged_only",
                            "bot_chat_id": "424242",
                            "dm_text": "Synthetic match alert",
                        }
                    ],
                },
            )
        if method == "DELETE":
            return httpx.Response(200, request=req, json={"deleted": True, "post_id": 999999})
        raise AssertionError(f"Unexpected request: {method} {url}")

    dm_mock = AsyncMock(return_value=BotSendResult(status="sent"))

    with (
        patch.object(scan_once, "_request_with_retry", side_effect=_fake_request),
        patch.object(scan_once, "send_bot_dm", dm_mock),
    ):
        result = asyncio.run(
            scan_once._run_smoke_test(
                ingest_url="https://example.invalid/",
                admin_key="adm-secret",
                smoke_name="Sample Smoke Name",
                smoke_id="ZZ9900",
                post_id=999999,
            )
        )

    assert result == {
        "status": "completed",
        "post_id": 999999,
        "matches_found": 1,
        "dms_sent": 1,
        "dms_failed": 0,
        "cleaned_up": True,
    }
    assert len(calls) == 2
    assert calls[0][0] == "POST"
    assert calls[0][1] == "https://example.invalid/api/ingest"
    assert calls[0][3] == "adm-secret"
    assert calls[0][2] is not None
    assert calls[0][2]["notify"] is True
    entry = calls[0][2]["posts"][0]["images"][0]["entries"][0]
    assert entry["raw_name"] == "SAMPLE SMOKE NAME"
    assert entry["masked_identifier"] == "ZZ99**00"
    assert calls[1][0] == "DELETE"
    assert calls[1][1] == "https://example.invalid/api/posts/999999"
    dm_mock.assert_awaited_once()
    assert dm_mock.call_args.args[1] == "424242"
    assert dm_mock.call_args.args[2] == "Synthetic match alert"


def test_run_smoke_test_rejects_invalid_identifier() -> None:
    with pytest.raises(SystemExit):
        asyncio.run(
            scan_once._run_smoke_test(
                ingest_url="https://example.invalid",
                admin_key="adm-secret",
                smoke_name="Sample Smoke Name",
                smoke_id="bad",
            )
        )
