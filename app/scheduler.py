"""Lightweight background asyncio scheduler for periodic feed scans."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta

from app.config import Settings
from app.db import Database
from app.pipeline import run_scan

logger = logging.getLogger(__name__)


class ScanScheduler:
    def __init__(self, settings: Settings, db: Database) -> None:
        self.settings = settings
        self.db = db
        self.next_run_at: str | None = None
        self._task: asyncio.Task | None = None
        self._stop_event = asyncio.Event()

    def start(self) -> None:
        if not self.settings.enable_scheduler or self._task is not None:
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._loop(), name="telescope-scheduler")
        logger.info("Background scheduler started (every %d hours).", self.settings.scan_interval_hours)

    async def stop(self) -> None:
        if self._task is None:
            return
        self._stop_event.set()
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass
        self._task = None
        self.next_run_at = None

    async def _loop(self) -> None:
        interval_sec = max(300, int(self.settings.scan_interval_hours) * 3600)
        while not self._stop_event.is_set():
            next_dt = datetime.now(UTC) + timedelta(seconds=interval_sec)
            self.next_run_at = next_dt.isoformat(timespec="seconds")
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=interval_sec)
                break
            except TimeoutError:
                logger.info("Scheduled scan triggered for %s", self.settings.source_label)
                try:
                    summary = await run_scan(self.settings, self.db)
                    logger.info(
                        "Scheduled scan finished: status=%s posts=%d images=%d entries=%d matches=%d",
                        summary.status,
                        summary.posts_checked,
                        summary.images_processed,
                        summary.entries_extracted,
                        summary.matches_found,
                    )
                except Exception:
                    logger.exception("Scheduled scan failed unexpectedly")
