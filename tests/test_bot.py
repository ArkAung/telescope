"""Unit tests for the generic Bot DM command handler and notifier formatting."""

from __future__ import annotations

from pathlib import Path

from app.bot import format_match_dm, handle_bot_update
from app.config import Settings
from app.db import Database


def _setup(tmp_path: Path) -> tuple[Settings, Database]:
    settings = Settings(
        data_dir=str(tmp_path),
        source_label="Sample Feed",
        bot_api_base_url="",
        bot_token=None,
    )
    db = Database(settings.db_path)
    db.upsert_post(
        post_id=701,
        source_name="sample",
        source_url="https://example.com/posts/701",
        posted_at="2026-12-25T08:00:00+00:00",
        caption="Published list",
        context_caption="Published list",
        photo_count=1,
        doc_count=0,
        status="processed",
    )
    db.replace_post_image_entries(
        post_id=701,
        image_index=0,
        image_url="https://example.com/img701.jpg",
        doc_type="id_table",
        list_date="05-01-2027",
        ocr_engine="rapidocr",
        entries=[
            {
                "row_number": 1,
                "raw_name": "ALEX MORGAN",
                "normalized_name": "ALEX MORGAN",
                "raw_identifier": "AB12**56",
                "masked_identifier": "AB12**56",
                "from_category": None,
                "to_category": None,
                "list_date": "05-01-2027",
                "list_type": "id_table",
                "confidence": 0.98,
            }
        ],
    )
    return settings, db


async def test_bot_start_help_and_search(tmp_path: Path) -> None:
    settings, db = _setup(tmp_path)
    cid, reply = await handle_bot_update(settings, db, {"message": {"chat": {"id": 1001}, "text": "/start"}})
    assert cid == "1001"
    assert reply and "/watch" in reply

    _, s_reply = await handle_bot_update(settings, db, {"message": {"chat": {"id": 1001}, "text": "/search ALEX"}})
    assert s_reply and "ALEX MORGAN" in s_reply and "AB12**56" in s_reply


async def test_bot_watch_name_only_and_partial_id_and_stop(tmp_path: Path) -> None:
    settings, db = _setup(tmp_path)

    # Watch a future name (no match yet)
    _, r1 = await handle_bot_update(settings, db, {"message": {"chat": {"id": 2002}, "text": "/watch JORDAN LEE"}})
    assert r1 and "Alert active for JORDAN LEE (name-only)" in r1

    # /list shows it
    _, r_list = await handle_bot_update(settings, db, {"message": {"chat": {"id": 2002}, "text": "/list"}})
    assert r_list and "JORDAN LEE" in r_list

    # Watch existing entry with 6-char partial ID -> instant match
    _, r2 = await handle_bot_update(
        settings,
        db,
        {"message": {"chat": {"id": 2002}, "text": "/watch ALEX MORGAN AB1256"}},
    )
    assert r2 and "already found a match" in r2 and "AB12**56" in r2

    # /stop pauses remaining active alert
    _, r_stop = await handle_bot_update(settings, db, {"message": {"chat": {"id": 2002}, "text": "/stop"}})
    assert r_stop and "Stopped 1" in r_stop


async def test_bot_link_connects_web_subscription(tmp_path: Path) -> None:
    settings, db = _setup(tmp_path)
    sub = db.create_subscription(
        name="ALEX MORGAN",
        normalized_name="ALEX MORGAN",
        masked_identifier="AB12**56",
        notify_channel="bot_dm",
        bot_chat_id=None,
    )
    code = sub["bot_link_token"]
    cid, reply = await handle_bot_update(settings, db, {"message": {"chat": {"id": 3003}, "text": f"/link {code}"}})
    assert cid == "3003"
    assert reply and "ALEX MORGAN" in reply and "already found a match" in reply

    dm = format_match_dm(db.list_entries()[0], "Sample Feed")
    assert "Sample Feed" in dm and "https://example.com/posts/701" in dm
