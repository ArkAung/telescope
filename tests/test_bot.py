"""Unit tests for the generic Bot DM command handler and notifier formatting."""

from __future__ import annotations

from pathlib import Path

from app.bot import (
    BTN_CANCEL,
    BTN_LIST,
    BTN_SEARCH,
    BTN_SKIP_ID,
    BTN_STATUS,
    BTN_STOP,
    BTN_WATCH,
    format_match_dm,
    handle_bot_update,
    handle_bot_update_rich,
)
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
    res = await handle_bot_update_rich(settings, db, {"message": {"chat": {"id": 1001}, "text": "/start"}})
    assert res is not None
    assert res.chat_id == "1001"
    assert BTN_SEARCH in res.text and BTN_WATCH in res.text
    assert res.reply_markup and "keyboard" in res.reply_markup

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


async def test_bot_guided_button_flows(tmp_path: Path) -> None:
    settings, db = _setup(tmp_path)
    chat = {"id": 4004}

    # 1. Search button -> type name -> match + main menu keyboard
    r = await handle_bot_update_rich(settings, db, {"message": {"chat": chat, "text": BTN_SEARCH}})
    assert r and "Who would you like to search" in r.text
    r = await handle_bot_update_rich(settings, db, {"message": {"chat": chat, "text": "ALEX"}})
    assert r and "ALEX MORGAN" in r.text and r.reply_markup and r.reply_markup["keyboard"][0][0]["text"] == BTN_SEARCH

    # 2. Watch button -> enter future name -> skip ID -> active alert
    r = await handle_bot_update_rich(settings, db, {"message": {"chat": chat, "text": BTN_WATCH}})
    assert r and "English name" in r.text
    r = await handle_bot_update_rich(settings, db, {"message": {"chat": chat, "text": "TAYLOR LEE"}})
    assert r and BTN_SKIP_ID in r.text
    r = await handle_bot_update_rich(settings, db, {"message": {"chat": chat, "text": BTN_SKIP_ID}})
    assert r and "Alert active for TAYLOR LEE (name-only)" in r.text

    # 3. Watch button -> invalid ID reprompt -> valid 6-char ID -> instant match
    await handle_bot_update_rich(settings, db, {"message": {"chat": chat, "text": BTN_WATCH}})
    await handle_bot_update_rich(settings, db, {"message": {"chat": chat, "text": "ALEX MORGAN"}})
    r = await handle_bot_update_rich(settings, db, {"message": {"chat": chat, "text": "???"}})
    assert r and "couldn't recognize" in r.text
    r = await handle_bot_update_rich(settings, db, {"message": {"chat": chat, "text": "AB1256"}})
    assert r and "already found a match" in r.text and "AB12**56" in r.text

    # 4. List & Stop buttons
    r = await handle_bot_update_rich(settings, db, {"message": {"chat": chat, "text": BTN_LIST}})
    assert r and "TAYLOR LEE" in r.text
    r = await handle_bot_update_rich(settings, db, {"message": {"chat": chat, "text": BTN_STOP}})
    assert r and "Stopped 1" in r.text

    # 5. Cancel mid-flow restores main menu cleanly
    await handle_bot_update_rich(settings, db, {"message": {"chat": chat, "text": BTN_WATCH}})
    r = await handle_bot_update_rich(settings, db, {"message": {"chat": chat, "text": BTN_CANCEL}})
    assert r and "Cancelled" in r.text and r.reply_markup and r.reply_markup["keyboard"][0][0]["text"] == BTN_SEARCH
    assert db.get_bot_session("4004") is None


async def test_bot_my_locale_buttons_and_brand_name(tmp_path: Path) -> None:
    _, db = _setup(tmp_path)
    settings = Settings(
        data_dir=str(tmp_path),
        app_name="Wait & Watch",
        app_locale="my",
        source_label="Published Lists",
        bot_api_base_url="",
        bot_token=None,
    )
    chat = {"id": 5005}

    start_res = await handle_bot_update_rich(settings, db, {"message": {"chat": chat, "text": "/start"}})
    assert start_res is not None
    assert "Wait & Watch" in start_res.text
    assert "Telescope" not in start_res.text
    assert start_res.reply_markup
    row0 = start_res.reply_markup["keyboard"][0]
    assert row0[0]["text"] == "🔍 အမည်ရှာရန်"
    assert row0[1]["text"] == "🔔 စောင့်ကြည့်ရန်"

    # Guided watch flow in localized mode
    await handle_bot_update_rich(settings, db, {"message": {"chat": chat, "text": "🔔 စောင့်ကြည့်ရန်"}})
    prompt_id = await handle_bot_update_rich(settings, db, {"message": {"chat": chat, "text": "TAYLOR LEE"}})
    assert prompt_id and "TAYLOR LEE" in prompt_id.text
    saved = await handle_bot_update_rich(settings, db, {"message": {"chat": chat, "text": "✅ မထည့်ပါ (အမည်တစ်ခုတည်း)"}})
    assert saved and "TAYLOR LEE" in saved.text

    # Guided search flow in localized mode
    await handle_bot_update_rich(settings, db, {"message": {"chat": chat, "text": "🔍 အမည်ရှာရန်"}})
    found = await handle_bot_update_rich(settings, db, {"message": {"chat": chat, "text": "ALEX"}})
    assert found and "ALEX MORGAN" in found.text and "တွေ့ရှိသည့်" in found.text

    dm = format_match_dm(db.list_entries()[0], "Published Lists", app_name="Wait & Watch", locale="my")
    assert "Wait & Watch" in dm and "Telescope" not in dm


async def test_bot_my_locale_custom_id_label(tmp_path: Path) -> None:
    _, db = _setup(tmp_path)
    custom_label = "စာရင်းနံပါတ် အစ နဲ့ အဆုံး"
    settings = Settings(
        data_dir=str(tmp_path),
        app_name="Wait & Watch",
        app_locale="my",
        id_label_my=custom_label,
        source_label="Published Lists",
        bot_api_base_url="",
        bot_token=None,
    )
    chat = {"id": 6006}

    search_prompt = await handle_bot_update_rich(settings, db, {"message": {"chat": chat, "text": "🔍 အမည်ရှာရန်"}})
    assert search_prompt is not None
    assert custom_label in search_prompt.text
    assert "နံပါတ်အတို" not in search_prompt.text

    await handle_bot_update_rich(settings, db, {"message": {"chat": chat, "text": "🔔 စောင့်ကြည့်ရန်"}})
    watch_id_prompt = await handle_bot_update_rich(settings, db, {"message": {"chat": chat, "text": "TAYLOR LEE"}})
    assert watch_id_prompt is not None
    assert custom_label in watch_id_prompt.text
    assert "နံပါတ်အတို" not in watch_id_prompt.text


async def test_unlinked_bot_dm_match_not_consumed_before_link(tmp_path: Path) -> None:
    from app.pipeline import match_and_notify_for_entries

    settings, db = _setup(tmp_path)
    sub = db.create_subscription(
        name="ALEX MORGAN",
        normalized_name="ALEX MORGAN",
        masked_identifier=None,
        email="",
        notify_channel="bot_dm",
        bot_chat_id=None,
        notify_once=True,
    )

    # Unlinked web alert starts as pending_link so abandoned alerts are never scanned
    assert sub["status"] == "pending_link"
    assert sub["id"] not in [s["id"] for s in db.list_active_subscriptions()]

    # Background scan runs before user has linked their chat -> pending_link
    scan_matches = await match_and_notify_for_entries(settings, db, db.list_entries(), subscriptions=[sub])
    assert len(scan_matches) == 1
    assert scan_matches[0]["notification_status"] == "pending_link"

    # User taps Start with link token -> flips to active and immediately delivers the match
    reply = await handle_bot_update_rich(
        settings, db, {"message": {"chat": {"id": 7007}, "text": f"/start {sub['bot_link_token']}"}}
    )
    assert reply is not None
    assert "ALEX MORGAN" in reply.text
    assert "match" in reply.text.lower()
    assert sub["id"] not in [s["id"] for s in db.list_active_subscriptions()]


async def test_bot_duplicate_alert_and_per_chat_limit(tmp_path: Path) -> None:
    settings, db = _setup(tmp_path)
    chat = {"id": 9191}

    first = await handle_bot_update_rich(settings, db, {"message": {"chat": chat, "text": "/watch CHRIS PARK"}})
    assert first is not None and "alert active" in first.text.lower()

    dup = await handle_bot_update_rich(settings, db, {"message": {"chat": chat, "text": "/watch CHRIS PARK"}})
    assert dup is not None and "already watching" in dup.text.lower()
    assert len(db.list_subscriptions_by_chat_id("9191")) == 1

    # Add 9 more unique alerts to reach the cap of 10
    for i in range(2, 11):
        res = await handle_bot_update_rich(
            settings, db, {"message": {"chat": chat, "text": f"/watch PERSON {'ABCDEFGHIJ'[i - 1]}ONE"}}
        )
        assert res is not None and "alert active" in res.text.lower()
    assert len(db.list_subscriptions_by_chat_id("9191")) == 10

    over = await handle_bot_update_rich(settings, db, {"message": {"chat": chat, "text": "/watch EXTRA NAME"}})
    assert over is not None and "maximum of 10" in over.text.lower()
    assert len(db.list_subscriptions_by_chat_id("9191")) == 10


async def test_bot_id_command_makes_no_db_calls(tmp_path: Path) -> None:
    class _ForbiddenDB:
        def __getattr__(self, name: str):
            raise AssertionError(f"DB method {name} should not be called for /id")

    settings = Settings(data_dir=str(tmp_path), source_label="Sample Feed")
    res = await handle_bot_update_rich(settings, _ForbiddenDB(), {"message": {"chat": {"id": 424242}, "text": "/id"}})
    assert res is not None
    assert res.chat_id == "424242"
    assert "424242" in res.text


async def test_bot_media_ignored_for_non_admin(tmp_path: Path) -> None:
    settings, db = _setup(tmp_path)
    settings.admin_chat_id = "999999"
    res = await handle_bot_update_rich(
        settings,
        db,
        {
            "message": {
                "chat": {"id": 123456},
                "document": {
                    "file_id": "abc",
                    "file_name": "scan_01.jpg",
                    "mime_type": "image/jpeg",
                    "file_size": 1000,
                },
            }
        },
    )
    assert res is not None
    assert BTN_SEARCH in res.text
    assert "Processed" not in res.text


async def test_bot_admin_forwarded_file_ingests_and_notifies(tmp_path: Path, monkeypatch) -> None:
    from app import bot, notifier, ocr

    settings = Settings(
        data_dir=str(tmp_path),
        source_label="Sample Feed",
        bot_api_base_url="https://api.example.com",
        bot_token="tok",
        bot_deep_link_base="https://links.example.com",
        gemini_api_key="gem-key",
        admin_chat_id="999999",
    )
    db = Database(settings.db_path)
    db.create_subscription(
        name="ALEX MORGAN",
        normalized_name="ALEX MORGAN",
        masked_identifier="AB12**56",
        notify_channel="bot_dm",
        bot_chat_id="5555",
    )

    async def _fake_download(cfg, file_id, max_bytes=15_000_000):
        return b"fake-jpeg-bytes"

    async def _fake_gemini(image_bytes, api_key, model="gemini-3.1-flash-lite", mime_type="image/jpeg"):
        return ocr.OcrPageResult(
            doc_type="id_table",
            list_date="15-01-2027",
            ocr_engine=f"gemini:{model}",
            entries=[
                ocr.ExtractedEntry(
                    row_number=1,
                    raw_name="ALEX MORGAN",
                    normalized_name="ALEX MORGAN",
                    raw_identifier="AB12**56",
                    masked_identifier="AB12**56",
                    list_date="15-01-2027",
                    list_type="id_table",
                    confidence=0.99,
                )
            ],
        )

    sent_dms: list[tuple[str, str]] = []

    async def _fake_send_dm(cfg, chat_id, text, reply_markup=None):
        sent_dms.append((chat_id, text))
        return bot.BotSendResult(status="sent")

    monkeypatch.setattr(bot, "download_bot_file", _fake_download)
    monkeypatch.setattr(ocr, "extract_with_gemini", _fake_gemini)
    monkeypatch.setattr(bot, "send_bot_dm", _fake_send_dm)
    monkeypatch.setattr(notifier, "send_bot_dm", _fake_send_dm)

    res = await handle_bot_update_rich(
        settings,
        db,
        {
            "message": {
                "message_id": 77,
                "chat": {"id": 999999},
                "forward_origin": {
                    "type": "channel",
                    "chat": {"username": "samplefeed"},
                    "message_id": 345,
                    "date": 1795783648,
                },
                "document": {
                    "file_id": "doc-345",
                    "file_name": "20261127_0001.jpg",
                    "mime_type": "image/jpeg",
                    "file_size": 12345,
                },
            }
        },
    )
    assert res is not None
    assert "Processed 20261127_0001.jpg" in res.text
    assert "Post ID: 345" in res.text
    assert "Entries: 1" in res.text
    assert "Matches: 1" in res.text
    assert any("ALEX MORGAN" in e["raw_name"] for e in db.search_entries(query="ALEX"))
    assert len(sent_dms) == 1 and sent_dms[0][0] == "5555"


async def test_bot_search_min_length_and_action_rate_limits(tmp_path: Path) -> None:
    from app.security import SlidingWindowLimiter

    settings, db = _setup(tmp_path)
    limiter = SlidingWindowLimiter()
    chat = {"id": 7777}

    # Short name (<3 chars) without ID is rejected
    short = await handle_bot_update_rich(
        settings, db, {"message": {"chat": chat, "text": "/search AB"}}, limiter=limiter
    )
    assert short is not None and "at least 3 letters" in short.text.lower()

    # Bot search cap: 10/min allowed, 11th blocked
    for _ in range(9):
        ok = await handle_bot_update_rich(
            settings, db, {"message": {"chat": chat, "text": "/search ALEX"}}, limiter=limiter
        )
        assert ok is not None and "reached the limit" not in ok.text.lower()
    blocked_search = await handle_bot_update_rich(
        settings, db, {"message": {"chat": chat, "text": "/search ALEX"}}, limiter=limiter
    )
    assert blocked_search is not None and "reached the limit" in blocked_search.text.lower()

    # Bot /link cap: 5/min allowed, 6th blocked
    link_chat = {"id": 7778}
    for i in range(5):
        r = await handle_bot_update_rich(
            settings, db, {"message": {"chat": link_chat, "text": f"/link NOPE{i}A"}}, limiter=limiter
        )
        assert r is not None and "reached the limit" not in r.text.lower()
    blocked_link = await handle_bot_update_rich(
        settings, db, {"message": {"chat": link_chat, "text": "/link NOPE9Z"}}, limiter=limiter
    )
    assert blocked_link is not None and "reached the limit" in blocked_link.text.lower()

    # Bot /watch daily cap: 15/day allowed even when stopping between watches; 16th blocked
    watch_chat = {"id": 7779}
    for i in range(15):
        w = await handle_bot_update_rich(
            settings, db, {"message": {"chat": watch_chat, "text": f"/watch PERSON {i:02d}"}}, limiter=limiter
        )
        assert w is not None and "reached the limit" not in w.text.lower()
        # /stop hard-deletes active rows so the 10-active cap is never hit, only the 15/day cap
        await handle_bot_update_rich(settings, db, {"message": {"chat": watch_chat, "text": "/stop"}}, limiter=limiter)
        with db.connect() as conn:
            remaining = conn.execute(
                "SELECT COUNT(*) FROM subscriptions WHERE bot_chat_id = ?", ("7779",)
            ).fetchone()[0]
        assert remaining == 0

    blocked_watch = await handle_bot_update_rich(
        settings, db, {"message": {"chat": watch_chat, "text": "/watch EXTRA PERSON"}}, limiter=limiter
    )
    assert blocked_watch is not None and "reached the limit" in blocked_watch.text.lower()


async def test_match_dm_username_tag_and_emojis(tmp_path: Path) -> None:
    settings, db = _setup(tmp_path)
    entry = db.list_entries()[0]

    # English locale with and without username
    dm_en_tag = format_match_dm(entry, "Sample Feed", bot_username="alex_dev")
    first_en = dm_en_tag.splitlines()[0]
    assert "🎉🎉🎉" in first_en and "@alex_dev" in first_en
    assert "automatically completed" in dm_en_tag
    assert "Watch a Name" in dm_en_tag
    assert "Stop Alerts" not in dm_en_tag
    dm_en_repeat = format_match_dm(entry, "Sample Feed", bot_username="alex_dev", notify_once=False)
    assert "Stop Alerts" in dm_en_repeat
    assert "automatically completed" not in dm_en_repeat
    dm_en_plain = format_match_dm(entry, "Sample Feed", bot_username=None)
    assert "🎉🎉🎉" in dm_en_plain.splitlines()[0]
    assert "@" not in dm_en_plain.splitlines()[0]

    # Invalid username is safely ignored
    dm_invalid = format_match_dm(entry, "Sample Feed", bot_username="bad user!@#")
    assert "@" not in dm_invalid.splitlines()[0]

    # Localized (my) locale with username
    dm_my_tag = format_match_dm(entry, "Published Lists", app_name="Wait & Watch", locale="my", bot_username="@alex_dev")
    first_my = dm_my_tag.splitlines()[0]
    assert "🎉🎉🎉" in first_my and "@alex_dev" in first_my
    assert "🎊" in dm_my_tag and "🆔" in dm_my_tag and "📅" in dm_my_tag
    assert "🔔 စောင့်ကြည့်ရန်" in dm_my_tag
    assert "🛑 ရပ်တန့်ရန်" not in dm_my_tag
    dm_my_repeat = format_match_dm(
        entry, "Published Lists", app_name="Wait & Watch", locale="my", notify_once=False
    )
    assert "🛑 ရပ်တန့်ရန်" in dm_my_repeat

    # /watch captures message.from.username and tags immediate match DM
    res_watch = await handle_bot_update_rich(
        settings,
        db,
        {
            "message": {
                "chat": {"id": 8801},
                "from": {"id": 8801, "username": "watcher_one"},
                "text": "/watch ALEX MORGAN AB1256",
            }
        },
    )
    assert res_watch is not None
    assert "@watcher_one" in res_watch.text and "🎉🎉🎉" in res_watch.text
    with db.connect() as conn:
        saved_user = conn.execute(
            "SELECT bot_username FROM subscriptions WHERE bot_chat_id = ?", ("8801",)
        ).fetchone()[0]
    assert saved_user == "watcher_one"

    # /link captures message.from.username and tags immediate match DM
    sub = db.create_subscription(
        name="ALEX MORGAN",
        normalized_name="ALEX MORGAN",
        masked_identifier="AB12**56",
        notify_channel="bot_dm",
    )
    res_link = await handle_bot_update_rich(
        settings,
        db,
        {
            "message": {
                "chat": {"id": 8802},
                "from": {"id": 8802, "username": "linker_two"},
                "text": f"/link {sub['bot_link_token']}",
            }
        },
    )
    assert res_link is not None
    assert "@linker_two" in res_link.text and "🎉🎉🎉" in res_link.text
    with db.connect() as conn:
        linked_user = conn.execute(
            "SELECT bot_username FROM subscriptions WHERE bot_chat_id = ?", ("8802",)
        ).fetchone()[0]
    assert linked_user == "linker_two"


async def test_bot_status_command_en_my_empty_and_rate_limit(tmp_path: Path) -> None:
    from app.security import SlidingWindowLimiter
    from scripts.setup_bot_webhook import COMMANDS_BY_LOCALE

    assert any(c["command"] == "status" for c in COMMANDS_BY_LOCALE["en"])
    assert any(c["command"] == "status" for c in COMMANDS_BY_LOCALE["my"])

    settings, db = _setup(tmp_path)
    run_id = db.start_scan_run()
    db.finish_scan_run(run_id, "completed", posts_checked=1, images_processed=1, entries_extracted=1, matches_found=0)

    # English locale
    r_en = await handle_bot_update_rich(settings, db, {"message": {"chat": {"id": 9001}, "text": "/status"}})
    assert r_en is not None
    assert "Last checked:" in r_en.text
    assert "(UTC+8)" in r_en.text
    assert "05-01-2027" in r_en.text
    assert "2026-12-25 16:00 (UTC+8)" in r_en.text
    assert "https://example.com/posts/701" in r_en.text
    assert "failed" not in r_en.text.lower()

    # Localized (my) locale keeps English timestamp format and shows latest post link
    my_settings = Settings(
        data_dir=str(tmp_path),
        app_name="Wait & Watch",
        app_locale="my",
        source_label="Published Lists",
        bot_api_base_url="",
        bot_token=None,
    )
    r_my = await handle_bot_update_rich(my_settings, db, {"message": {"chat": {"id": 9002}, "text": "/status"}})
    assert r_my is not None
    assert "Wait & Watch" in r_my.text
    assert "နောက်ဆုံး စစ်ဆေးချိန်:" in r_my.text
    assert "(UTC+8)" in r_my.text
    assert "https://example.com/posts/701" in r_my.text

    # Failed last scan appends warning
    fail_id = db.start_scan_run()
    db.finish_scan_run(fail_id, "failed", posts_checked=0, images_processed=0, entries_extracted=0, matches_found=0, error_message="boom")
    r_fail = await handle_bot_update_rich(settings, db, {"message": {"chat": {"id": 9001}, "text": "/status"}})
    assert r_fail is not None and "last check failed" in r_fail.text.lower()

    # Empty DB falls back gracefully
    empty_db = Database(tmp_path / "empty.db")
    r_empty = await handle_bot_update_rich(settings, empty_db, {"message": {"chat": {"id": 9003}, "text": "/status"}})
    assert r_empty is not None and "Not checked yet" in r_empty.text
    r_empty_my = await handle_bot_update_rich(my_settings, empty_db, {"message": {"chat": {"id": 9003}, "text": "/status"}})
    assert r_empty_my is not None and "မစစ်ဆေးရသေးပါ" in r_empty_my.text

    # Rate limit: 10/min allowed, 11th blocked
    limiter = SlidingWindowLimiter(max_keys=100)
    for _ in range(10):
        ok_r = await handle_bot_update_rich(
            settings, db, {"message": {"chat": {"id": 9004}, "text": "/status"}}, limiter=limiter
        )
        assert ok_r is not None and "Last checked:" in ok_r.text
    blocked = await handle_bot_update_rich(
        settings, db, {"message": {"chat": {"id": 9004}, "text": "/status"}}, limiter=limiter
    )
    assert blocked is not None and "reached the limit" in blocked.text.lower()

    # Button taps work in both locales and appear on row 3 of the menu keyboard
    assert r_en.reply_markup and r_en.reply_markup["keyboard"][2][0]["text"] == BTN_STATUS
    r_btn_en = await handle_bot_update_rich(settings, db, {"message": {"chat": {"id": 9006}, "text": BTN_STATUS}})
    assert r_btn_en is not None and "Last checked:" in r_btn_en.text and "https://example.com/posts/701" in r_btn_en.text

    assert r_my.reply_markup and r_my.reply_markup["keyboard"][2][0]["text"] == "📊 နောက်ဆုံး ရရှိ ပို့စ်"
    r_btn_my = await handle_bot_update_rich(
        my_settings, db, {"message": {"chat": {"id": 9007}, "text": "📊 နောက်ဆုံး ရရှိ ပို့စ်"}}
    )
    assert r_btn_my is not None and "နောက်ဆုံး စစ်ဆေးချိန်:" in r_btn_my.text

    # /help lists the status button label
    r_help = await handle_bot_update_rich(settings, db, {"message": {"chat": {"id": 9005}, "text": "/help"}})
    assert r_help is not None and BTN_STATUS in r_help.text

