"""End-to-end scan and ingest pipeline: scrape -> OCR -> persist -> match -> notify."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any

from app.config import Settings
from app.matcher import match_subscription
from app.notifier import send_match_notification

logger = logging.getLogger(__name__)

# Serialize scans so scheduled & manual triggers never overlap
_scan_lock = asyncio.Lock()


@dataclass
class ScanSummary:
    run_id: int | str
    status: str
    posts_checked: int = 0
    images_processed: int = 0
    entries_extracted: int = 0
    matches_found: int = 0
    errors: list[str] = field(default_factory=list)


async def match_and_notify_for_entries(
    settings: Settings,
    db: Any,
    entries: list[dict[str, Any]],
    subscriptions: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Match a batch of stored entries against active subscriptions and send alerts."""
    if not entries:
        return []

    active_subs = subscriptions if subscriptions is not None else db.list_active_subscriptions()
    if not active_subs:
        return []

    matches: list[dict[str, Any]] = []
    matched_once_sub_ids: set[str] = set()

    for sub in active_subs:
        sub_id = str(sub["id"])
        for entry in entries:
            if sub_id in matched_once_sub_ids:
                break
            result = match_subscription(sub, entry)
            if not result:
                continue

            entry_id = entry["id"]
            post_id = int(entry["post_id"])
            if db.has_notification(sub["id"], post_id, entry_id):
                continue

            send_res = await send_match_notification(settings, sub, entry)
            if send_res.status != "pending_link":
                db.record_notification(
                    subscription_id=sub["id"],
                    entry_id=entry_id,
                    post_id=post_id,
                    status=send_res.status,
                    error_message=send_res.error_message,
                )
            match_info: dict[str, Any] = {
                "subscription_id": sub["id"],
                "entry_id": entry_id,
                "post_id": post_id,
                "name": entry.get("raw_name"),
                "masked_identifier": entry.get("masked_identifier"),
                "list_date": entry.get("list_date"),
                "list_type": entry.get("list_type"),
                "source_url": entry.get("source_url") or "",
                "notify_channel": sub.get("notify_channel") or "email",
                "bot_chat_id": sub.get("bot_chat_id"),
                "score": result.score,
                "reason": result.reason,
                "notification_status": send_res.status,
            }
            if send_res.dm_text:
                match_info["dm_text"] = send_res.dm_text
            matches.append(match_info)
            if sub.get("notify_once", 1) and send_res.status not in ("pending_link", "failed"):
                db.mark_subscription_matched(sub["id"])
                matched_once_sub_ids.add(sub_id)

    return matches


async def ingest_posts(
    settings: Settings,
    db: Any,
    posts_payload: list[dict[str, Any]],
    notify: bool = True,
) -> dict[str, Any]:
    """Persist pre-extracted posts/entries pushed by an external OCR worker and optionally notify matches."""
    run_id = db.start_scan_run()
    posts_ingested = 0
    images_ingested = 0
    entries_ingested = 0
    new_entries: list[dict[str, Any]] = []

    try:
        for post in posts_payload:
            post_id = int(post["post_id"])
            images = post.get("images") or []
            if hasattr(db, "save_post_bundle"):
                stored_all = db.save_post_bundle(post, images)
                posts_ingested += 1
                images_ingested += len(images)
                entries_ingested += len(stored_all)
                new_entries.extend(stored_all)
                continue

            status = post.get("status") or ("processed" if images else "no_media")
            post_source_url = post.get("source_url") or ""
            db.upsert_post(
                post_id=post_id,
                source_name=post.get("source_name") or "feed",
                source_url=post_source_url,
                posted_at=post.get("posted_at"),
                caption=post.get("caption") or "",
                context_caption=post.get("context_caption") or "",
                photo_count=int(post.get("photo_count", len(images))),
                doc_count=int(post.get("doc_count", 0)),
                status=status,
            )
            posts_ingested += 1
            for img in images:
                msg_url = img.get("message_url") or post_source_url
                stored = db.replace_post_image_entries(
                    post_id=post_id,
                    image_index=int(img.get("image_index", 0)),
                    image_url=img.get("image_url") or "",
                    doc_type=img.get("doc_type") or "non_list",
                    list_date=img.get("list_date"),
                    ocr_engine=img.get("ocr_engine") or "external",
                    entries=img.get("entries") or [],
                    image_sha256=img.get("image_sha256"),
                    message_url=msg_url,
                )
                for row in stored:
                    row.setdefault("source_url", msg_url)
                images_ingested += 1
                entries_ingested += len(stored)
                new_entries.extend(stored)

        matches = await match_and_notify_for_entries(settings, db, new_entries) if notify else []
        db.finish_scan_run(
            run_id=run_id,
            status="completed",
            posts_checked=posts_ingested,
            images_processed=images_ingested,
            entries_extracted=entries_ingested,
            matches_found=len(matches),
        )
        return {
            "run_id": run_id,
            "status": "completed",
            "posts_ingested": posts_ingested,
            "images_ingested": images_ingested,
            "entries_ingested": entries_ingested,
            "matches_found": len(matches),
            "matches": matches,
        }
    except Exception as exc:
        logger.exception("Ingest run %s failed", run_id)
        db.finish_scan_run(
            run_id=run_id,
            status="failed",
            posts_checked=posts_ingested,
            images_processed=images_ingested,
            entries_extracted=entries_ingested,
            matches_found=0,
            error_message=str(exc),
        )
        raise


async def run_scan(
    settings: Settings,
    db: Any,
    max_pages: int | None = None,
    force_reprocess: bool = False,
    feed_url_override: str | None = None,
) -> ScanSummary:
    """Scrape public feed posts, run OCR on new images, and send match alerts."""
    feed_url = (feed_url_override or settings.source_feed_url).strip()
    if not feed_url:
        logger.info("SOURCE_FEED_URL is not configured; skipping scan.")
        return ScanSummary(run_id=0, status="not_configured")

    from app.scraper import download_image, fetch_recent_posts, is_excluded_by_caption

    if _scan_lock.locked():
        logger.info("Scan already running; skipping overlapping trigger.")
        return ScanSummary(run_id=0, status="already_running")

    async with _scan_lock:
        run_id = db.start_scan_run()
        pages = max_pages or settings.initial_scrape_pages
        posts_checked = 0
        images_processed = 0
        entries_extracted = 0
        errors: list[str] = []
        new_entries: list[dict[str, Any]] = []

        try:
            processed_ids = set() if force_reprocess else db.get_processed_post_ids()
            known_hashes = set() if force_reprocess else db.get_processed_image_hashes()
            posts = await fetch_recent_posts(
                feed_url=feed_url,
                max_pages=pages,
                stop_at_ids=processed_ids if not force_reprocess else None,
            )

            for post in posts:
                posts_checked += 1
                if not force_reprocess and post.post_id in processed_ids:
                    continue

                if is_excluded_by_caption(post.caption, post.context_caption, settings.exclude_caption_patterns):
                    db.upsert_post(
                        post_id=post.post_id,
                        source_name=post.source_name,
                        source_url=post.source_url,
                        posted_at=post.posted_at,
                        caption=post.caption,
                        context_caption=post.context_caption,
                        photo_count=len(post.photo_urls),
                        doc_count=len(post.document_titles),
                        status="skipped_excluded",
                    )
                    logger.info("Post %s/%d skipped (excluded caption pattern)", post.source_name, post.post_id)
                    continue

                if not post.photo_urls:
                    status = "skipped_docs_only" if post.document_titles else "no_media"
                    db.upsert_post(
                        post_id=post.post_id,
                        source_name=post.source_name,
                        source_url=post.source_url,
                        posted_at=post.posted_at,
                        caption=post.caption,
                        context_caption=post.context_caption,
                        photo_count=0,
                        doc_count=len(post.document_titles),
                        status=status,
                    )
                    logger.info("Post %s/%d recorded as %s", post.source_name, post.post_id, status)
                    continue

                db.upsert_post(
                    post_id=post.post_id,
                    source_name=post.source_name,
                    source_url=post.source_url,
                    posted_at=post.posted_at,
                    caption=post.caption,
                    context_caption=post.context_caption,
                    photo_count=len(post.photo_urls),
                    doc_count=len(post.document_titles),
                    status="pending",
                )

                post_ok = True
                for img_idx, img_url in enumerate(post.photo_urls):
                    msg_url = (
                        post.photo_message_urls[img_idx]
                        if img_idx < len(post.photo_message_urls)
                        else post.source_url
                    )
                    try:
                        img_bytes = await download_image(img_url)
                        from app.ocr import compute_image_sha256

                        img_sha = compute_image_sha256(img_bytes)
                        if img_sha in known_hashes:
                            db.replace_post_image_entries(
                                post_id=post.post_id,
                                image_index=img_idx,
                                image_url=img_url,
                                doc_type="duplicate_skipped",
                                list_date=None,
                                ocr_engine="hash_cache",
                                entries=[],
                                image_sha256=img_sha,
                                message_url=msg_url,
                            )
                            logger.info("Post %d img %d skipped (duplicate hash %s)", post.post_id, img_idx, img_sha[:12])
                            continue

                        ocr_res = await _run_ocr_async(
                            settings,
                            img_bytes,
                            image_index=img_idx,
                            total_images=len(post.photo_urls),
                            caption_context=post.caption or post.context_caption,
                        )
                        known_hashes.add(img_sha)
                        stored = db.replace_post_image_entries(
                            post_id=post.post_id,
                            image_index=img_idx,
                            image_url=img_url,
                            doc_type=ocr_res.doc_type,
                            list_date=ocr_res.list_date,
                            ocr_engine=ocr_res.ocr_engine,
                            entries=[e.to_dict() for e in ocr_res.entries],
                            image_sha256=img_sha,
                            message_url=msg_url,
                        )
                        for row in stored:
                            row["source_url"] = msg_url
                        images_processed += 1
                        entries_extracted += len(stored)
                        new_entries.extend(stored)
                        logger.info(
                            "Post %d img %d: %s, %d rows, date=%s",
                            post.post_id,
                            img_idx,
                            ocr_res.doc_type,
                            len(stored),
                            ocr_res.list_date,
                        )
                    except Exception as exc:
                        post_ok = False
                        msg = f"Post {post.post_id} img {img_idx}: {exc}"
                        errors.append(msg)
                        logger.exception("Failed processing %s", msg)

                db.upsert_post(
                    post_id=post.post_id,
                    source_name=post.source_name,
                    source_url=post.source_url,
                    posted_at=post.posted_at,
                    caption=post.caption,
                    context_caption=post.context_caption,
                    photo_count=len(post.photo_urls),
                    doc_count=len(post.document_titles),
                    status="processed" if post_ok else "error",
                )

            matches = await match_and_notify_for_entries(settings, db, new_entries)
            final_status = "completed" if not errors else "completed_with_errors"
            db.finish_scan_run(
                run_id=run_id,
                status=final_status,
                posts_checked=posts_checked,
                images_processed=images_processed,
                entries_extracted=entries_extracted,
                matches_found=len(matches),
                error_message="; ".join(errors[:5]) if errors else None,
            )
            return ScanSummary(
                run_id=run_id,
                status=final_status,
                posts_checked=posts_checked,
                images_processed=images_processed,
                entries_extracted=entries_extracted,
                matches_found=len(matches),
                errors=errors,
            )
        except Exception as exc:
            logger.exception("Scan run %s failed", run_id)
            db.finish_scan_run(
                run_id=run_id,
                status="failed",
                posts_checked=posts_checked,
                images_processed=images_processed,
                entries_extracted=entries_extracted,
                matches_found=0,
                error_message=str(exc),
            )
            return ScanSummary(
                run_id=run_id,
                status="failed",
                posts_checked=posts_checked,
                images_processed=images_processed,
                entries_extracted=entries_extracted,
                errors=[str(exc)],
            )


async def _run_ocr_async(
    settings: Settings,
    img_bytes: bytes,
    *,
    image_index: int = 0,
    total_images: int = 1,
    caption_context: str = "",
):
    from app.ocr import extract_entries_from_image, extract_with_rapidocr

    provider = settings.effective_ocr_provider
    if provider == "gemini":
        return await extract_entries_from_image(
            img_bytes,
            provider="gemini",
            gemini_api_key=settings.gemini_api_key,
            gemini_model=settings.gemini_model,
            image_index=image_index,
            total_images=total_images,
            caption_context=caption_context,
        )
    if provider == "hybrid":
        try:
            return await extract_entries_from_image(
                img_bytes,
                provider="hybrid",
                gemini_api_key=settings.gemini_api_key,
                gemini_model=settings.gemini_model,
                image_index=image_index,
                total_images=total_images,
                caption_context=caption_context,
            )
        except ImportError:
            return await extract_entries_from_image(
                img_bytes,
                provider="gemini",
                gemini_api_key=settings.gemini_api_key,
                gemini_model=settings.gemini_model,
                image_index=image_index,
                total_images=total_images,
                caption_context=caption_context,
            )
    try:
        return await asyncio.to_thread(extract_with_rapidocr, img_bytes)
    except ImportError as exc:
        raise RuntimeError(
            "Local OCR dependencies (RapidOCR/numpy/Pillow) are not installed in this runtime. "
            "Use the external scan worker (/api/ingest) or configure GEMINI_API_KEY."
        ) from exc
