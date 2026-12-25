"""CLI helper to run a single Telescope scan cycle for development & testing."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_settings
from app.db import Database
from app.pipeline import run_scan


async def _main() -> None:
    parser = argparse.ArgumentParser(description="Run a single web-feed scan cycle")
    parser.add_argument("--feed-url", default=None, help="Override SOURCE_FEED_URL for this run")
    parser.add_argument("--pages", type=int, default=1, help="Number of feed preview pages to fetch")
    parser.add_argument("--force", action="store_true", help="Re-OCR posts even if already processed")
    args = parser.parse_args()

    settings = get_settings()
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
