"""Integration tests for FastAPI endpoints using a temporary SQLite database."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.db import Database
from app.main import create_app


def _make_client(tmp_path: Path, admin_api_key: str | None = None) -> tuple[TestClient, Database]:
    settings = Settings(
        data_dir=str(tmp_path),
        source_feed_url="",
        source_label="Sample Feed",
        enable_scheduler=False,
        email_provider="console",
        admin_api_key=admin_api_key,
    )
    db = Database(settings.db_path)
    app = create_app(settings=settings, db=db)
    return TestClient(app), db


def test_health_and_homepage(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)
    home = client.get("/")
    assert home.status_code == 200
    assert "Telescope" in home.text
    assert "modeNameOnly" in home.text
    assert "modePartialId" in home.text

    health = client.get("/api/health")
    assert health.status_code == 200
    data = health.json()
    assert data["status"] == "ok"
    assert data["source_label"] == "Sample Feed"
    assert data["source_configured"] is False
    assert data["entries_count"] == 0
    assert data["active_subscriptions"] == 0


def test_subscribe_automasks_identifier_and_matches_existing_entry(tmp_path: Path) -> None:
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

    # Verify raw identifier is NOT stored in SQLite
    with db.connect() as conn:
        row = conn.execute("SELECT masked_identifier, status FROM subscriptions WHERE id = ?", (body["id"],)).fetchone()
        assert row["masked_identifier"] == "AB12**34"
        assert row["status"] == "matched"

    # Search works with spaceless name and full/masked identifier input
    s1 = client.get("/api/search", params={"q": "ALPHA BETA"}).json()
    assert s1["count"] == 1
    s2 = client.get("/api/search", params={"identifier": "AB129934"}).json()
    assert s2["count"] == 1
    assert s2["masked_identifier_query"] == "AB12**34"

    # Posts endpoint returns summary
    posts = client.get("/api/posts").json()["posts"]
    assert len(posts) == 1
    assert posts[0]["entry_count"] == 1
    assert posts[0]["source_url"] == "https://example.com/posts/501"


def test_unsubscribe_and_admin_scan_guard(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path, admin_api_key="secret-key")
    sub = client.post(
        "/api/subscriptions",
        json={"name": "Charlie Delta", "identifier": None, "email": "charlie@example.com"},
    )
    assert sub.status_code == 201
    unsub_url = sub.json()["unsubscribe_url"]
    token = unsub_url.split("token=")[-1]

    page = client.get(unsub_url)
    assert page.status_code == 200
    assert "unsubscribed" in page.text.lower()

    api_unsub = client.get("/api/unsubscribe", params={"token": token})
    assert api_unsub.status_code == 200
    assert api_unsub.json()["status"] == "unsubscribed"

    # Admin key enforced on /api/scan
    denied = client.post("/api/scan")
    assert denied.status_code == 401
    bad_key = client.post("/api/scan", headers={"X-Admin-Key": "wrong"})
    assert bad_key.status_code == 401


def test_subscribe_name_only_and_partial_identifier(tmp_path: Path) -> None:
    client, db = _make_client(tmp_path)
    db.upsert_post(
        post_id=601,
        source_name="sample",
        source_url="https://example.com/posts/601",
        posted_at="2026-12-25T10:00:00+00:00",
        caption="Published list",
        context_caption="Published list",
        photo_count=1,
        doc_count=0,
        status="processed",
    )
    db.replace_post_image_entries(
        post_id=601,
        image_index=0,
        image_url="https://example.com/list2.jpg",
        doc_type="id_table",
        list_date="02-01-2027",
        ocr_engine="rapidocr",
        entries=[
            {
                "row_number": 1,
                "raw_name": "ECHO FOXTROT",
                "normalized_name": "ECHO FOXTROT",
                "raw_identifier": "AB12**34",
                "masked_identifier": "AB12**34",
                "from_category": None,
                "to_category": None,
                "list_date": "02-01-2027",
                "list_type": "id_table",
                "confidence": 0.99,
            }
        ],
    )

    # Name-only alert succeeds without identifier and immediately matches
    name_only = client.post(
        "/api/subscriptions",
        json={"name": "Echo Foxtrot", "identifier": None, "email": "nameonly@example.com"},
    )
    assert name_only.status_code == 201
    data_no = name_only.json()
    assert data_no["masked_identifier"] is None
    assert data_no["status"] == "matched"
    assert len(data_no["immediate_matches"]) == 1

    # 6-char partial identifier ("AB12 34") normalizes cleanly to AB12**34
    partial = client.post(
        "/api/subscriptions",
        json={"name": "Echo Foxtrot", "identifier": "AB12 34", "email": "partial@example.com"},
    )
    assert partial.status_code == 201
    data_p = partial.json()
    assert data_p["masked_identifier"] == "AB12**34"
    assert data_p["status"] == "matched"
    assert len(data_p["immediate_matches"]) == 1

    # Search with 6-char partial identifier normalizes to AB12**34
    search_res = client.get("/api/search", params={"identifier": "AB1234"}).json()
    assert search_res["count"] == 1
    assert search_res["masked_identifier_query"] == "AB12**34"
