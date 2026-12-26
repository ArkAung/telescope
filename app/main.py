"""FastAPI application for Telescope (document image OCR & alert watcher)."""

from __future__ import annotations

import asyncio
import html
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal
from urllib.parse import parse_qs

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
from starlette.middleware.gzip import GZipMiddleware

from app.bot import handle_bot_update_rich, is_admin_chat, main_menu_markup, send_bot_dm
from app.config import Settings, get_settings
from app.matcher import normalize_identifier, normalize_name
from app.pipeline import ingest_posts, match_and_notify_for_entries, run_scan
from app.scheduler import ScanScheduler
from app.security import SlidingWindowLimiter, get_client_ip, verify_secret
from app.storage import create_database

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"

_CSP_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)

_PUBLIC_ENTRY_FIELDS = (
    "id",
    "post_id",
    "image_index",
    "row_number",
    "raw_name",
    "masked_identifier",
    "from_category",
    "to_category",
    "list_date",
    "list_type",
    "source_url",
    "posted_at",
)


class SubscriptionRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    identifier: str | None = Field(default=None, max_length=30)
    notify_channel: Literal["bot_dm", "email"] = "bot_dm"
    email: str | None = Field(default=None, max_length=160)
    notify_once: bool = True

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


class IngestImagePayload(BaseModel):
    image_index: int = Field(default=0, ge=0)
    image_url: str = ""
    image_sha256: str | None = None
    message_url: str | None = None
    doc_type: str = "non_list"
    list_date: str | None = None
    ocr_engine: str = "external"
    entries: list[dict[str, Any]] = Field(default_factory=list)


class IngestPostPayload(BaseModel):
    post_id: int
    source_name: str = "feed"
    source_url: str = ""
    posted_at: str | None = None
    caption: str = ""
    context_caption: str = ""
    photo_count: int = 0
    doc_count: int = 0
    status: str | None = None
    images: list[IngestImagePayload] = Field(default_factory=list)


class IngestRequest(BaseModel):
    posts: list[IngestPostPayload] = Field(default_factory=list, max_length=50)
    notify: bool = True


def _build_bot_deep_link(cfg: Settings, link_token: str | None) -> str | None:
    if not link_token:
        return None
    base = cfg.bot_deep_link_base.strip().rstrip("/")
    handle = cfg.bot_handle.strip().lstrip("@")
    if base and handle:
        return f"{base}/{handle}?start={link_token}"
    return None


def _sanitize_public_entry(entry: dict[str, Any]) -> dict[str, Any]:
    return {k: entry.get(k) for k in _PUBLIC_ENTRY_FIELDS}


def _require_admin(cfg: Settings, provided: str | None) -> None:
    if cfg.has_admin_auth:
        if not verify_secret(provided, cfg.admin_api_key, cfg.admin_api_key_sha256):
            raise HTTPException(status_code=401, detail="Invalid or missing X-Admin-Key header.")
        return
    if os.environ.get("K_SERVICE"):
        raise HTTPException(status_code=503, detail="Admin authentication is not configured.")


def _require_webhook_auth(cfg: Settings, request: Request) -> None:
    if cfg.has_webhook_auth:
        provided = request.headers.get(cfg.bot_webhook_header)
        if not verify_secret(provided, cfg.bot_webhook_secret, cfg.bot_webhook_secret_sha256):
            raise HTTPException(status_code=401, detail="Invalid webhook secret.")
        return
    if os.environ.get("K_SERVICE"):
        raise HTTPException(status_code=503, detail="Webhook authentication is not configured.")


def _enforce_rate_limit(
    limiter: SlidingWindowLimiter,
    cfg: Settings,
    request: Request,
    bucket: str,
    limit: int,
    window_seconds: int = 60,
) -> None:
    if not cfg.rate_limit_enabled:
        return
    client_host = request.client.host if request.client else None
    client_ip = get_client_ip(request.headers, client_host)
    allowed, retry_after = limiter.check(bucket, client_ip, limit=limit, window_seconds=window_seconds)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Too many requests. Please slow down and try again shortly.",
            headers={"Retry-After": str(retry_after)},
        )


def _is_quota_error(exc: BaseException) -> bool:
    name = type(exc).__name__
    if name == "ResourceExhausted":
        return True
    if name == "RetryError":
        msg = str(exc)
        low = msg.lower()
        return "quota" in low or "429" in msg or "ResourceExhausted" in msg
    return False


async def _enforce_max_body(request: Request, max_bytes: int) -> None:
    raw_len = request.headers.get("content-length")
    if raw_len:
        try:
            content_len = int(raw_len)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid Content-Length header.") from None
        if content_len < 0:
            raise HTTPException(status_code=400, detail="Invalid Content-Length header.")
        if content_len > max_bytes:
            raise HTTPException(status_code=413, detail="Request payload too large.")
    body = await request.body()
    if len(body) > max_bytes:
        raise HTTPException(status_code=413, detail="Request payload too large.")


_MAX_BODY_BY_PATH = {
    "/api/search": 2_048,
    "/api/subscriptions": 16_384,
    "/api/bot/webhook": 65_536,
    "/api/ingest": 10_485_760,
    "/unsubscribe": 4_096,
}


class SearchRequest(BaseModel):
    q: str = Field(default="", max_length=100)
    identifier: str = Field(default="", max_length=30)
    limit: int = Field(default=10, ge=1, le=10)


def create_app(settings: Settings | None = None, db: Any | None = None) -> FastAPI:
    cfg = settings or get_settings()
    database = db or create_database(cfg)
    scheduler = ScanScheduler(cfg, database)
    limiter = SlidingWindowLimiter()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        scheduler.start()
        try:
            yield
        finally:
            await scheduler.stop()

    app = FastAPI(
        title="Telescope — Document Image List Alerts",
        version="0.2.0",
        docs_url="/docs" if cfg.enable_api_docs else None,
        redoc_url=None,
        openapi_url="/openapi.json" if cfg.enable_api_docs else None,
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.db = database
    app.state.scheduler = scheduler
    app.state.limiter = limiter

    app.add_middleware(GZipMiddleware, minimum_size=500)

    @app.middleware("http")
    async def add_security_headers(request: Request, call_next):
        try:
            if request.method in ("POST", "PUT", "PATCH"):
                max_bytes = _MAX_BODY_BY_PATH.get(request.url.path, 1_048_576)
                await _enforce_max_body(request, max_bytes)
            response = await call_next(request)
        except HTTPException as exc:
            response = JSONResponse(
                status_code=exc.status_code,
                content={"detail": exc.detail},
                headers=exc.headers,
            )
        except Exception as exc:
            if _is_quota_error(exc):
                response = JSONResponse(
                    status_code=503,
                    content={
                        "detail": "Service temporarily busy (database daily quota reached). Please try again later."
                    },
                    headers={"Retry-After": "300"},
                )
            else:
                raise
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=()"
        response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = _CSP_POLICY
        proto = request.headers.get("x-forwarded-proto", "").lower()
        if request.url.scheme == "https" or proto == "https":
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        if "cache-control" not in response.headers and response.status_code == 200:
            path = request.url.path
            if path.startswith("/static/img/"):
                response.headers["Cache-Control"] = "public, max-age=86400"
            elif path.startswith("/static/") or path == "/":
                response.headers["Cache-Control"] = "public, max-age=300, stale-while-revalidate=3600"
        return response

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    def get_db() -> Any:
        return app.state.db

    def get_cfg() -> Settings:
        return app.state.settings

    @app.get("/", include_in_schema=False)
    async def index():
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/api/health")
    async def health(
        request: Request,
        response: Response,
        db_: Any = Depends(get_db),
        cfg_: Settings = Depends(get_cfg),
    ) -> dict[str, Any]:
        _enforce_rate_limit(app.state.limiter, cfg_, request, "health", limit=120, window_seconds=60)
        stats = await asyncio.to_thread(db_.get_stats)
        response.headers["Cache-Control"] = "public, max-age=60"
        return {
            "status": "ok",
            "app_name": cfg_.app_name,
            "app_locale": cfg_.app_locale,
            "hero_subtitle_en": cfg_.hero_subtitle_en,
            "hero_subtitle_my": cfg_.hero_subtitle_my,
            "id_label_en": cfg_.id_label_en,
            "id_label_my": cfg_.id_label_my,
            "source_label": cfg_.source_label,
            "source_configured": bool(cfg_.source_feed_url.strip()),
            "storage_backend": cfg_.effective_storage_backend,
            "bot_handle": cfg_.bot_handle.lstrip("@") if cfg_.bot_handle else "",
            "bot_deep_link_base": cfg_.bot_deep_link_base.rstrip("/") if cfg_.bot_deep_link_base else "",
            "scan_interval_hours": cfg_.scan_interval_hours,
            "ocr_provider": cfg_.effective_ocr_provider,
            "email_provider": cfg_.email_provider,
            "requires_admin_key": cfg_.has_admin_auth,
            "next_scan_at": app.state.scheduler.next_run_at,
            **stats,
        }

    @app.post("/api/subscriptions", status_code=201)
    async def create_subscription(
        request: Request,
        response: Response,
        payload: SubscriptionRequest,
        db_: Any = Depends(get_db),
        cfg_: Settings = Depends(get_cfg),
    ) -> dict[str, Any]:
        await _enforce_max_body(request, 16_384)
        _enforce_rate_limit(app.state.limiter, cfg_, request, "subscribe", limit=10, window_seconds=60)
        _enforce_rate_limit(app.state.limiter, cfg_, request, "subscribe_daily", limit=25, window_seconds=86400)

        if payload.notify_channel == "email" and os.environ.get("K_SERVICE") and cfg_.email_provider == "console":
            raise HTTPException(
                status_code=400,
                detail="Email alerts are disabled on this deployment; use Bot DM alerts.",
            )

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

        cleaned_email = ""
        if payload.notify_channel == "email":
            cleaned_email = (payload.email or "").strip().lower()
            if "@" not in cleaned_email or "." not in cleaned_email.split("@")[-1]:
                raise HTTPException(status_code=422, detail="Please enter a valid email address.")

        sub = await asyncio.to_thread(
            db_.create_subscription,
            name=payload.name.upper().strip(),
            normalized_name=norm_name,
            masked_identifier=masked_id,
            email=cleaned_email,
            notify_channel=payload.notify_channel,
            notify_once=payload.notify_once,
        )

        # Immediately check existing indexed entries so users learn right away if already listed
        recent_entries = await asyncio.to_thread(db_.list_entries, 50000)
        immediate_matches = await match_and_notify_for_entries(
            cfg_, db_, recent_entries, subscriptions=[sub]
        )

        link_token = sub.get("bot_link_token") if payload.notify_channel == "bot_dm" else None
        response.headers["Cache-Control"] = "no-store"
        return {
            "id": sub["id"],
            "name": sub["name"],
            "masked_identifier": sub["masked_identifier"],
            "notify_channel": sub.get("notify_channel", payload.notify_channel),
            "email": sub.get("email") or None,
            "bot_link_token": link_token,
            "bot_deep_link": _build_bot_deep_link(cfg_, link_token),
            "notify_once": bool(sub["notify_once"]),
            "status": "matched" if (immediate_matches and sub["notify_once"]) else sub["status"],
            "immediate_matches": immediate_matches,
            "unsubscribe_url": f"/unsubscribe?token={sub['unsubscribe_token']}",
        }

    @app.get("/api/unsubscribe")
    @app.post("/api/unsubscribe")
    async def api_unsubscribe(
        request: Request,
        response: Response,
        token: str = Query(..., min_length=8),
        db_: Any = Depends(get_db),
        cfg_: Settings = Depends(get_cfg),
    ) -> dict[str, Any]:
        _enforce_rate_limit(app.state.limiter, cfg_, request, "unsubscribe", limit=20, window_seconds=60)
        response.headers["Cache-Control"] = "no-store"
        updated = await asyncio.to_thread(db_.unsubscribe_by_token, token)
        if not updated:
            raise HTTPException(status_code=404, detail="Subscription token not found.")
        return {
            "status": "unsubscribed",
            "name": updated["name"],
            "masked_identifier": updated["masked_identifier"],
        }

    @app.get("/unsubscribe", response_class=HTMLResponse, include_in_schema=False)
    async def unsubscribe_page(
        request: Request,
        token: str = Query(..., min_length=8),
        db_: Any = Depends(get_db),
        cfg_: Settings = Depends(get_cfg),
    ) -> HTMLResponse:
        _enforce_rate_limit(app.state.limiter, cfg_, request, "unsubscribe", limit=20, window_seconds=60)
        safe_app_name = html.escape(cfg_.app_name)
        sub = await asyncio.to_thread(db_.get_subscription_by_unsubscribe_token, token)
        if not sub:
            body = (
                "<h1>Link not found</h1>"
                "<p>This unsubscribe link is invalid or has already been removed.</p>"
            )
            return HTMLResponse(
                content=_simple_page(f"Unsubscribe — {cfg_.app_name}", body),
                status_code=404,
                headers={"Cache-Control": "no-store"},
            )
        safe_name = html.escape(sub["name"])
        if sub.get("status") == "unsubscribed":
            body = (
                "<h1>Already unsubscribed</h1>"
                f"<p>Alerts for <strong>{safe_name}</strong> are already stopped.</p>"
                f'<p><a href="/">Back to {safe_app_name}</a></p>'
            )
            return HTMLResponse(
                content=_simple_page(f"Unsubscribed — {cfg_.app_name}", body),
                headers={"Cache-Control": "no-store"},
            )
        # Require explicit POST confirmation so link-preview bots never cancel alerts on GET.
        body = (
            "<h1>Stop this alert?</h1>"
            f"<p>Confirm to stop alerts for <strong>{safe_name}</strong>.</p>"
            '<form method="post" action="/unsubscribe">'
            f'<input type="hidden" name="token" value="{html.escape(token)}" />'
            '<button type="submit" class="btn btn-amber">Confirm Stop Alert</button>'
            "</form>"
            f'<p><a href="/">Cancel and go back to {safe_app_name}</a></p>'
        )
        return HTMLResponse(
            content=_simple_page(f"Confirm Unsubscribe — {cfg_.app_name}", body),
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/unsubscribe", response_class=HTMLResponse, include_in_schema=False)
    async def unsubscribe_confirm(
        request: Request,
        db_: Any = Depends(get_db),
        cfg_: Settings = Depends(get_cfg),
    ) -> HTMLResponse:
        _enforce_rate_limit(app.state.limiter, cfg_, request, "unsubscribe", limit=20, window_seconds=60)
        raw_body = (await request.body()).decode("utf-8", errors="ignore")
        parsed = parse_qs(raw_body, keep_blank_values=False)
        token = (parsed.get("token") or [""])[0].strip()
        if len(token) < 8:
            raise HTTPException(status_code=400, detail="Invalid unsubscribe token.")
        safe_app_name = html.escape(cfg_.app_name)
        updated = await asyncio.to_thread(db_.unsubscribe_by_token, token)
        if not updated:
            body = (
                "<h1>Link not found</h1>"
                "<p>This unsubscribe link is invalid or has already been removed.</p>"
            )
            return HTMLResponse(
                content=_simple_page(f"Unsubscribe — {cfg_.app_name}", body),
                status_code=404,
                headers={"Cache-Control": "no-store"},
            )
        safe_name = html.escape(updated["name"])
        body = (
            "<h1>You are unsubscribed</h1>"
            f"<p>Alerts for <strong>{safe_name}</strong> have been stopped.</p>"
            f'<p><a href="/">Back to {safe_app_name}</a></p>'
        )
        return HTMLResponse(
            content=_simple_page(f"Unsubscribed — {cfg_.app_name}", body),
            headers={"Cache-Control": "no-store"},
        )

    async def _execute_search(
        request: Request,
        response: Response,
        q: str,
        identifier: str,
        limit: int,
        db_: Any,
        cfg_: Settings,
    ) -> dict[str, Any]:
        _enforce_rate_limit(app.state.limiter, cfg_, request, "search", limit=20, window_seconds=60)
        _enforce_rate_limit(app.state.limiter, cfg_, request, "search_daily", limit=100, window_seconds=86_400)
        response.headers["Cache-Control"] = "no-store"

        capped_limit = min(max(1, limit), 10)
        masked = None
        if identifier.strip():
            masked = normalize_identifier(identifier)
            if not masked:
                return {"results": [], "masked_identifier_query": None, "count": 0}

        cleaned_q = q.strip()
        if len(cleaned_q) < 3 and not masked:
            return {"results": [], "masked_identifier_query": None, "count": 0}

        raw_results = await asyncio.to_thread(
            db_.search_entries,
            query=cleaned_q,
            masked_identifier=masked,
            limit=capped_limit,
        )
        results = [_sanitize_public_entry(r) for r in raw_results]
        return {
            "results": results,
            "masked_identifier_query": masked,
            "count": len(results),
        }

    @app.post("/api/search")
    async def search_post(
        request: Request,
        response: Response,
        payload: SearchRequest,
        db_: Any = Depends(get_db),
        cfg_: Settings = Depends(get_cfg),
    ) -> dict[str, Any]:
        return await _execute_search(request, response, payload.q, payload.identifier, payload.limit, db_, cfg_)

    @app.get("/api/search")
    async def search(
        request: Request,
        response: Response,
        q: str = Query(default="", max_length=100),
        identifier: str = Query(default="", max_length=30),
        limit: int = Query(default=10, ge=1, le=10),
        db_: Any = Depends(get_db),
        cfg_: Settings = Depends(get_cfg),
    ) -> dict[str, Any]:
        return await _execute_search(request, response, q, identifier, limit, db_, cfg_)

    @app.get("/api/posts")
    async def posts(
        request: Request,
        response: Response,
        limit: int = Query(default=20, ge=1, le=100),
        x_admin_key: str | None = Header(default=None, alias="X-Admin-Key"),
        db_: Any = Depends(get_db),
        cfg_: Settings = Depends(get_cfg),
    ) -> dict[str, Any]:
        _enforce_rate_limit(app.state.limiter, cfg_, request, "posts", limit=30, window_seconds=60)
        _require_admin(cfg_, x_admin_key)
        response.headers["Cache-Control"] = "no-store"
        recent = await asyncio.to_thread(db_.list_recent_posts, limit=limit)
        return {"posts": recent}

    @app.post("/api/bot/webhook")
    async def bot_webhook(
        request: Request,
        response: Response,
        db_: Any = Depends(get_db),
        cfg_: Settings = Depends(get_cfg),
    ) -> dict[str, Any]:
        await _enforce_max_body(request, 65_536)
        _enforce_rate_limit(app.state.limiter, cfg_, request, "webhook", limit=120, window_seconds=60)
        _require_webhook_auth(cfg_, request)
        response.headers["Cache-Control"] = "no-store"

        payload = await request.json()
        message = payload.get("message") or payload.get("edited_message") or {}
        chat_id_raw = (message.get("chat") or {}).get("id")
        if chat_id_raw is not None and cfg_.rate_limit_enabled:
            chat_limit = 40 if is_admin_chat(cfg_, str(chat_id_raw)) else 25
            allowed_chat, _ = app.state.limiter.check(
                "webhook_chat", str(chat_id_raw), limit=chat_limit, window_seconds=60
            )
            if not allowed_chat:
                slow_text = (
                    "ခေတ္တ စောင့်ဆိုင်းပေးပါ။ စာတိုများ ဆက်တိုက် ပို့ဆောင်မှု များနေပါသည်။ 🙏"
                    if cfg_.app_locale == "my"
                    else "Please slow down a little and try again in a moment."
                )
                chat_target: int | str = (
                    int(chat_id_raw) if str(chat_id_raw).lstrip("-").isdigit() else str(chat_id_raw)
                )
                return {
                    "ok": True,
                    "reply": slow_text,
                    "method": "sendMessage",
                    "chat_id": chat_target,
                    "text": slow_text,
                    "disable_web_page_preview": True,
                    "reply_markup": main_menu_markup(cfg_.app_locale),
                }

        try:
            res = await handle_bot_update_rich(
                cfg_,
                db_,
                payload,
                limiter=app.state.limiter if cfg_.rate_limit_enabled else None,
            )
        except Exception as exc:
            if not _is_quota_error(exc):
                raise
            logger.warning("Bot webhook hit database quota limit; sending busy notice")
            if chat_id_raw is None:
                return {"ok": True, "reply": None}
            busy_text = (
                "လက်ရှိ ဝန်ဆောင်မှု ယာယီ မအားလပ်သေးပါ။ ခဏနေပြီး ပြန်လည် စမ်းကြည့်ပေးပါ။ 🙏"
                if cfg_.app_locale == "my"
                else "Service is temporarily busy right now. Please try again shortly."
            )
            chat_target = int(chat_id_raw) if str(chat_id_raw).lstrip("-").isdigit() else str(chat_id_raw)
            return {
                "ok": True,
                "reply": busy_text,
                "method": "sendMessage",
                "chat_id": chat_target,
                "text": busy_text,
                "disable_web_page_preview": True,
                "reply_markup": main_menu_markup(cfg_.app_locale),
            }
        if res is None:
            return {"ok": True, "reply": None}
        if cfg_.bot_token:
            await send_bot_dm(cfg_, res.chat_id, res.text, reply_markup=res.reply_markup)
            return {"ok": True, "reply": res.text}
        chat_target = int(res.chat_id) if str(res.chat_id).lstrip("-").isdigit() else res.chat_id
        body: dict[str, Any] = {
            "ok": True,
            "reply": res.text,
            "method": "sendMessage",
            "chat_id": chat_target,
            "text": res.text,
            "disable_web_page_preview": True,
        }
        if res.reply_markup:
            body["reply_markup"] = res.reply_markup
        return body

    @app.get("/api/ingest/state")
    async def ingest_state(
        response: Response,
        x_admin_key: str | None = Header(default=None, alias="X-Admin-Key"),
        db_: Any = Depends(get_db),
        cfg_: Settings = Depends(get_cfg),
    ) -> dict[str, Any]:
        _require_admin(cfg_, x_admin_key)
        response.headers["Cache-Control"] = "no-store"
        return await asyncio.to_thread(db_.get_ingest_state)

    @app.post("/api/ingest")
    async def ingest(
        request: Request,
        response: Response,
        payload: IngestRequest,
        x_admin_key: str | None = Header(default=None, alias="X-Admin-Key"),
        db_: Any = Depends(get_db),
        cfg_: Settings = Depends(get_cfg),
    ) -> dict[str, Any]:
        await _enforce_max_body(request, 10_485_760)
        _require_admin(cfg_, x_admin_key)
        response.headers["Cache-Control"] = "no-store"
        return await ingest_posts(
            cfg_,
            db_,
            [p.model_dump() for p in payload.posts],
            notify=payload.notify,
        )

    @app.delete("/api/posts/{post_id}")
    async def delete_post(
        post_id: int,
        response: Response,
        x_admin_key: str | None = Header(default=None, alias="X-Admin-Key"),
        db_: Any = Depends(get_db),
        cfg_: Settings = Depends(get_cfg),
    ) -> dict[str, Any]:
        _require_admin(cfg_, x_admin_key)
        response.headers["Cache-Control"] = "no-store"
        deleted = await asyncio.to_thread(db_.delete_post, post_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Post not found.")
        return {"deleted": True, "post_id": post_id}

    @app.post("/api/scan")
    async def trigger_scan(
        payload: ScanRequest | None = None,
        x_admin_key: str | None = Header(default=None, alias="X-Admin-Key"),
        db_: Any = Depends(get_db),
        cfg_: Settings = Depends(get_cfg),
    ) -> dict[str, Any]:
        _require_admin(cfg_, x_admin_key)
        if not cfg_.source_feed_url.strip():
            raise HTTPException(
                status_code=400,
                detail="Direct server scanning is disabled; updates are synced automatically by the scheduled scanner.",
            )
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
  <main class="container simple-page-wrap">
    <section class="main-card">{body_html}</section>
  </main>
</body>
</html>"""


app = create_app()
