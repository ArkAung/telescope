"""FastAPI application for Telescope (document image OCR & name-alert watcher)."""

from __future__ import annotations

import html
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from app.config import Settings, get_settings
from app.db import Database
from app.matcher import normalize_identifier, normalize_name
from app.pipeline import match_and_notify_for_entries, run_scan
from app.scheduler import ScanScheduler

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"


class SubscriptionRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    identifier: str | None = Field(default=None, max_length=30)
    email: str = Field(..., min_length=5, max_length=160)
    notify_once: bool = True

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        cleaned = v.strip().lower()
        if "@" not in cleaned or "." not in cleaned.split("@")[-1]:
            raise ValueError("Please enter a valid email address.")
        return cleaned

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        norm = normalize_name(v)
        if len(norm) < 2:
            raise ValueError("Please enter a full name using English letters.")
        return v.strip()


class ScanRequest(BaseModel):
    max_pages: int | None = Field(default=None, ge=1, le=10)
    force_reprocess: bool = False


def create_app(settings: Settings | None = None, db: Database | None = None) -> FastAPI:
    cfg = settings or get_settings()
    database = db or Database(cfg.db_path)
    scheduler = ScanScheduler(cfg, database)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        scheduler.start()
        try:
            yield
        finally:
            await scheduler.stop()

    app = FastAPI(
        title="Telescope — Document Image List Alerts",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.db = database
    app.state.scheduler = scheduler

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    def get_db() -> Database:
        return app.state.db

    def get_cfg() -> Settings:
        return app.state.settings

    @app.get("/", include_in_schema=False)
    async def index():
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/api/health")
    async def health(
        db_: Database = Depends(get_db),
        cfg_: Settings = Depends(get_cfg),
    ) -> dict[str, Any]:
        stats = db_.get_stats()
        return {
            "status": "ok",
            "source_label": cfg_.source_label,
            "source_configured": bool(cfg_.source_feed_url.strip()),
            "scan_interval_hours": cfg_.scan_interval_hours,
            "ocr_provider": cfg_.effective_ocr_provider,
            "email_provider": cfg_.email_provider,
            "requires_admin_key": bool(cfg_.admin_api_key),
            "next_scan_at": app.state.scheduler.next_run_at,
            **stats,
        }

    @app.post("/api/subscriptions", status_code=201)
    async def create_subscription(
        payload: SubscriptionRequest,
        db_: Database = Depends(get_db),
        cfg_: Settings = Depends(get_cfg),
    ) -> dict[str, Any]:
        norm_name = normalize_name(payload.name)
        masked_id = None
        if payload.identifier and payload.identifier.strip():
            masked_id = normalize_identifier(payload.identifier)
            if not masked_id:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        "Invalid identifier format. Leave blank for name-only alerts, or enter the "
                        "first 2 letters + 2 digits and last 2 digits (e.g. AB12**56 or AB1256)."
                    ),
                )

        sub = db_.create_subscription(
            name=payload.name.upper().strip(),
            normalized_name=norm_name,
            masked_identifier=masked_id,
            email=payload.email,
            notify_once=payload.notify_once,
        )

        # Immediately check existing indexed entries so users learn right away if already listed
        recent_entries = db_.list_entries(limit=5000)
        immediate_matches = await match_and_notify_for_entries(
            cfg_, db_, recent_entries, subscriptions=[sub]
        )

        return {
            "id": sub["id"],
            "name": sub["name"],
            "masked_identifier": sub["masked_identifier"],
            "email": sub["email"],
            "notify_once": bool(sub["notify_once"]),
            "status": "matched" if (immediate_matches and sub["notify_once"]) else "active",
            "immediate_matches": immediate_matches,
            "unsubscribe_url": f"/unsubscribe?token={sub['unsubscribe_token']}",
        }

    @app.get("/api/unsubscribe")
    async def api_unsubscribe(
        token: str = Query(..., min_length=8),
        db_: Database = Depends(get_db),
    ) -> dict[str, Any]:
        updated = db_.unsubscribe_by_token(token)
        if not updated:
            raise HTTPException(status_code=404, detail="Subscription token not found.")
        return {
            "status": "unsubscribed",
            "name": updated["name"],
            "masked_identifier": updated["masked_identifier"],
        }

    @app.get("/unsubscribe", response_class=HTMLResponse, include_in_schema=False)
    async def unsubscribe_page(
        token: str = Query(..., min_length=8),
        db_: Database = Depends(get_db),
    ) -> HTMLResponse:
        updated = db_.unsubscribe_by_token(token)
        if not updated:
            body = (
                "<h1>Link not found</h1>"
                "<p>This unsubscribe link is invalid or has already been removed.</p>"
            )
            return HTMLResponse(
                content=_simple_page("Unsubscribe — Telescope", body),
                status_code=404,
            )
        safe_name = html.escape(updated["name"])
        body = (
            "<h1>You are unsubscribed</h1>"
            f"<p>Email alerts for <strong>{safe_name}</strong> have been stopped.</p>"
            '<p><a href="/">Back to Telescope</a></p>'
        )
        return HTMLResponse(content=_simple_page("Unsubscribed — Telescope", body))

    @app.get("/api/search")
    async def search(
        q: str = Query(default="", max_length=100),
        identifier: str = Query(default="", max_length=30),
        limit: int = Query(default=50, ge=1, le=200),
        db_: Database = Depends(get_db),
    ) -> dict[str, Any]:
        masked = None
        if identifier.strip():
            masked = normalize_identifier(identifier)
            if not masked:
                return {"results": [], "masked_identifier_query": None, "count": 0}
        results = db_.search_entries(query=q.strip(), masked_identifier=masked, limit=limit)
        return {
            "results": results,
            "masked_identifier_query": masked,
            "count": len(results),
        }

    @app.get("/api/posts")
    async def posts(
        limit: int = Query(default=20, ge=1, le=100),
        db_: Database = Depends(get_db),
    ) -> dict[str, Any]:
        return {"posts": db_.list_recent_posts(limit=limit)}

    @app.post("/api/scan")
    async def trigger_scan(
        payload: ScanRequest | None = None,
        x_admin_key: str | None = Header(default=None, alias="X-Admin-Key"),
        db_: Database = Depends(get_db),
        cfg_: Settings = Depends(get_cfg),
    ) -> dict[str, Any]:
        if cfg_.admin_api_key and x_admin_key != cfg_.admin_api_key:
            raise HTTPException(status_code=401, detail="Invalid or missing X-Admin-Key header.")
        if not cfg_.source_feed_url.strip():
            raise HTTPException(status_code=400, detail="SOURCE_FEED_URL is not configured.")
        req = payload or ScanRequest()
        summary = await run_scan(
            cfg_,
            db_,
            max_pages=req.max_pages,
            force_reprocess=req.force_reprocess,
        )
        return {
            "run_id": summary.run_id,
            "status": summary.status,
            "posts_checked": summary.posts_checked,
            "images_processed": summary.images_processed,
            "entries_extracted": summary.entries_extracted,
            "matches_found": summary.matches_found,
            "errors": summary.errors,
        }

    return app


def _simple_page(title: str, body_html: str) -> str:
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html.escape(title)}</title>
  <link rel="stylesheet" href="/static/styles.css" />
</head>
<body>
  <main class="container" style="max-width:520px;margin:80px auto;">
    <section class="card">{body_html}</section>
  </main>
</body>
</html>"""


app = create_app()
