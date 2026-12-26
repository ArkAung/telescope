"""Integration tests for FastAPI endpoints using a temporary SQLite database."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.db import Database
from app.main import create_app


def _make_client(
    tmp_path: Path,
    admin_api_key: str | None = None,
    bot_webhook_secret: str | None = None,
    bot_handle: str = "",
    bot_deep_link_base: str = "",
) -> tuple[TestClient, Database]:
    settings = Settings(
        data_dir=str(tmp_path),
        source_feed_url="",
        source_label="Sample Feed",
        storage_backend="sqlite",
        enable_scheduler=False,
        email_provider="console",
        admin_api_key=admin_api_key,
        bot_webhook_secret=bot_webhook_secret,
        bot_handle=bot_handle,
        bot_deep_link_base=bot_deep_link_base,
    )
    db = Database(settings.db_path)
    app = create_app(settings=settings, db=db)
    return TestClient(app), db


def test_health_and_homepage(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)
    home = client.get("/")
    assert home.status_code == 200
    assert "Telescope" in home.text
    assert "searchName" in home.text
    assert "subName" in home.text
    assert "togglePartialIdBtn" in home.text
    assert "langMy" in home.text
    assert "langEn" in home.text
    assert "mascot-watch.webp" in home.text
    assert "postsTableBody" not in home.text
    assert "subEmail" not in home.text

    health = client.get("/api/health")
    assert health.status_code == 200
    data = health.json()
    assert data["status"] == "ok"
    assert data["source_label"] == "Sample Feed"
    assert data["storage_backend"] == "sqlite"
    assert data["source_configured"] is False
    assert data["entries_count"] == 0
    assert data["active_subscriptions"] == 0
    assert data["hero_subtitle_en"] == ""
    assert data["hero_subtitle_my"] == ""
    assert data["id_label_en"] == ""
    assert data["id_label_my"] == ""


def test_health_exposes_runtime_copy_overrides(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=str(tmp_path),
        source_feed_url="",
        source_label="Sample Feed",
        storage_backend="sqlite",
        enable_scheduler=False,
        hero_subtitle_en="Custom subtitle",
        hero_subtitle_my="စိတ်ကြိုက် စာသား",
        id_label_en="Entry code",
        id_label_my="စာရင်းနံပါတ်",
    )
    db = Database(settings.db_path)
    client = TestClient(create_app(settings=settings, db=db))
    res = client.get("/api/health")
    assert res.status_code == 200
    data = res.json()
    assert data["hero_subtitle_en"] == "Custom subtitle"
    assert data["hero_subtitle_my"] == "စိတ်ကြိုက် စာသား"
    assert data["id_label_en"] == "Entry code"
    assert data["id_label_my"] == "စာရင်းနံပါတ်"


def test_subscribe_email_automasks_identifier_and_matches_existing_entry(tmp_path: Path) -> None:
    client, db = _make_client(tmp_path)
    db.upsert_post(
        post_id=501,
        source_name="sample",
        source_url="https://example.com/posts/501",
        posted_at="2026-12-24T10:00:00+00:00",
        caption="Published list",
        context_caption="Published list",
        photo_count=1,
        doc_count=0,
        status="processed",
    )
    db.replace_post_image_entries(
        post_id=501,
        image_index=0,
        image_url="https://example.com/list.jpg",
        doc_type="category_table",
        list_date="30-12-2026",
        ocr_engine="rapidocr",
        entries=[
            {
                "row_number": 1,
                "raw_name": "ALPHA BETA",
                "normalized_name": "ALPHABETA",
                "raw_identifier": "AB12**34",
                "masked_identifier": "AB12**34",
                "from_category": "AA",
                "to_category": "BB",
                "list_date": "30-12-2026",
                "list_type": "category_table",
                "confidence": 0.99,
            }
        ],
    )

    resp = client.post(
        "/api/subscriptions",
        json={
            "name": "Alpha Beta",
            "identifier": "AB129934",  # full ID — must be masked immediately
            "notify_channel": "email",
            "email": "user@example.com",
            "notify_once": True,
        },
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["masked_identifier"] == "AB12**34"
    assert "99" not in str(body)
    assert body["status"] == "matched"
    assert len(body["immediate_matches"]) == 1
    assert body["immediate_matches"][0]["notification_status"] == "logged_only"

    with db.connect() as conn:
        row = conn.execute("SELECT masked_identifier, status FROM subscriptions WHERE id = ?", (body["id"],)).fetchone()
        assert row["masked_identifier"] == "AB12**34"
        assert row["status"] == "matched"

    s1 = client.get("/api/search", params={"q": "ALPHA BETA"}).json()
    assert s1["count"] == 1
    s2 = client.get("/api/search", params={"identifier": "AB129934"}).json()
    assert s2["count"] == 1
    assert s2["masked_identifier_query"] == "AB12**34"

    posts = client.get("/api/posts").json()["posts"]
    assert len(posts) == 1
    assert posts[0]["entry_count"] == 1
    assert posts[0]["source_url"] == "https://example.com/posts/501"


def test_subscribe_bot_dm_default_and_deep_link(tmp_path: Path) -> None:
    client, _ = _make_client(
        tmp_path,
        bot_handle="my_alert_bot",
        bot_deep_link_base="https://bot.example.com",
    )
    resp = client.post(
        "/api/subscriptions",
        json={"name": "Morgan Lee", "identifier": "AB1256"},
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["notify_channel"] == "bot_dm"
    assert body["masked_identifier"] == "AB12**56"
    assert body["bot_link_token"]
    assert body["bot_deep_link"] == f"https://bot.example.com/my_alert_bot?start={body['bot_link_token']}"
    assert body["email"] is None


def test_ingest_and_bot_webhook_security(tmp_path: Path) -> None:
    client, db = _make_client(
        tmp_path,
        admin_api_key="ingest-secret",
        bot_webhook_secret="hook-secret",
    )
    sub = db.create_subscription(
        name="TAYLOR KIM",
        normalized_name="TAYLOR KIM",
        masked_identifier="CD12**34",
        notify_channel="bot_dm",
        bot_chat_id="998877",
    )
    assert sub["status"] == "active"

    # Guard enforced on /api/ingest
    assert client.post("/api/ingest", json={"posts": []}).status_code == 401

    ingest_res = client.post(
        "/api/ingest",
        headers={"X-Admin-Key": "ingest-secret"},
        json={
            "posts": [
                {
                    "post_id": 801,
                    "source_name": "sample",
                    "source_url": "https://example.com/posts/801",
                    "posted_at": "2026-12-25T09:00:00+00:00",
                    "images": [
                        {
                            "image_index": 0,
                            "image_url": "https://example.com/img801.jpg",
                            "doc_type": "id_table",
                            "list_date": "10-01-2027",
                            "ocr_engine": "rapidocr",
                            "entries": [
                                {
                                    "row_number": 1,
                                    "raw_name": "TAYLOR KIM",
                                    "normalized_name": "TAYLOR KIM",
                                    "raw_identifier": "CD12**34",
                                    "masked_identifier": "CD12**34",
                                    "list_date": "10-01-2027",
                                    "list_type": "id_table",
                                    "confidence": 0.99,
                                }
                            ],
                        }
                    ],
                }
            ]
        },
    )
    assert ingest_res.status_code == 200
    data = ingest_res.json()
    assert data["posts_ingested"] == 1
    assert data["entries_ingested"] == 1
    assert data["matches_found"] == 1
    assert data["matches"][0]["bot_chat_id"] == "998877"
    assert "dm_text" in data["matches"][0]

    # Guard enforced on /api/bot/webhook
    assert client.post("/api/bot/webhook", json={"message": {"chat": {"id": 1}, "text": "/start"}}).status_code == 401
    hook = client.post(
        "/api/bot/webhook",
        headers={"X-Bot-Webhook-Secret": "hook-secret"},
        json={"message": {"chat": {"id": 998877}, "text": "/search TAYLOR"}},
    )
    assert hook.status_code == 200
    hook_body = hook.json()
    assert "TAYLOR KIM" in hook_body["reply"]
    assert hook_body["method"] == "sendMessage"
    assert hook_body["chat_id"] == 998877
    assert "reply_markup" in hook_body
    assert "keyboard" in hook_body["reply_markup"]


def test_unsubscribe_and_admin_scan_guard(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path, admin_api_key="secret-key")
    sub = client.post(
        "/api/subscriptions",
        json={"name": "Charlie Delta", "identifier": None, "notify_channel": "email", "email": "charlie@example.com"},
    )
    assert sub.status_code == 201
    unsub_url = sub.json()["unsubscribe_url"]
    token = unsub_url.split("token=")[-1]

    # GET /unsubscribe must only render a confirmation form (safe against link-preview bots)
    page = client.get(unsub_url)
    assert page.status_code == 200
    assert "confirm stop alert" in page.text.lower()
    assert 'method="post"' in page.text.lower()
    assert page.headers.get("cache-control") == "no-store"

    # Explicit POST /unsubscribe hard-deletes the subscription
    confirm_page = client.post("/unsubscribe", content=f"token={token}", headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert confirm_page.status_code == 200
    assert "you are unsubscribed" in confirm_page.text.lower()
    assert client.get(unsub_url).status_code == 404
    assert client.post("/api/unsubscribe", params={"token": token}).status_code == 404

    sub2 = client.post(
        "/api/subscriptions",
        json={"name": "Dana Echo", "identifier": None, "notify_channel": "email", "email": "dana@example.com"},
    )
    assert sub2.status_code == 201
    token2 = sub2.json()["unsubscribe_url"].split("token=")[-1]
    api_unsub = client.post("/api/unsubscribe", params={"token": token2})
    assert api_unsub.status_code == 200
    assert api_unsub.json()["status"] == "unsubscribed"
    assert client.post("/api/unsubscribe", params={"token": token2}).status_code == 404

    denied = client.post("/api/scan")
    assert denied.status_code == 401
    bad_key = client.post("/api/scan", headers={"X-Admin-Key": "wrong"})
    assert bad_key.status_code == 401


def test_scan_disabled_message_when_source_unset(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)
    resp = client.post("/api/scan")
    assert resp.status_code == 400
    detail = resp.json()["detail"]
    assert "Direct server scanning is disabled" in detail
    assert "SOURCE_FEED_URL" not in detail


def test_ingest_state_backfill_message_url_and_multitoken_search(tmp_path: Path) -> None:
    client, db = _make_client(tmp_path, admin_api_key="ingest-key")
    db.create_subscription(
        name="ALPHA GAMMA",
        normalized_name="ALPHA GAMMA",
        masked_identifier=None,
        notify_channel="email",
        email="alpha@example.com",
        notify_once=True,
    )

    assert client.get("/api/ingest/state").status_code == 401

    ingest_res = client.post(
        "/api/ingest",
        headers={"X-Admin-Key": "ingest-key"},
        json={
            "notify": False,
            "posts": [
                {
                    "post_id": 901,
                    "source_name": "sample",
                    "source_url": "https://example.com/posts/901",
                    "posted_at": "2026-12-20T09:00:00+00:00",
                    "images": [
                        {
                            "image_index": 0,
                            "image_url": "https://example.com/img901.jpg",
                            "image_sha256": "abc123def456",
                            "message_url": "https://example.com/posts/905?single",
                            "doc_type": "category_table",
                            "list_date": "31-12-2026",
                            "ocr_engine": "rapidocr",
                            "entries": [
                                {
                                    "row_number": 1,
                                    "raw_name": "ALPHABETAGAMMA",
                                    "normalized_name": "ALPHABETAGAMMA",
                                    "raw_identifier": "XY12**99",
                                    "masked_identifier": "XY12**99",
                                    "list_date": "31-12-2026",
                                    "list_type": "category_table",
                                    "confidence": 0.97,
                                }
                            ],
                        }
                    ],
                }
            ],
        },
    )
    assert ingest_res.status_code == 200
    body = ingest_res.json()
    assert body["matches_found"] == 0  # notify=False must not alert during backfill

    state = client.get("/api/ingest/state", headers={"X-Admin-Key": "ingest-key"}).json()
    assert state["processed_post_ids"] == [901]
    assert state["processed_image_hashes"] == ["abc123def456"]
    assert state["lowest_post_id"] == 901
    assert state["highest_post_id"] == 901
    assert state["posts_count"] == 1
    assert state["entries_count"] == 1

    # Active subscription should still be active (not matched during notify=False backfill)
    assert len(db.list_active_subscriptions()) == 1

    # Multi-token search matches spaceless OCR name and exposes exact per-photo message URL
    search_res = client.get("/api/search", params={"q": "ALPHA GAMMA"}).json()
    assert search_res["count"] == 1
    item = search_res["results"][0]
    assert item["raw_name"] == "ALPHABETAGAMMA"
    assert item["source_url"] == "https://example.com/posts/905?single"
    assert item["list_date"] == "31-12-2026"
    assert "raw_identifier" not in item
    assert "image_sha256" not in item


def test_security_headers_and_docs_disabled(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)
    home = client.get("/")
    assert home.status_code == 200
    assert home.headers["x-content-type-options"] == "nosniff"
    assert home.headers["x-frame-options"] == "DENY"
    assert home.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert "camera=()" in home.headers["permissions-policy"]
    csp = home.headers["content-security-policy"]
    assert "default-src 'self'" in csp
    assert "unsafe-inline" not in csp
    assert "frame-ancestors 'none'" in csp

    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_sha256_admin_and_webhook_verifiers(tmp_path: Path) -> None:
    import hashlib

    raw_admin = "admin-token-test-value"
    raw_hook = "hook-token-test-value"
    settings = Settings(
        data_dir=str(tmp_path),
        source_feed_url="",
        source_label="Sample Feed",
        storage_backend="sqlite",
        enable_scheduler=False,
        admin_api_key_sha256=hashlib.sha256(raw_admin.encode("utf-8")).hexdigest(),
        bot_webhook_secret_sha256=hashlib.sha256(raw_hook.encode("utf-8")).hexdigest(),
    )
    db = Database(settings.db_path)
    client = TestClient(create_app(settings=settings, db=db))

    assert client.get("/api/health").json()["requires_admin_key"] is True
    assert client.get("/api/ingest/state").status_code == 401
    assert client.get("/api/ingest/state", headers={"X-Admin-Key": "wrong"}).status_code == 401
    assert client.get("/api/ingest/state", headers={"X-Admin-Key": raw_admin}).status_code == 200

    payload = {"message": {"chat": {"id": 42}, "text": "/start"}}
    assert client.post("/api/bot/webhook", json=payload).status_code == 401
    assert client.post("/api/bot/webhook", headers={"X-Bot-Webhook-Secret": "bad"}, json=payload).status_code == 401
    ok = client.post("/api/bot/webhook", headers={"X-Bot-Webhook-Secret": raw_hook}, json=payload)
    assert ok.status_code == 200
    assert ok.json()["ok"] is True


def test_search_blocks_empty_dump_and_strips_raw_identifier(tmp_path: Path) -> None:
    client, db = _make_client(tmp_path)
    db.upsert_post(
        post_id=910,
        source_name="sample",
        source_url="https://example.com/posts/910",
        posted_at="2026-12-20T09:00:00+00:00",
        caption="List",
        context_caption="List",
        photo_count=1,
        doc_count=0,
        status="processed",
    )
    db.replace_post_image_entries(
        post_id=910,
        image_index=0,
        image_url="https://example.com/img910.jpg",
        doc_type="dated_id_table",
        list_date="30-12-2026",
        ocr_engine="rapidocr",
        entries=[
            {
                "row_number": 1,
                "raw_name": "JANE DOE",
                "normalized_name": "JANE DOE",
                "raw_identifier": "AB123456",
                "masked_identifier": "AB12**56",
                "list_date": "30-12-2026",
                "list_type": "dated_id_table",
                "confidence": 0.99,
            }
        ],
    )

    assert client.get("/api/search", params={"q": ""}).json()["count"] == 0
    assert client.get("/api/search", params={"q": "J"}).json()["count"] == 0
    assert client.get("/api/search", params={"q": "JA"}).json()["count"] == 0
    post_short = client.post("/api/search", json={"q": "JA"})
    assert post_short.status_code == 200
    assert post_short.headers.get("cache-control") == "no-store"
    assert post_short.json()["count"] == 0

    post_res = client.post("/api/search", json={"q": "JANE", "limit": 10})
    assert post_res.status_code == 200
    assert post_res.headers.get("cache-control") == "no-store"
    res = post_res.json()
    assert res["count"] == 1
    assert res["results"][0]["masked_identifier"] == "AB12**56"
    assert "raw_identifier" not in res["results"][0]
    assert "AB123456" not in str(res)

    assert client.post("/api/search", json={"q": "JANE", "limit": 25}).status_code == 422


def test_search_rate_limit_enforces_per_minute_cap(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)
    statuses = [client.post("/api/search", json={"q": "JANE"}).status_code for _ in range(21)]
    assert statuses[:20] == [200] * 20
    assert statuses[20] == 429


def test_rate_limiting_returns_429(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)
    statuses = []
    for _ in range(12):
        r = client.post(
            "/api/subscriptions",
            json={"name": "Alex Morgan", "notify_channel": "bot_dm"},
        )
        statuses.append(r.status_code)
    assert statuses[:10] == [201] * 10
    assert statuses[10] == 429
    assert statuses[11] == 429
    assert "retry-after" in r.headers


def test_ingest_empty_heartbeat_updates_last_scan(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path, admin_api_key="test-admin-key")
    assert client.get("/api/health").json()["last_scan"] is None

    res = client.post(
        "/api/ingest",
        headers={"X-Admin-Key": "test-admin-key"},
        json={"posts": [], "notify": False},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "completed"
    assert body["posts_ingested"] == 0

    health = client.get("/api/health").json()
    assert health["last_scan"] is not None
    assert health["last_scan"]["status"] == "completed"
    assert health["last_scan"]["posts_checked"] == 0


def test_resource_exhausted_returns_503_with_security_headers(tmp_path: Path) -> None:
    class ResourceExhausted(Exception):
        pass

    client, db = _make_client(tmp_path)
    ok_health = client.get("/api/health")
    assert ok_health.status_code == 200
    assert ok_health.headers.get("cache-control") == "public, max-age=60"

    def _boom() -> dict[str, object]:
        raise ResourceExhausted("daily read quota exceeded")

    db.get_stats = _boom  # type: ignore[method-assign]
    res = client.get("/api/health")
    assert res.status_code == 503
    assert res.headers.get("retry-after") == "300"
    assert res.headers.get("x-content-type-options") == "nosniff"
    assert res.headers.get("x-frame-options") == "DENY"
    assert "quota" in res.json()["detail"].lower()


def test_quota_retry_error_returns_503_and_bot_webhook_busy_reply(tmp_path: Path) -> None:
    class RetryError(Exception):
        pass

    client, db = _make_client(tmp_path, bot_webhook_secret="wh-secret")

    def _boom_health() -> dict[str, object]:
        raise RetryError("Timeout of 60.0s exceeded, last exception: 429 Quota limit exceeded")

    db.get_stats = _boom_health  # type: ignore[method-assign]
    res_health = client.get("/api/health")
    assert res_health.status_code == 503
    assert res_health.headers.get("retry-after") == "300"

    def _boom_session(_chat_id: str) -> dict[str, object] | None:
        raise RetryError("Timeout of 60.0s exceeded, last exception: 429 Quota limit exceeded")

    db.clear_bot_session = _boom_session  # type: ignore[method-assign]
    res_bot = client.post(
        "/api/bot/webhook",
        headers={"X-Bot-Webhook-Secret": "wh-secret"},
        json={"message": {"chat": {"id": 9009}, "text": "/start"}},
    )
    assert res_bot.status_code == 200
    body = res_bot.json()
    assert body["ok"] is True
    assert body["method"] == "sendMessage"
    assert body["chat_id"] == 9009
    assert "temporarily busy" in body["text"].lower()
    assert "reply_markup" in body


def test_xff_rightmost_prevents_rate_limit_spoofing_on_cloud_run(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("K_SERVICE", "telescope")
    client, _ = _make_client(tmp_path, admin_api_key="adm-secret")
    statuses = []
    for i in range(11):
        # Spoofed leading IP rotates every request, real rightmost hop stays constant
        res = client.post(
            "/api/subscriptions",
            headers={"X-Forwarded-For": f"10.0.0.{i}, 203.0.113.9"},
            json={"name": "Alex Morgan", "notify_channel": "bot_dm"},
        )
        statuses.append(res.status_code)
    assert statuses[:10] == [201] * 10
    assert statuses[10] == 429


def test_posts_auth_webhook_fail_closed_and_email_disabled_on_cloud_run(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("K_SERVICE", "telescope")
    client, _ = _make_client(tmp_path, admin_api_key="adm-secret", bot_webhook_secret=None)

    assert client.get("/api/posts").status_code == 401
    ok_posts = client.get("/api/posts", headers={"X-Admin-Key": "adm-secret"})
    assert ok_posts.status_code == 200
    assert ok_posts.headers.get("cache-control") == "no-store"

    # Webhook fails closed when secret is unset on Cloud Run
    assert client.post("/api/bot/webhook", json={"message": {"chat": {"id": 1}, "text": "/start"}}).status_code == 503

    # Email alerts rejected on Cloud Run when email_provider=console
    email_res = client.post(
        "/api/subscriptions",
        json={"name": "Alex Morgan", "notify_channel": "email", "email": "alex@example.com"},
    )
    assert email_res.status_code == 400

    # Valid bot_dm subscription returns Cache-Control: no-store
    sub_res = client.post(
        "/api/subscriptions",
        json={"name": "Alex Morgan", "notify_channel": "bot_dm"},
    )
    assert sub_res.status_code == 201
    assert sub_res.headers.get("cache-control") == "no-store"


def test_oversized_body_without_content_length_and_invalid_content_length(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)
    huge_payload = b'{"name": "' + (b"A" * 20_000) + b'", "notify_channel": "bot_dm"}'
    res_huge = client.post(
        "/api/subscriptions",
        content=huge_payload,
        headers={"Content-Type": "application/json"},
    )
    assert res_huge.status_code == 413

    res_bad_len = client.post(
        "/api/subscriptions",
        content=b'{"name": "Alex Morgan"}',
        headers={"Content-Type": "application/json", "Content-Length": "abc"},
    )
    assert res_bad_len.status_code == 400


def test_bot_webhook_per_chat_rate_limit(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path, bot_webhook_secret="wh-secret")
    last_body: dict[str, object] = {}
    for _ in range(26):
        res = client.post(
            "/api/bot/webhook",
            headers={"X-Bot-Webhook-Secret": "wh-secret"},
            json={"message": {"chat": {"id": 8888}, "text": "/help"}},
        )
        assert res.status_code == 200
        last_body = res.json()
    assert last_body.get("method") == "sendMessage"
    assert "slow down" in str(last_body.get("text", "")).lower()


def test_static_cache_control_and_gzip_compression(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)
    home = client.get("/", headers={"Accept-Encoding": "gzip"})
    assert home.status_code == 200
    assert "max-age=300" in home.headers.get("cache-control", "")
    assert home.headers.get("content-encoding") == "gzip"
    assert home.headers.get("x-content-type-options") == "nosniff"

    img = client.get("/static/img/mascot-watch.webp")
    assert img.status_code == 200
    assert img.headers.get("cache-control") == "public, max-age=86400"

    js = client.get("/static/app.js", headers={"Accept-Encoding": "gzip"})
    assert js.status_code == 200
    assert js.headers.get("content-encoding") == "gzip"
    assert "max-age=300" in js.headers.get("cache-control", "")


def test_corp_header_pending_link_lifecycle_and_daily_cap(tmp_path: Path) -> None:
    from app.security import SlidingWindowLimiter

    client, db = _make_client(tmp_path, bot_webhook_secret="wh-secret")
    home = client.get("/")
    assert home.headers.get("cross-origin-resource-policy") == "same-origin"

    # Unlinked web alert starts as pending_link and is excluded from active scans
    sub_res = client.post("/api/subscriptions", json={"name": "Jordan Blake", "notify_channel": "bot_dm"})
    assert sub_res.status_code == 201
    body = sub_res.json()
    assert body["status"] == "pending_link"
    assert db.list_active_subscriptions() == []

    # Linking in bot activates it
    linked = db.link_bot_chat(body["bot_link_token"], "55555")
    assert linked is not None and linked["status"] == "active"
    assert len(db.list_active_subscriptions()) == 1

    # SlidingWindowLimiter preserves 24h bucket during _prune
    lim = SlidingWindowLimiter(max_keys=100)
    lim.check("subscribe_daily", "1.2.3.4", limit=25, window_seconds=86400)
    lim._prune(now=1e9)  # far future only drops after 24h
    assert ("subscribe_daily", "1.2.3.4") not in lim._buckets
    lim.check("subscribe_daily", "5.6.7.8", limit=25, window_seconds=86400)
    lim._prune(now=lim._buckets[("subscribe_daily", "5.6.7.8")][-1] + 1800.0)  # 30m later must still be kept
    assert ("subscribe_daily", "5.6.7.8") in lim._buckets

    # Verify daily cap (25/day) fires independently of per-minute cap (10/min)
    app_lim = client.app.state.limiter  # type: ignore[attr-defined]
    for _ in range(25):
        app_lim.check("subscribe_daily", "testclient", limit=25, window_seconds=86400)
    over = client.post("/api/subscriptions", json={"name": "Taylor Reed", "notify_channel": "bot_dm"})
    assert over.status_code == 429


def test_delete_post_endpoint_auth_and_cleanup(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path, admin_api_key="adm-secret")
    ingest = client.post(
        "/api/ingest",
        headers={"X-Admin-Key": "adm-secret"},
        json={
            "posts": [
                {
                    "post_id": 999999,
                    "source_name": "smoke_test",
                    "source_url": "https://example.com",
                    "status": "processed",
                    "images": [
                        {
                            "image_index": 0,
                            "doc_type": "name_id_list",
                            "ocr_engine": "smoke_test",
                            "entries": [
                                {
                                    "row_number": 1,
                                    "raw_name": "SAMPLE SMOKE ENTRY",
                                    "normalized_name": "SAMPLE SMOKE ENTRY",
                                    "masked_identifier": "ZZ99**00",
                                }
                            ],
                        }
                    ],
                }
            ],
            "notify": False,
        },
    )
    assert ingest.status_code == 200
    assert client.post("/api/search", json={"q": "SAMPLE SMOKE ENTRY"}).json()["count"] == 1

    # Missing or wrong admin key -> 401
    assert client.delete("/api/posts/999999").status_code == 401
    assert client.delete("/api/posts/999999", headers={"X-Admin-Key": "wrong"}).status_code == 401

    # Valid admin key -> deletes post and removes entry from search
    deleted = client.delete("/api/posts/999999", headers={"X-Admin-Key": "adm-secret"})
    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": True, "post_id": 999999}
    assert client.post("/api/search", json={"q": "SAMPLE SMOKE ENTRY"}).json()["count"] == 0

    # Deleting again -> 404
    assert client.delete("/api/posts/999999", headers={"X-Admin-Key": "adm-secret"}).status_code == 404
