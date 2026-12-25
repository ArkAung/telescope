"""CLI helper to run a single Telescope scan cycle locally or push results to /api/ingest."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.bot import send_bot_dm
from app.config import get_settings
from app.db import Database
from app.ocr import extract_entries_from_image
from app.pipeline import run_scan
from app.scraper import download_image, fetch_recent_posts


async def _scan_and_ingest(
    feed_url: str,
    ingest_url: str,
    admin_key: str | None,
    pages: int,
) -> dict[str, Any]:
    settings = get_settings()
    posts = await fetch_recent_posts(feed_url=feed_url, max_pages=pages)
    payload_posts: list[dict[str, Any]] = []

    for post in posts:
        if not post.photo_urls:
            payload_posts.append({
                "post_id": post.post_id,
                "source_name": post.source_name,
                "source_url": post.source_url,
                "posted_at": post.posted_at,
                "caption": post.caption,
                "context_caption": post.context_caption,
                "photo_count": 0,
                "doc_count": len(post.document_titles),
                "status": "skipped_docs_only" if post.document_titles else "no_media",
                "images": [],
            })
            continue

        images_out: list[dict[str, Any]] = []
        for idx, img_url in enumerate(post.photo_urls):
            img_bytes = await download_image(img_url)
            ocr_res = await extract_entries_from_image(
                img_bytes,
                provider=settings.effective_ocr_provider,
                gemini_api_key=settings.gemini_api_key,
                gemini_model=settings.gemini_model,
            )
            images_out.append({
                "image_index": idx,
                "image_url": img_url,
                "doc_type": ocr_res.doc_type,
                "list_date": ocr_res.list_date,
                "ocr_engine": ocr_res.ocr_engine,
                "entries": [e.to_dict() for e in ocr_res.entries],
            })

        payload_posts.append({
            "post_id": post.post_id,
            "source_name": post.source_name,
            "source_url": post.source_url,
            "posted_at": post.posted_at,
            "caption": post.caption,
            "context_caption": post.context_caption,
            "photo_count": len(post.photo_urls),
            "doc_count": len(post.document_titles),
            "status": "processed",
            "images": images_out,
        })

    headers = {"Content-Type": "application/json"}
    if admin_key:
        headers["X-Admin-Key"] = admin_key

    async with httpx.AsyncClient(timeout=180.0) as client:
        resp = await client.post(
            f"{ingest_url.rstrip('/')}/api/ingest",
            headers=headers,
            json={"posts": payload_posts},
        )
        resp.raise_for_status()
        result = resp.json()

    # Deliver Bot DM matches directly from this worker when server has no bot token mounted
    for m in result.get("matches") or []:
        if (
            m.get("notify_channel") == "bot_dm"
            and m.get("notification_status") == "logged_only"
            and m.get("bot_chat_id")
            and m.get("dm_text")
        ):
            await send_bot_dm(settings, str(m["bot_chat_id"]), str(m["dm_text"]))

    return result


async def _main() -> None:
    parser = argparse.ArgumentParser(description="Run a single web-feed scan cycle")
    parser.add_argument("--feed-url", default=None, help="Override SOURCE_FEED_URL for this run")
    parser.add_argument("--pages", type=int, default=1, help="Number of feed preview pages to fetch")
    parser.add_argument("--force", action="store_true", help="Re-OCR posts even if already processed")
    parser.add_argument("--ingest-url", default=None, help="Optional remote Telescope base URL to push OCR results to")
    parser.add_argument("--admin-key", default=None, help="Optional X-Admin-Key for /api/ingest")
    args = parser.parse_args()

    settings = get_settings()
    if args.ingest_url:
        feed_url = (args.feed_url or settings.source_feed_url).strip()
        if not feed_url:
            raise SystemExit("SOURCE_FEED_URL (or --feed-url) is required when using --ingest-url.")
        res = await _scan_and_ingest(
            feed_url=feed_url,
            ingest_url=args.ingest_url,
            admin_key=args.admin_key or settings.admin_api_key,
            pages=args.pages,
        )
        print(json.dumps(res, indent=2))
        return

    db = Database(settings.db_path)
    summary = await run_scan(
        settings,
        db,
        max_pages=args.pages,
        force_reprocess=args.force,
        feed_url_override=args.feed_url,
    )
    print(json.dumps(summary.__dict__, indent=2))
    print("\nDB Stats:", json.dumps(db.get_stats(), indent=2))


if __name__ == "__main__":
    asyncio.run(_main())
