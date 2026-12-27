"""CLI helper to run a single scan cycle locally or batch-ingest history to /api/ingest."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.bot import send_bot_dm
from app.config import Settings, get_settings
from app.db import Database
from app.matcher import normalize_identifier, normalize_name
from app.ocr import (
    ExtractedEntry,
    OcrPageResult,
    compute_image_sha256,
    extract_entries_from_image,
    extract_with_gemini,
    extract_with_rapidocr,
    should_use_gemini_fallback,
)
from app.pipeline import run_scan
from app.scraper import download_image, fetch_recent_posts, is_excluded_by_caption
from app.utils import utc_now_iso

_MEDIA_DOC_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".pdf")


def find_media_document_titles(doc_titles: list[str]) -> list[str]:
    """Return document attachment filenames that look like images or PDFs."""
    return [t for t in doc_titles if str(t).strip().lower().endswith(_MEDIA_DOC_EXTS)]


def _ocr_image_bytes_rapidocr(image_bytes: bytes) -> dict[str, Any]:
    """Top-level picklable worker function for parallel RapidOCR execution."""
    res = extract_with_rapidocr(image_bytes)
    return {
        "doc_type": res.doc_type,
        "list_date": res.list_date,
        "ocr_engine": res.ocr_engine,
        "entries": [e.to_dict() for e in res.entries],
    }


async def _request_with_retry(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    headers: dict[str, str],
    json: dict[str, Any] | None = None,
    attempts: int = 3,
) -> httpx.Response:
    """Retry transient 502/503/504 and network errors with exponential backoff (never retries 4xx)."""
    last_exc: Exception | None = None
    for attempt in range(attempts):
        try:
            resp = await client.request(method, url, headers=headers, json=json)
            if resp.status_code in (502, 503, 504) and attempt < attempts - 1:
                delay = 2.0 * (2**attempt)
                print(f"  [RETRY] {method} {url} -> HTTP {resp.status_code}; waiting {delay:.0f}s", flush=True)
                await asyncio.sleep(delay)
                continue
            return resp
        except httpx.TransportError as exc:
            last_exc = exc
            if attempt >= attempts - 1:
                raise
            delay = 2.0 * (2**attempt)
            print(f"  [RETRY] {method} {url} transport error ({exc}); waiting {delay:.0f}s", flush=True)
            await asyncio.sleep(delay)
    assert last_exc is not None
    raise last_exc


async def _fetch_ingest_state(
    client: httpx.AsyncClient,
    ingest_url: str,
    headers: dict[str, str],
) -> tuple[set[int], set[str]]:
    resp = await _request_with_retry(
        client,
        "GET",
        f"{ingest_url.rstrip('/')}/api/ingest/state",
        headers=headers,
    )
    if resp.status_code == 404:
        return set(), set()
    resp.raise_for_status()
    data = resp.json()
    post_ids = {int(pid) for pid in data.get("processed_post_ids") or []}
    img_hashes = {str(h) for h in data.get("processed_image_hashes") or [] if h}
    return post_ids, img_hashes


async def _download_with_limit(sem: asyncio.Semaphore, url: str) -> tuple[bytes | None, str | None]:
    async with sem:
        try:
            data = await download_image(url)
            return data, None
        except Exception as exc:
            return None, str(exc)


async def _dispatch_match_dms(settings: Settings, matches: list[dict[str, Any]]) -> tuple[int, int]:
    """Send direct messages for logged_only bot_dm matches returned by /api/ingest."""
    dms_sent = 0
    dms_failed = 0
    for m in matches:
        if (
            m.get("notify_channel") == "bot_dm"
            and m.get("notification_status") == "logged_only"
            and m.get("bot_chat_id")
            and m.get("dm_text")
        ):
            dm_res = await send_bot_dm(settings, str(m["bot_chat_id"]), str(m["dm_text"]))
            if dm_res.status == "sent":
                dms_sent += 1
            else:
                dms_failed += 1
            err_suffix = f" error={dm_res.error_message}" if dm_res.error_message else ""
            print(
                f"  [DM] subscription={m.get('subscription_id')} status={dm_res.status}{err_suffix}",
                flush=True,
            )
    return dms_sent, dms_failed


async def _scan_and_ingest(
    feed_url: str,
    ingest_url: str,
    admin_key: str | None,
    pages: int,
    batch_size: int = 3,
    workers: int = 4,
    backfill: bool = False,
    force: bool = False,
    provider_override: str | None = None,
) -> dict[str, Any]:
    settings = get_settings()
    provider = provider_override or settings.effective_ocr_provider
    if provider == "gemini" and not settings.gemini_api_key:
        raise SystemExit("GEMINI_API_KEY is required when using --provider gemini.")
    if provider == "hybrid" and not settings.gemini_api_key:
        print("Note: GEMINI_API_KEY is not set; running hybrid mode as rapidocr only.", flush=True)
        provider = "rapidocr"

    headers = {"Content-Type": "application/json"}
    if admin_key:
        headers["X-Admin-Key"] = admin_key

    async with httpx.AsyncClient(timeout=180.0) as client:
        if force:
            processed_ids: set[int] = set()
            known_hashes: set[str] = set()
        else:
            processed_ids, known_hashes = await _fetch_ingest_state(client, ingest_url, headers)
            print(
                f"Resume state: {len(processed_ids)} posts done, {len(known_hashes)} image hashes cached",
                flush=True,
            )

        posts = await fetch_recent_posts(
            feed_url=feed_url,
            max_pages=pages,
            stop_at_ids=None if (backfill or force) else processed_ids,
        )
        pending_posts = [p for p in posts if force or p.post_id not in processed_ids]
        print(
            f"Fetched {len(posts)} posts from feed; {len(pending_posts)} posts pending ingest (provider={provider})",
            flush=True,
        )
        if not pending_posts:
            if not backfill:
                hb_resp = await _request_with_retry(
                    client,
                    "POST",
                    f"{ingest_url.rstrip('/')}/api/ingest",
                    headers=headers,
                    json={"posts": [], "notify": False},
                )
                hb_resp.raise_for_status()
            return {
                "status": "up_to_date",
                "posts_ingested": 0,
                "images_ingested": 0,
                "images_skipped_hash": 0,
                "entries_ingested": 0,
                "matches_found": 0,
                "dms_sent": 0,
                "dms_failed": 0,
                "gemini_fallback_calls": 0,
                "doc_alerts_sent": 0,
                "errors": 0,
            }

        sem = asyncio.Semaphore(6)
        totals = {
            "status": "completed",
            "posts_ingested": 0,
            "images_ingested": 0,
            "images_skipped_hash": 0,
            "entries_ingested": 0,
            "matches_found": 0,
            "dms_sent": 0,
            "dms_failed": 0,
            "gemini_fallback_calls": 0,
            "doc_alerts_sent": 0,
            "errors": 0,
        }
        loop = asyncio.get_running_loop()
        executor: ProcessPoolExecutor | None = (
            ProcessPoolExecutor(max_workers=max(1, workers)) if provider in ("rapidocr", "hybrid") else None
        )
        try:
            total_batches = (len(pending_posts) + batch_size - 1) // batch_size
            for batch_idx in range(total_batches):
                batch_posts = pending_posts[batch_idx * batch_size : (batch_idx + 1) * batch_size]
                batch_payload: list[dict[str, Any]] = []
                batch_skipped_hashes = 0
                batch_errors = 0
                excluded_post_ids = {
                    p.post_id
                    for p in batch_posts
                    if is_excluded_by_caption(p.caption, p.context_caption, settings.exclude_caption_patterns)
                }
                caption_by_post = {p.post_id: (p.caption or p.context_caption or "") for p in batch_posts}
                for ep_id in sorted(excluded_post_ids):
                    print(f"  [EXCLUDED] post={ep_id} matched exclude_caption_patterns", flush=True)

                # Download all images in this batch concurrently
                download_tasks: list[tuple[int, int, str, str, asyncio.Task[tuple[bytes | None, str | None]]]] = []
                for p in batch_posts:
                    if p.post_id in excluded_post_ids:
                        continue
                    for idx, img_url in enumerate(p.photo_urls):
                        msg_url = (
                            p.photo_message_urls[idx]
                            if idx < len(p.photo_message_urls)
                            else p.source_url
                        )
                        task = asyncio.create_task(_download_with_limit(sem, img_url))
                        download_tasks.append((p.post_id, idx, img_url, msg_url, task))

                downloaded: dict[tuple[int, int], tuple[str, str, bytes | None, str | None]] = {}
                for post_id, idx, img_url, msg_url, task in download_tasks:
                    img_bytes, err = await task
                    downloaded[(post_id, idx)] = (img_url, msg_url, img_bytes, err)

                # Separate duplicate hashes vs images requiring OCR
                post_image_records: dict[int, list[dict[str, Any]]] = {p.post_id: [] for p in batch_posts}
                post_ok: dict[int, bool] = {p.post_id: True for p in batch_posts}
                ocr_jobs: list[tuple[int, int, int, str, str, str, bytes]] = []
                batch_seen_hashes: set[str] = set()

                for p in batch_posts:
                    if p.post_id in excluded_post_ids:
                        continue
                    total_imgs = len(p.photo_urls)
                    for idx in range(total_imgs):
                        img_url, msg_url, img_bytes, err = downloaded[(p.post_id, idx)]
                        if err or img_bytes is None:
                            print(f"  [WARN] post {p.post_id} img {idx} download failed: {err}", flush=True)
                            post_ok[p.post_id] = False
                            batch_errors += 1
                            continue
                        img_sha = compute_image_sha256(img_bytes)
                        if not force and (img_sha in known_hashes or img_sha in batch_seen_hashes):
                            post_image_records[p.post_id].append({
                                "image_index": idx,
                                "image_url": img_url,
                                "image_sha256": img_sha,
                                "message_url": msg_url,
                                "doc_type": "duplicate_skipped",
                                "list_date": None,
                                "ocr_engine": "hash_cache",
                                "entries": [],
                            })
                            batch_skipped_hashes += 1
                            continue
                        batch_seen_hashes.add(img_sha)
                        ocr_jobs.append((p.post_id, idx, total_imgs, img_url, msg_url, img_sha, img_bytes))

                # Run OCR (parallel processes for RapidOCR/hybrid, sequential with retry for Gemini)
                if ocr_jobs:
                    if executor is not None:
                        futures = [
                            loop.run_in_executor(executor, _ocr_image_bytes_rapidocr, job[6])
                            for job in ocr_jobs
                        ]
                        ocr_results = list(await asyncio.gather(*futures, return_exceptions=True))
                        if provider == "hybrid" and settings.gemini_api_key:
                            for job_i, (job, res_item) in enumerate(zip(ocr_jobs, ocr_results, strict=True)):
                                if isinstance(res_item, BaseException):
                                    continue
                                pseudo_entries = [
                                    ExtractedEntry(
                                        row_number=e.get("row_number"),
                                        raw_name=str(e.get("raw_name") or ""),
                                        normalized_name=str(e.get("normalized_name") or ""),
                                        raw_identifier=e.get("raw_identifier"),
                                        masked_identifier=e.get("masked_identifier"),
                                        from_category=e.get("from_category"),
                                        to_category=e.get("to_category"),
                                        list_date=e.get("list_date"),
                                        list_type=str(e.get("list_type") or res_item["doc_type"]),
                                        confidence=float(e.get("confidence") or 0.0),
                                    )
                                    for e in res_item.get("entries") or []
                                ]
                                pseudo = OcrPageResult(
                                    doc_type=res_item["doc_type"],
                                    list_date=res_item["list_date"],
                                    entries=pseudo_entries,
                                    ocr_engine=res_item["ocr_engine"],
                                )
                                if should_use_gemini_fallback(pseudo, image_index=job[1], total_images=job[2]):
                                    totals["gemini_fallback_calls"] += 1
                                    try:
                                        g_res = await extract_with_gemini(
                                            job[6],
                                            api_key=settings.gemini_api_key,
                                            model=settings.gemini_model,
                                            caption_context=caption_by_post.get(job[0], ""),
                                        )
                                        ocr_results[job_i] = {
                                            "doc_type": g_res.doc_type,
                                            "list_date": g_res.list_date,
                                            "ocr_engine": g_res.ocr_engine,
                                            "entries": [e.to_dict() for e in g_res.entries],
                                        }
                                        print(
                                            f"  [HYBRID] post {job[0]} img {job[1]} escalated -> "
                                            f"{g_res.ocr_engine} ({g_res.doc_type}, {len(g_res.entries)} rows)",
                                            flush=True,
                                        )
                                    except Exception as exc:
                                        print(
                                            f"  [WARN] post {job[0]} img {job[1]} Gemini fallback failed: {exc}",
                                            flush=True,
                                        )
                    else:
                        ocr_results = []
                        for job in ocr_jobs:
                            try:
                                res = await extract_entries_from_image(
                                    job[6],
                                    provider="gemini",
                                    gemini_api_key=settings.gemini_api_key,
                                    gemini_model=settings.gemini_model,
                                    caption_context=caption_by_post.get(job[0], ""),
                                )
                                ocr_results.append({
                                    "doc_type": res.doc_type,
                                    "list_date": res.list_date,
                                    "ocr_engine": res.ocr_engine,
                                    "entries": [e.to_dict() for e in res.entries],
                                })
                            except Exception as exc:
                                ocr_results.append(exc)

                    for job, result in zip(ocr_jobs, ocr_results, strict=True):
                        post_id, idx, _, img_url, msg_url, img_sha, _ = job
                        if isinstance(result, BaseException):
                            print(f"  [WARN] post {post_id} img {idx} OCR failed: {result}", flush=True)
                            post_ok[post_id] = False
                            batch_errors += 1
                            continue
                        known_hashes.add(img_sha)
                        post_image_records[post_id].append({
                            "image_index": idx,
                            "image_url": img_url,
                            "image_sha256": img_sha,
                            "message_url": msg_url,
                            "doc_type": result["doc_type"],
                            "list_date": result["list_date"],
                            "ocr_engine": result["ocr_engine"],
                            "entries": result["entries"],
                        })

                for p in batch_posts:
                    images_out = (
                        []
                        if p.post_id in excluded_post_ids
                        else sorted(post_image_records[p.post_id], key=lambda item: item["image_index"])
                    )
                    if p.post_id in excluded_post_ids:
                        status = "skipped_excluded"
                    elif not p.photo_urls:
                        status = "skipped_docs_only" if p.document_titles else "no_media"
                    else:
                        status = "processed" if post_ok[p.post_id] else "error"
                    batch_payload.append({
                        "post_id": p.post_id,
                        "source_name": p.source_name,
                        "source_url": p.source_url,
                        "posted_at": p.posted_at,
                        "caption": p.caption,
                        "context_caption": p.context_caption,
                        "photo_count": len(p.photo_urls),
                        "doc_count": len(p.document_titles),
                        "status": status,
                        "images": images_out,
                    })

                resp = await _request_with_retry(
                    client,
                    "POST",
                    f"{ingest_url.rstrip('/')}/api/ingest",
                    headers=headers,
                    json={"posts": batch_payload, "notify": not backfill},
                )
                resp.raise_for_status()
                res_json = resp.json()

                totals["posts_ingested"] += int(res_json.get("posts_ingested", 0))
                totals["images_ingested"] += int(res_json.get("images_ingested", 0))
                totals["images_skipped_hash"] += batch_skipped_hashes
                totals["entries_ingested"] += int(res_json.get("entries_ingested", 0))
                totals["matches_found"] += int(res_json.get("matches_found", 0))
                totals["errors"] += batch_errors

                ids_str = ",".join(str(p.post_id) for p in batch_posts)
                print(
                    f"[batch {batch_idx + 1}/{total_batches}] posts=[{ids_str}] "
                    f"imgs={res_json.get('images_ingested', 0)} (skipped_dup={batch_skipped_hashes}) "
                    f"entries={res_json.get('entries_ingested', 0)} total_entries={totals['entries_ingested']} "
                    f"errs={batch_errors}",
                    flush=True,
                )

                if not backfill:
                    dms_sent, dms_failed = await _dispatch_match_dms(
                        settings, res_json.get("matches") or []
                    )
                    totals["dms_sent"] += dms_sent
                    totals["dms_failed"] += dms_failed
                    for p in batch_posts:
                        if p.photo_urls or p.post_id in excluded_post_ids:
                            continue
                        media_docs = find_media_document_titles(p.document_titles)
                        if not media_docs:
                            continue
                        print(
                            f"  [DOC_ONLY] post={p.post_id} files={len(media_docs)} url={p.source_url}",
                            flush=True,
                        )
                        if settings.admin_chat_id and settings.bot_token and settings.bot_api_base_url:
                            preview = ", ".join(media_docs[:5])
                            if len(media_docs) > 5:
                                preview += f" (+{len(media_docs) - 5} more)"
                            alert_text = (
                                f"Document-only post detected (post #{p.post_id})\n"
                                f"Files ({len(media_docs)}): {preview}\n"
                                f"Source: {p.source_url}\n\n"
                                "Forward those files to this bot to run OCR and index them."
                            )
                            admin_res = await send_bot_dm(settings, settings.admin_chat_id.strip(), alert_text)
                            if admin_res.status == "sent":
                                totals["doc_alerts_sent"] += 1
        finally:
            if executor is not None:
                executor.shutdown(wait=True)

    return totals


async def _run_smoke_test(
    ingest_url: str,
    admin_key: str | None,
    smoke_name: str,
    smoke_id: str | None = None,
    post_id: int = 999999,
    keep_post: bool = False,
) -> dict[str, Any]:
    """Send a synthetic post through /api/ingest, dispatch match DMs, and delete the synthetic post."""
    settings = get_settings()
    cleaned_name = smoke_name.strip()
    norm_name = normalize_name(cleaned_name)
    if not norm_name:
        raise SystemExit("Invalid --smoke-test-name: must contain a non-empty name.")

    masked_id: str | None = None
    if smoke_id and smoke_id.strip():
        masked_id = normalize_identifier(smoke_id)
        if not masked_id:
            raise SystemExit(
                "Invalid --smoke-test-id: use first 2 letters + 2 digits and last 2 digits (e.g. ZZ9900)."
            )

    base_url = ingest_url.rstrip("/")
    now = utc_now_iso()
    list_date = now[:10]
    synthetic_post = {
        "post_id": int(post_id),
        "source_name": "smoke_test",
        "source_url": base_url,
        "posted_at": now,
        "caption": "Synthetic alert smoke test",
        "context_caption": "",
        "photo_count": 1,
        "doc_count": 0,
        "status": "processed",
        "images": [
            {
                "image_index": 0,
                "image_url": "",
                "image_sha256": None,
                "message_url": base_url,
                "doc_type": "name_id_list",
                "list_date": list_date,
                "ocr_engine": "smoke_test",
                "entries": [
                    {
                        "row_number": 1,
                        "raw_name": cleaned_name.upper(),
                        "normalized_name": norm_name,
                        "raw_identifier": None,
                        "masked_identifier": masked_id,
                        "from_category": None,
                        "to_category": None,
                        "list_date": list_date,
                        "list_type": "name_id_list",
                    }
                ],
            }
        ],
    }

    headers = {"Content-Type": "application/json"}
    if admin_key:
        headers["X-Admin-Key"] = admin_key

    cleaned_up = False
    async with httpx.AsyncClient(timeout=60.0) as client:
        try:
            resp = await _request_with_retry(
                client,
                "POST",
                f"{base_url}/api/ingest",
                headers=headers,
                json={"posts": [synthetic_post], "notify": True},
            )
            resp.raise_for_status()
            res_json = resp.json()
            dms_sent, dms_failed = await _dispatch_match_dms(settings, res_json.get("matches") or [])
        finally:
            if not keep_post:
                try:
                    del_resp = await _request_with_retry(
                        client,
                        "DELETE",
                        f"{base_url}/api/posts/{int(post_id)}",
                        headers=headers,
                    )
                    cleaned_up = del_resp.status_code == 200
                    if not cleaned_up:
                        print(
                            f"  [WARN] smoke-test cleanup DELETE /api/posts/{int(post_id)} -> HTTP {del_resp.status_code}",
                            flush=True,
                        )
                except Exception as exc:
                    print(f"  [WARN] smoke-test cleanup failed: {exc}", flush=True)

    return {
        "status": "completed",
        "post_id": int(post_id),
        "matches_found": int(res_json.get("matches_found", 0)),
        "dms_sent": dms_sent,
        "dms_failed": dms_failed,
        "cleaned_up": cleaned_up,
    }


def _write_summary_file(path_str: str | None, data: dict[str, Any]) -> None:
    if not path_str:
        return
    out_path = Path(path_str)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(data, indent=2), encoding="utf-8")


async def _main() -> None:
    parser = argparse.ArgumentParser(description="Run a single web-feed scan cycle or historical backfill")
    parser.add_argument("--feed-url", default=None, help="Override SOURCE_FEED_URL for this run")
    parser.add_argument("--pages", type=int, default=2, help="Number of feed preview pages to fetch")
    parser.add_argument("--all", action="store_true", help="Walk full available feed history (up to 200 pages)")
    parser.add_argument("--batch-size", type=int, default=3, help="Posts per /api/ingest checkpoint batch")
    parser.add_argument("--workers", type=int, default=4, help="Parallel OCR worker processes for rapidocr")
    parser.add_argument("--backfill", action="store_true", help="Historical backfill mode (notify=false)")
    parser.add_argument("--force", action="store_true", help="Re-OCR posts even if already processed")
    parser.add_argument(
        "--provider",
        choices=["rapidocr", "hybrid", "gemini"],
        default=None,
        help="Override OCR provider for this run",
    )
    parser.add_argument("--ingest-url", default=None, help="Optional remote Telescope base URL to push OCR results to")
    parser.add_argument("--admin-key", default=None, help="Optional X-Admin-Key for /api/ingest")
    parser.add_argument("--smoke-test-name", default=None, help="Run a self-cleaning synthetic alert smoke test for this name")
    parser.add_argument("--smoke-test-id", default=None, help="Optional masked identifier for --smoke-test-name")
    parser.add_argument("--smoke-test-post-id", type=int, default=999999, help="Synthetic post ID for smoke test")
    parser.add_argument("--summary-file", default=None, help="Optional path to write the JSON run summary")
    args = parser.parse_args()

    pages = 200 if args.all else args.pages
    settings = get_settings()
    if args.smoke_test_name is not None and args.smoke_test_name.strip():
        if not args.ingest_url:
            raise SystemExit("--ingest-url is required when using --smoke-test-name.")
        res = await _run_smoke_test(
            ingest_url=args.ingest_url,
            admin_key=args.admin_key or settings.admin_api_key,
            smoke_name=args.smoke_test_name,
            smoke_id=args.smoke_test_id,
            post_id=args.smoke_test_post_id,
        )
        _write_summary_file(args.summary_file, res)
        print(json.dumps(res, indent=2), flush=True)
        return

    if args.ingest_url:
        feed_url = (args.feed_url or settings.source_feed_url).strip()
        if not feed_url:
            raise SystemExit("SOURCE_FEED_URL (or --feed-url) is required when using --ingest-url.")
        res = await _scan_and_ingest(
            feed_url=feed_url,
            ingest_url=args.ingest_url,
            admin_key=args.admin_key or settings.admin_api_key,
            pages=pages,
            batch_size=max(1, args.batch_size),
            workers=max(1, args.workers),
            backfill=args.backfill,
            force=args.force,
            provider_override=args.provider,
        )
        _write_summary_file(args.summary_file, res)
        print(json.dumps(res, indent=2), flush=True)
        return

    db = Database(settings.db_path)
    summary = await run_scan(
        settings,
        db,
        max_pages=pages,
        force_reprocess=args.force,
        feed_url_override=args.feed_url,
    )
    print(json.dumps(summary.__dict__, indent=2))
    print("\nDB Stats:", json.dumps(db.get_stats(), indent=2))


if __name__ == "__main__":
    asyncio.run(_main())
