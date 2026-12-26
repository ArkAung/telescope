"""Server-side Google Cloud Firestore storage backend matching Database's interface.

Designed for Firestore free-tier daily read limits:
- Entries are embedded inside ``posts/{postId}`` (schemaVersion=2) for 1-write ingests.
- A zlib-compressed positional index is mirrored in ``meta/search_index`` so cold-start
  searches read 1 document instead of scanning every post document.
- ``meta/stats`` (including subscription counters and lastScan) and ``meta/ingest_state``
  keep cold-start ``/api/health`` and ``/api/ingest/state`` at 1 document read each.
- ``bot_sessions`` live in memory only (30m TTL, 0 Firestore reads/writes/deletes).
- All calls use a fast-fail retry policy so ``429 ResourceExhausted`` never hangs for 60s.
"""

from __future__ import annotations

import json
import logging
import secrets
import threading
import time
import zlib
from datetime import UTC, datetime, timedelta
from typing import Any

from google.api_core import exceptions as gexc
from google.api_core.retry import Retry, if_exception_type
from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from app.utils import generate_bot_link_token, utc_now_iso

logger = logging.getLogger(__name__)

_COMPLETED_STATUSES = ("processed", "skipped_docs_only", "no_media", "skipped_excluded")
_SEARCH_INDEX_VERSION = 1
_SEARCH_INDEX_MAX_BYTES = 900_000  # Safety margin under Firestore's 1 MiB document limit
_BOT_SESSION_CACHE_MAX = 2000
_BOT_SESSION_TTL_SECONDS = 1800

_FAST_RETRY = Retry(
    predicate=if_exception_type(gexc.ServiceUnavailable, gexc.DeadlineExceeded),
    initial=0.3,
    maximum=2.0,
    deadline=8.0,
)

_POST_SUMMARY_FIELDS = [
    "postId",
    "sourceName",
    "sourceUrl",
    "postedAt",
    "caption",
    "contextCaption",
    "photoCount",
    "docCount",
    "status",
    "scrapedAt",
    "entryCount",
    "docTypes",
    "listDates",
]


def is_quota_error(exc: BaseException) -> bool:
    """Return True when Firestore rejected the request due to quota exhaustion."""
    name = type(exc).__name__
    if name == "ResourceExhausted":
        return True
    if name == "RetryError":
        msg = str(exc)
        low = msg.lower()
        return "quota" in low or "429" in msg or "ResourceExhausted" in msg
    return False


def _sort_entries(entries: list[dict[str, Any]]) -> None:
    entries.sort(
        key=lambda r: (
            -int(r["post_id"]),
            int(r.get("image_index", 0)),
            r["row_number"] if r.get("row_number") is not None else 9999,
        )
    )


def _encode_search_index(entries: list[dict[str, Any]]) -> bytes:
    """Pack searchable entries (no raw_identifier/image_url/sha) as zlib-compressed JSON."""
    rows = [
        [
            e["id"],
            int(e["post_id"]),
            int(e.get("image_index", 0)),
            e.get("row_number"),
            e.get("raw_name", ""),
            e.get("normalized_name", ""),
            e.get("masked_identifier"),
            e.get("from_category"),
            e.get("to_category"),
            e.get("list_date"),
            e.get("list_type"),
            e.get("source_url", ""),
            e.get("source_name", ""),
            e.get("posted_at"),
        ]
        for e in entries
    ]
    raw = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return zlib.compress(raw, level=9)


def _decode_search_index(blob: bytes) -> list[dict[str, Any]]:
    """Unpack zlib-compressed positional rows back into entry dicts."""
    rows = json.loads(zlib.decompress(blob).decode("utf-8"))
    out: list[dict[str, Any]] = []
    for row in rows:
        out.append({
            "id": row[0],
            "post_id": int(row[1]),
            "image_index": int(row[2]),
            "row_number": row[3],
            "raw_name": row[4],
            "normalized_name": row[5],
            "masked_identifier": row[6],
            "from_category": row[7],
            "to_category": row[8],
            "list_date": row[9],
            "list_type": row[10],
            "source_url": row[11],
            "source_name": row[12],
            "posted_at": row[13],
        })
    return out


class FirestoreDatabase:
    def __init__(self, project_id: str | None = None, database_id: str = "telescope-db") -> None:
        self.client = firestore.Client(project=project_id or None, database=database_id)
        self.posts = self.client.collection("posts")
        self.entries = self.client.collection("entries")
        self.subscriptions = self.client.collection("subscriptions")
        self.notifications = self.client.collection("notifications")
        self.scan_runs = self.client.collection("scan_runs")
        self.bot_sessions = self.client.collection("bot_sessions")
        self.meta = self.client.collection("meta")

        self._posts_cache: dict[int, dict[str, Any]] | None = None
        self._posts_cache_ts: float = 0.0
        self._entries_cache: list[dict[str, Any]] | None = None
        self._entries_cache_ts: float = 0.0
        self._search_tuples: list[tuple[str, str, str, dict[str, Any]]] | None = None
        self._cache_ttl_sec: float = 21600.0  # 6 hours

        self._stats_cache: dict[str, Any] | None = None
        self._stats_cache_ts: float = 0.0
        self._stats_ttl_sec: float = 900.0  # 15 minutes

        self._entries_lock = threading.Lock()
        self._stats_lock = threading.Lock()
        self._bot_sessions_cache: dict[str, dict[str, Any] | None] = {}
        self._active_run_starts: dict[str, str] = {}

    def _set_entries_cache(self, entries: list[dict[str, Any]], ts: float | None = None) -> None:
        tuples: list[tuple[str, str, str, dict[str, Any]]] = []
        for e in entries:
            norm = " ".join((e.get("normalized_name") or "").upper().split())
            tuples.append((norm, norm.replace(" ", ""), (e.get("masked_identifier") or "").upper(), e))
        self._entries_cache = entries
        self._search_tuples = tuples
        self._entries_cache_ts = ts if ts is not None else time.monotonic()

    def _invalidate_cache(self) -> None:
        self._posts_cache = None
        self._posts_cache_ts = 0.0
        self._entries_cache = None
        self._entries_cache_ts = 0.0
        self._search_tuples = None
        self._stats_cache = None
        self._stats_cache_ts = 0.0

    def _delete_meta_docs(self) -> None:
        for doc_name in ("ingest_state", "stats", "search_index"):
            try:
                self.meta.document(doc_name).delete(retry=_FAST_RETRY, timeout=10.0)
            except Exception as exc:
                logger.warning("Could not delete meta/%s: %s", doc_name, exc)

    # ── Posts & Images (embedded schemaVersion=2) ───────────────────────────

    @staticmethod
    def _compact_entry(e: dict[str, Any], list_date: str | None, doc_type: str) -> dict[str, Any]:
        # Data minimization: never persist raw unmasked identifiers in Firestore.
        return {
            "rowNumber": e.get("row_number"),
            "rawName": e["raw_name"],
            "normalizedName": e["normalized_name"],
            "maskedIdentifier": e.get("masked_identifier"),
            "fromCategory": e.get("from_category"),
            "toCategory": e.get("to_category"),
            "listDate": e.get("list_date") or list_date,
            "listType": e.get("list_type") or doc_type,
            "confidence": round(float(e.get("confidence", 0.0)), 4),
        }

    @staticmethod
    def _flatten_post_entries(doc_id: str, data: dict[str, Any]) -> list[dict[str, Any]]:
        post_id = int(data.get("postId", doc_id))
        source_name = data.get("sourceName", "")
        post_source_url = data.get("sourceUrl", "")
        posted_at = data.get("postedAt")
        images = data.get("images") or {}
        if not isinstance(images, dict):
            return []

        rows: list[dict[str, Any]] = []
        for img_key in sorted(images.keys(), key=lambda k: int(k) if str(k).isdigit() else 9999):
            img_meta = images.get(img_key) or {}
            img_idx = int(img_key) if str(img_key).isdigit() else 0
            raw_entries = img_meta.get("entries") or []
            if not raw_entries:
                continue
            img_url = img_meta.get("imageUrl") or ""
            msg_url = img_meta.get("messageUrl") or post_source_url
            img_sha = img_meta.get("imageSha256")
            img_date = img_meta.get("listDate")
            img_type = img_meta.get("docType") or "unknown"
            for idx, item in enumerate(raw_entries):
                rows.append({
                    "id": f"{post_id}_{img_idx}_{idx}",
                    "post_id": post_id,
                    "image_index": img_idx,
                    "row_number": item.get("rowNumber"),
                    "raw_name": item.get("rawName", ""),
                    "normalized_name": item.get("normalizedName", ""),
                    "masked_identifier": item.get("maskedIdentifier"),
                    "from_category": item.get("fromCategory"),
                    "to_category": item.get("toCategory"),
                    "list_date": item.get("listDate") or img_date,
                    "list_type": item.get("listType") or img_type,
                    "source_name": source_name,
                    "source_url": msg_url,
                    "image_url": img_url,
                    "image_sha256": img_sha,
                    "posted_at": posted_at,
                    "confidence": float(item.get("confidence", 0.0)),
                })
        return rows

    def _rebuild_entries_cache(self, posts_map: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
        all_entries: list[dict[str, Any]] = []
        for pid, data in posts_map.items():
            all_entries.extend(self._flatten_post_entries(str(pid), data))
        _sort_entries(all_entries)
        self._set_entries_cache(all_entries)
        return all_entries

    def _ensure_posts_loaded(self) -> dict[int, dict[str, Any]]:
        now = time.monotonic()
        if self._posts_cache is not None and (now - self._posts_cache_ts) < self._cache_ttl_sec:
            return self._posts_cache

        with self._entries_lock:
            now = time.monotonic()
            if self._posts_cache is not None and (now - self._posts_cache_ts) < self._cache_ttl_sec:
                return self._posts_cache
            return self._ensure_posts_loaded_unlocked(now)

    def _ensure_posts_loaded_unlocked(self, now: float | None = None) -> dict[int, dict[str, Any]]:
        ts = now if now is not None else time.monotonic()
        posts_map: dict[int, dict[str, Any]] = {}
        try:
            for snap in self.posts.stream(retry=_FAST_RETRY, timeout=15.0):
                data = snap.to_dict() or {}
                pid = int(data.get("postId", snap.id))
                posts_map[pid] = data
        except Exception as exc:
            if is_quota_error(exc) and self._posts_cache is not None:
                logger.warning("Firestore quota exceeded; serving stale posts/entries cache")
                return self._posts_cache
            raise

        self._posts_cache = posts_map
        self._posts_cache_ts = ts
        self._rebuild_entries_cache(posts_map)
        return posts_map

    def _compute_ingest_state_from_posts(self, posts_map: dict[int, dict[str, Any]]) -> dict[str, Any]:
        processed_ids: set[int] = set()
        image_hashes: set[str] = set()
        entries_count = 0

        for pid, data in posts_map.items():
            entries_count += int(data.get("entryCount", 0))
            if data.get("status") in _COMPLETED_STATUSES and int(data.get("schemaVersion", 1)) >= 2:
                processed_ids.add(int(pid))
            for h in data.get("imageHashes") or []:
                if h:
                    image_hashes.add(str(h))

        sorted_ids = sorted(processed_ids)
        return {
            "processed_post_ids": sorted_ids,
            "processed_image_hashes": sorted(image_hashes),
            "highest_post_id": max(sorted_ids) if sorted_ids else None,
            "lowest_post_id": min(sorted_ids) if sorted_ids else None,
            "posts_count": len(posts_map),
            "entries_count": entries_count,
        }

    def _write_search_index(self, entries: list[dict[str, Any]]) -> None:
        try:
            blob = _encode_search_index(entries)
            if len(blob) > _SEARCH_INDEX_MAX_BYTES:
                logger.warning(
                    "Compressed search_index (%d bytes) exceeds limit (%d); removing",
                    len(blob),
                    _SEARCH_INDEX_MAX_BYTES,
                )
                self.meta.document("search_index").delete(retry=_FAST_RETRY, timeout=10.0)
                return
            self.meta.document("search_index").set(
                {
                    "version": _SEARCH_INDEX_VERSION,
                    "entryCount": len(entries),
                    "blob": blob,
                    "updatedAt": utc_now_iso(),
                },
                retry=_FAST_RETRY,
                timeout=10.0,
            )
        except Exception as exc:
            logger.warning("Could not write meta/search_index: %s", exc)

    def _read_search_index(self) -> list[dict[str, Any]] | None:
        snap = self.meta.document("search_index").get(retry=_FAST_RETRY, timeout=10.0)
        if not snap.exists:
            return None
        data = snap.to_dict() or {}
        blob = data.get("blob")
        if data.get("version") != _SEARCH_INDEX_VERSION or not isinstance(blob, (bytes, bytearray)):
            return None
        return _decode_search_index(bytes(blob))

    def _sync_meta_from_posts_cache(self, last_scan: dict[str, Any] | None = None) -> None:
        if self._posts_cache is None:
            return
        state = self._compute_ingest_state_from_posts(self._posts_cache)
        now = utc_now_iso()
        try:
            self.meta.document("ingest_state").set(
                {
                    "processedPostIds": state["processed_post_ids"],
                    "processedImageHashes": state["processed_image_hashes"],
                    "postsCount": state["posts_count"],
                    "entriesCount": state["entries_count"],
                    "updatedAt": now,
                },
                retry=_FAST_RETRY,
                timeout=10.0,
            )
        except Exception as exc:
            logger.warning("Could not sync meta/ingest_state: %s", exc)

        stats_doc: dict[str, Any] = {
            "postsCount": state["posts_count"],
            "entriesCount": state["entries_count"],
            "updatedAt": now,
        }
        if last_scan is not None:
            stats_doc["lastScan"] = last_scan
        try:
            self.meta.document("stats").set(stats_doc, merge=True, retry=_FAST_RETRY, timeout=10.0)
        except Exception as exc:
            logger.warning("Could not sync meta/stats: %s", exc)

    def _load_all_entries(self) -> list[dict[str, Any]]:
        now = time.monotonic()
        if (
            self._entries_cache is not None
            and self._search_tuples is not None
            and (now - self._entries_cache_ts) < self._cache_ttl_sec
        ):
            return self._entries_cache

        with self._entries_lock:
            now = time.monotonic()
            if (
                self._entries_cache is not None
                and self._search_tuples is not None
                and (now - self._entries_cache_ts) < self._cache_ttl_sec
            ):
                return self._entries_cache

            try:
                indexed = self._read_search_index()
                if indexed is not None:
                    self._set_entries_cache(indexed, ts=now)
                    return indexed
            except Exception as exc:
                if is_quota_error(exc):
                    if self._entries_cache is not None:
                        logger.warning("Firestore quota exceeded; serving stale entries cache")
                        return self._entries_cache
                    raise
                logger.warning("Failed reading meta/search_index; falling back to posts stream: %s", exc)

            self._ensure_posts_loaded_unlocked(now)
            entries = self._entries_cache or []
            self._sync_meta_from_posts_cache()
            self._write_search_index(entries)
            return entries

    def get_processed_post_ids(self) -> set[int]:
        return set(self.get_ingest_state()["processed_post_ids"])

    def get_processed_image_hashes(self) -> set[str]:
        return set(self.get_ingest_state()["processed_image_hashes"])

    def get_ingest_state(self) -> dict[str, Any]:
        now = time.monotonic()
        if self._posts_cache is not None and (now - self._posts_cache_ts) < self._cache_ttl_sec:
            return self._compute_ingest_state_from_posts(self._posts_cache)

        try:
            snap = self.meta.document("ingest_state").get(retry=_FAST_RETRY, timeout=10.0)
            if snap.exists:
                data = snap.to_dict() or {}
                if "processedPostIds" in data:
                    sorted_ids = sorted(int(pid) for pid in (data.get("processedPostIds") or []))
                    hashes = sorted({str(h) for h in (data.get("processedImageHashes") or []) if h})
                    return {
                        "processed_post_ids": sorted_ids,
                        "processed_image_hashes": hashes,
                        "highest_post_id": max(sorted_ids) if sorted_ids else None,
                        "lowest_post_id": min(sorted_ids) if sorted_ids else None,
                        "posts_count": int(data.get("postsCount", len(sorted_ids))),
                        "entries_count": int(data.get("entriesCount", 0)),
                    }
        except Exception as exc:
            if is_quota_error(exc):
                if self._posts_cache is not None:
                    logger.warning("Firestore quota exceeded; serving stale ingest_state from cache")
                    return self._compute_ingest_state_from_posts(self._posts_cache)
                raise
            logger.warning("Failed reading meta/ingest_state; falling back to posts stream: %s", exc)

        posts_map = self._ensure_posts_loaded()
        self._sync_meta_from_posts_cache()
        self._write_search_index(self._entries_cache or [])
        return self._compute_ingest_state_from_posts(posts_map)

    def upsert_post(
        self,
        post_id: int,
        source_name: str,
        source_url: str,
        posted_at: str | None,
        caption: str,
        context_caption: str,
        photo_count: int,
        doc_count: int,
        status: str,
    ) -> None:
        self.posts.document(str(post_id)).set(
            {
                "postId": int(post_id),
                "sourceName": source_name,
                "sourceUrl": source_url,
                "postedAt": posted_at,
                "caption": caption,
                "contextCaption": context_caption,
                "photoCount": int(photo_count),
                "docCount": int(doc_count),
                "status": status,
                "schemaVersion": 2,
                "scrapedAt": utc_now_iso(),
            },
            merge=True,
            retry=_FAST_RETRY,
            timeout=10.0,
        )
        self._invalidate_cache()
        self._delete_meta_docs()

    def save_post_bundle(
        self,
        post: dict[str, Any],
        images: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Persist a post and all of its images/entries in a single Firestore document write."""
        now = utc_now_iso()
        post_id = int(post["post_id"])
        source_name = post.get("source_name") or "feed"
        source_url = post.get("source_url") or ""
        posted_at = post.get("posted_at")
        status = post.get("status") or ("processed" if images else "no_media")

        images_meta: dict[str, dict[str, Any]] = {}
        image_hashes: set[str] = set()
        total_entries = 0
        doc_types_set: set[str] = set()
        list_dates_set: set[str] = set()

        for img in images:
            img_idx = int(img.get("image_index", 0))
            doc_type = img.get("doc_type") or "non_list"
            list_date = img.get("list_date")
            img_sha = img.get("image_sha256")
            raw_entries = img.get("entries") or []
            compact = [self._compact_entry(e, list_date=list_date, doc_type=doc_type) for e in raw_entries]

            images_meta[str(img_idx)] = {
                "imageUrl": img.get("image_url") or "",
                "messageUrl": img.get("message_url") or source_url,
                "imageSha256": img_sha,
                "docType": doc_type,
                "listDate": list_date,
                "rowCount": len(compact),
                "ocrEngine": img.get("ocr_engine") or "external",
                "processedAt": now,
                "entries": compact,
            }
            total_entries += len(compact)
            if doc_type and doc_type not in ("non_list", "duplicate_skipped"):
                doc_types_set.add(doc_type)
            if list_date:
                list_dates_set.add(list_date)
            for item in compact:
                if item.get("listDate"):
                    list_dates_set.add(item["listDate"])
            if img_sha:
                image_hashes.add(str(img_sha))

        doc_data = {
            "postId": post_id,
            "sourceName": source_name,
            "sourceUrl": source_url,
            "postedAt": posted_at,
            "caption": post.get("caption") or "",
            "contextCaption": post.get("context_caption") or "",
            "photoCount": int(post.get("photo_count", len(images))),
            "docCount": int(post.get("doc_count", 0)),
            "status": status,
            "schemaVersion": 2,
            "scrapedAt": now,
            "images": images_meta,
            "imageHashes": sorted(image_hashes),
            "entryCount": total_entries,
            "docTypes": sorted(doc_types_set),
            "listDates": sorted(list_dates_set),
        }
        self.posts.document(str(post_id)).set(doc_data, retry=_FAST_RETRY, timeout=10.0)
        new_entries = self._flatten_post_entries(str(post_id), doc_data)

        if self._posts_cache is not None:
            self._posts_cache[post_id] = doc_data
            self._posts_cache_ts = time.monotonic()
            rebuilt = self._rebuild_entries_cache(self._posts_cache)
            self._sync_meta_from_posts_cache()
            self._write_search_index(rebuilt)
        else:
            self._update_search_index_incrementally(post_id, new_entries)
            self._update_meta_incrementally(post_id, status, sorted(image_hashes), total_entries, now)

        self._stats_cache = None
        self._stats_cache_ts = 0.0
        return new_entries

    def _update_search_index_incrementally(
        self,
        post_id: int,
        new_entries: list[dict[str, Any]],
    ) -> None:
        try:
            base_entries = self._entries_cache
            if base_entries is None:
                base_entries = self._read_search_index()
            if base_entries is None:
                return
            merged = [e for e in base_entries if int(e["post_id"]) != post_id]
            merged.extend(new_entries)
            _sort_entries(merged)
            self._set_entries_cache(merged)
            self._write_search_index(merged)
        except Exception as exc:
            logger.warning("Could not incrementally update meta/search_index: %s", exc)

    def _update_meta_incrementally(
        self,
        post_id: int,
        status: str,
        image_hashes: list[str],
        entry_count: int,
        now: str,
    ) -> None:
        try:
            snap = self.meta.document("ingest_state").get(retry=_FAST_RETRY, timeout=10.0)
            if not snap.exists:
                return
            data = snap.to_dict() or {}
            processed_ids = {int(pid) for pid in (data.get("processedPostIds") or [])}
            known_hashes = {str(h) for h in (data.get("processedImageHashes") or []) if h}
            is_new = post_id not in processed_ids
            if status in _COMPLETED_STATUSES:
                processed_ids.add(post_id)
            for h in image_hashes:
                if h:
                    known_hashes.add(h)
            posts_count = int(data.get("postsCount", len(processed_ids))) + (
                1 if (is_new and status in _COMPLETED_STATUSES) else 0
            )
            entries_count = int(data.get("entriesCount", 0)) + (entry_count if is_new else 0)
            self.meta.document("ingest_state").set(
                {
                    "processedPostIds": sorted(processed_ids),
                    "processedImageHashes": sorted(known_hashes),
                    "postsCount": posts_count,
                    "entriesCount": entries_count,
                    "updatedAt": now,
                },
                retry=_FAST_RETRY,
                timeout=10.0,
            )
            if is_new:
                self.meta.document("stats").set(
                    {
                        "postsCount": posts_count,
                        "entriesCount": entries_count,
                        "updatedAt": now,
                    },
                    merge=True,
                    retry=_FAST_RETRY,
                    timeout=10.0,
                )
            else:
                self.meta.document("stats").delete(retry=_FAST_RETRY, timeout=10.0)
        except Exception as exc:
            logger.warning("Could not incrementally update meta docs: %s", exc)

    def delete_post(self, post_id: int) -> bool:
        """Delete a post, its notification logs, and update caches/meta docs."""
        pid = int(post_id)
        post_ref = self.posts.document(str(pid))
        snap = post_ref.get(retry=_FAST_RETRY, timeout=10.0)
        if not snap.exists:
            return False

        data = snap.to_dict() or {}
        status = str(data.get("status") or "")
        entry_count = int(data.get("entryCount", 0))
        removed_hashes = {str(h) for h in (data.get("imageHashes") or []) if h}

        post_ref.delete(retry=_FAST_RETRY, timeout=10.0)

        notif_docs = (
            self.notifications.where(filter=FieldFilter("postId", "==", pid))
            .stream(retry=_FAST_RETRY, timeout=10.0)
        )
        for notif_doc in notif_docs:
            notif_doc.reference.delete(retry=_FAST_RETRY, timeout=10.0)

        now = utc_now_iso()
        if self._posts_cache is not None:
            self._posts_cache.pop(pid, None)
            self._posts_cache_ts = time.monotonic()
            rebuilt = self._rebuild_entries_cache(self._posts_cache)
            self._sync_meta_from_posts_cache()
            self._write_search_index(rebuilt)
        else:
            try:
                base_entries = self._entries_cache
                if base_entries is None:
                    base_entries = self._read_search_index()
                if base_entries is not None:
                    filtered = [e for e in base_entries if int(e["post_id"]) != pid]
                    self._set_entries_cache(filtered)
                    self._write_search_index(filtered)
            except Exception as exc:
                logger.warning("Could not incrementally prune meta/search_index on delete: %s", exc)

            try:
                meta_snap = self.meta.document("ingest_state").get(retry=_FAST_RETRY, timeout=10.0)
                if meta_snap.exists:
                    meta_data = meta_snap.to_dict() or {}
                    processed_ids = {int(p) for p in (meta_data.get("processedPostIds") or [])}
                    known_hashes = {str(h) for h in (meta_data.get("processedImageHashes") or []) if h}
                    was_processed = pid in processed_ids
                    processed_ids.discard(pid)
                    known_hashes -= removed_hashes
                    posts_count = max(
                        0,
                        int(meta_data.get("postsCount", len(processed_ids)))
                        - (1 if (was_processed or status in _COMPLETED_STATUSES) else 0),
                    )
                    entries_count = max(0, int(meta_data.get("entriesCount", 0)) - entry_count)
                    self.meta.document("ingest_state").set(
                        {
                            "processedPostIds": sorted(processed_ids),
                            "processedImageHashes": sorted(known_hashes),
                            "postsCount": posts_count,
                            "entriesCount": entries_count,
                            "updatedAt": now,
                        },
                        retry=_FAST_RETRY,
                        timeout=10.0,
                    )
                    self.meta.document("stats").set(
                        {
                            "postsCount": posts_count,
                            "entriesCount": entries_count,
                            "updatedAt": now,
                        },
                        merge=True,
                        retry=_FAST_RETRY,
                        timeout=10.0,
                    )
                else:
                    self.meta.document("stats").delete(retry=_FAST_RETRY, timeout=10.0)
            except Exception as exc:
                logger.warning("Could not incrementally update meta docs on delete: %s", exc)

        self._stats_cache = None
        self._stats_cache_ts = 0.0
        return True

    def replace_post_image_entries(
        self,
        post_id: int,
        image_index: int,
        image_url: str,
        doc_type: str,
        list_date: str | None,
        ocr_engine: str,
        entries: list[dict[str, Any]],
        image_sha256: str | None = None,
        message_url: str | None = None,
    ) -> list[dict[str, Any]]:
        now = utc_now_iso()
        post_ref = self.posts.document(str(post_id))
        post_snap = post_ref.get(retry=_FAST_RETRY, timeout=10.0)
        post_data = post_snap.to_dict() if post_snap.exists else {}
        source_url = post_data.get("sourceUrl", "")

        compact = [self._compact_entry(e, list_date=list_date, doc_type=doc_type) for e in entries]
        images_meta = dict(post_data.get("images") or {})
        images_meta[str(image_index)] = {
            "imageUrl": image_url,
            "messageUrl": message_url or source_url,
            "imageSha256": image_sha256,
            "docType": doc_type,
            "listDate": list_date,
            "rowCount": len(compact),
            "ocrEngine": ocr_engine,
            "processedAt": now,
            "entries": compact,
        }

        total_entries = sum(int(v.get("rowCount", 0)) for v in images_meta.values())
        doc_types = sorted({
            v["docType"]
            for v in images_meta.values()
            if v.get("docType") and v["docType"] not in ("non_list", "duplicate_skipped")
        })
        list_dates_set: set[str] = set()
        image_hashes: set[str] = set()
        for v in images_meta.values():
            if v.get("listDate"):
                list_dates_set.add(v["listDate"])
            for item in v.get("entries") or []:
                if item.get("listDate"):
                    list_dates_set.add(item["listDate"])
            if v.get("imageSha256"):
                image_hashes.add(str(v["imageSha256"]))

        updated_fields = {
            "schemaVersion": 2,
            "images": images_meta,
            "imageHashes": sorted(image_hashes),
            "entryCount": total_entries,
            "docTypes": doc_types,
            "listDates": sorted(list_dates_set),
        }
        post_ref.set(updated_fields, merge=True, retry=_FAST_RETRY, timeout=10.0)
        self._invalidate_cache()
        self._delete_meta_docs()

        merged = dict(post_data)
        merged["postId"] = int(post_id)
        merged["images"] = {str(image_index): images_meta[str(image_index)]}
        return self._flatten_post_entries(str(post_id), merged)

    @staticmethod
    def _post_to_dict(doc_id: str, data: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": int(data.get("postId", doc_id)),
            "source_name": data.get("sourceName", ""),
            "source_url": data.get("sourceUrl", ""),
            "posted_at": data.get("postedAt"),
            "caption": data.get("caption", ""),
            "context_caption": data.get("contextCaption", ""),
            "photo_count": int(data.get("photoCount", 0)),
            "doc_count": int(data.get("docCount", 0)),
            "status": data.get("status", "pending"),
            "scraped_at": data.get("scrapedAt"),
            "entry_count": int(data.get("entryCount", 0)),
            "doc_types": list(data.get("docTypes") or []),
            "list_dates": list(data.get("listDates") or []),
        }

    @staticmethod
    def _sub_to_dict(doc_id: str, data: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": doc_id,
            "name": data.get("name", ""),
            "normalized_name": data.get("normalizedName", ""),
            "masked_identifier": data.get("maskedIdentifier"),
            "notify_channel": data.get("notifyChannel", "bot_dm"),
            "email": data.get("email", ""),
            "bot_chat_id": data.get("botChatId"),
            "bot_username": data.get("botUsername"),
            "bot_link_token": data.get("botLinkToken"),
            "notify_once": 1 if data.get("notifyOnce", True) else 0,
            "status": data.get("status", "active"),
            "unsubscribe_token": data.get("unsubscribeToken", ""),
            "created_at": data.get("createdAt"),
            "matched_at": data.get("matchedAt"),
        }

    def list_recent_posts(self, limit: int = 20) -> list[dict[str, Any]]:
        if self._posts_cache is not None:
            ordered = sorted(self._posts_cache.items(), key=lambda kv: -kv[0])[:limit]
            return [self._post_to_dict(str(pid), data) for pid, data in ordered]
        query = (
            self.posts.select(_POST_SUMMARY_FIELDS)
            .order_by("postId", direction=firestore.Query.DESCENDING)
            .limit(limit)
        )
        return [
            self._post_to_dict(doc.id, doc.to_dict() or {})
            for doc in query.stream(retry=_FAST_RETRY, timeout=10.0)
        ]

    def list_entries(self, limit: int = 50000) -> list[dict[str, Any]]:
        return self._load_all_entries()[:limit]

    def search_entries(
        self,
        query: str = "",
        masked_identifier: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        self._load_all_entries()
        tuples = self._search_tuples or []
        target_id = masked_identifier.upper().strip() if masked_identifier else None
        q_norm = " ".join((query or "").upper().split())
        q_compact = q_norm.replace(" ", "")
        q_tokens = [tok for tok in q_norm.split(" ") if tok]

        results: list[dict[str, Any]] = []
        for name_norm, name_compact, masked_upper, entry in tuples:
            if target_id and masked_upper != target_id:
                continue
            if (
                q_norm
                and q_norm not in name_norm
                and q_compact not in name_compact
                and not (len(q_tokens) >= 2 and all(tok in name_compact for tok in q_tokens))
            ):
                continue
            results.append(entry)
            if len(results) >= limit:
                break
        return results

    # ── Subscriptions & Notifications ───────────────────────────────────────

    def _bump_subscription_counters(self, active_delta: int = 0, matched_delta: int = 0) -> None:
        self._stats_cache = None
        self._stats_cache_ts = 0.0
        updates: dict[str, Any] = {}
        if active_delta:
            updates["activeSubscriptions"] = firestore.Increment(active_delta)
        if matched_delta:
            updates["matchedSubscriptions"] = firestore.Increment(matched_delta)
        if not updates:
            return
        try:
            self.meta.document("stats").set(updates, merge=True, retry=_FAST_RETRY, timeout=10.0)
        except Exception as exc:
            logger.warning("Could not bump meta/stats subscription counters: %s", exc)

    def create_subscription(
        self,
        name: str,
        normalized_name: str,
        masked_identifier: str | None,
        email: str = "",
        notify_channel: str = "bot_dm",
        bot_chat_id: str | None = None,
        bot_username: str | None = None,
        notify_once: bool = True,
    ) -> dict[str, Any]:
        sub_id = secrets.token_urlsafe(12)
        unsub_token = secrets.token_urlsafe(24)
        link_token = generate_bot_link_token()
        now = utc_now_iso()
        initial_status = "pending_link" if (notify_channel == "bot_dm" and bot_chat_id is None) else "active"
        data = {
            "name": name.strip(),
            "normalizedName": normalized_name,
            "maskedIdentifier": masked_identifier,
            "notifyChannel": notify_channel,
            "email": (email or "").strip().lower(),
            "botChatId": str(bot_chat_id) if bot_chat_id is not None else None,
            "botUsername": bot_username or None,
            "botLinkToken": link_token,
            "notifyOnce": bool(notify_once),
            "status": initial_status,
            "unsubscribeToken": unsub_token,
            "createdAt": now,
            "matchedAt": None,
        }
        if initial_status == "pending_link":
            data["expiresAt"] = datetime.now(UTC) + timedelta(hours=48)
        self.subscriptions.document(sub_id).set(data, retry=_FAST_RETRY, timeout=10.0)
        if initial_status == "active":
            self._bump_subscription_counters(active_delta=1)
        return self._sub_to_dict(sub_id, data)

    def link_bot_chat(
        self,
        link_token: str,
        chat_id: str,
        bot_username: str | None = None,
    ) -> dict[str, Any] | None:
        code = (link_token or "").strip().upper()
        if not code:
            return None
        matches = list(
            self.subscriptions.where(filter=FieldFilter("botLinkToken", "==", code))
            .limit(1)
            .stream(retry=_FAST_RETRY, timeout=10.0)
        )
        if not matches:
            return None
        snap = matches[0]
        data = snap.to_dict() or {}
        if data.get("status") == "unsubscribed":
            return None
        was_pending = data.get("status") == "pending_link"
        updates: dict[str, Any] = {"botChatId": str(chat_id), "notifyChannel": "bot_dm"}
        if bot_username:
            updates["botUsername"] = bot_username
        if was_pending:
            updates["status"] = "active"
            updates["expiresAt"] = firestore.DELETE_FIELD
        snap.reference.update(updates, retry=_FAST_RETRY, timeout=10.0)
        data["botChatId"] = str(chat_id)
        data["notifyChannel"] = "bot_dm"
        if bot_username:
            data["botUsername"] = bot_username
        if was_pending:
            data["status"] = "active"
            data.pop("expiresAt", None)
            self._bump_subscription_counters(active_delta=1)
        return self._sub_to_dict(snap.id, data)

    def list_subscriptions_by_chat_id(self, chat_id: str) -> list[dict[str, Any]]:
        query = self.subscriptions.where(filter=FieldFilter("botChatId", "==", str(chat_id)))
        return [
            self._sub_to_dict(d.id, d.to_dict() or {})
            for d in query.stream(retry=_FAST_RETRY, timeout=10.0)
            if (d.to_dict() or {}).get("status") == "active"
        ]

    def unsubscribe_by_chat_id(self, chat_id: str) -> int:
        query = self.subscriptions.where(filter=FieldFilter("botChatId", "==", str(chat_id)))
        count = 0
        for snap in query.stream(retry=_FAST_RETRY, timeout=10.0):
            if (snap.to_dict() or {}).get("status") == "active":
                count += 1
            snap.reference.delete(retry=_FAST_RETRY, timeout=10.0)
        if count:
            self._bump_subscription_counters(active_delta=-count)
        return count

    def _cache_bot_session(self, key: str, value: dict[str, Any] | None) -> None:
        if value is None:
            self._bot_sessions_cache.pop(key, None)
            return
        if key not in self._bot_sessions_cache and len(self._bot_sessions_cache) >= _BOT_SESSION_CACHE_MAX:
            oldest_key = next(iter(self._bot_sessions_cache))
            self._bot_sessions_cache.pop(oldest_key, None)
        self._bot_sessions_cache[key] = {**value, "_expires_mono": time.monotonic() + _BOT_SESSION_TTL_SECONDS}

    def get_bot_session(self, chat_id: str) -> dict[str, Any] | None:
        key = str(chat_id)
        cached = self._bot_sessions_cache.get(key)
        if not cached:
            return None
        expires = float(cached.get("_expires_mono") or 0.0)
        if time.monotonic() >= expires:
            self._bot_sessions_cache.pop(key, None)
            return None
        return {
            "chat_id": cached.get("chat_id", key),
            "state": cached.get("state"),
            "pending_name": cached.get("pending_name"),
            "updated_at": cached.get("updated_at"),
        }

    def set_bot_session(self, chat_id: str, state: str, pending_name: str | None = None) -> None:
        key = str(chat_id)
        session = {
            "chat_id": key,
            "state": state,
            "pending_name": pending_name,
            "updated_at": utc_now_iso(),
        }
        self._cache_bot_session(key, session)

    def clear_bot_session(self, chat_id: str) -> None:
        self._bot_sessions_cache.pop(str(chat_id), None)

    def list_active_subscriptions(self) -> list[dict[str, Any]]:
        query = self.subscriptions.where(filter=FieldFilter("status", "==", "active"))
        return [
            self._sub_to_dict(d.id, d.to_dict() or {})
            for d in query.stream(retry=_FAST_RETRY, timeout=10.0)
        ]

    def mark_subscription_matched(self, subscription_id: int | str) -> None:
        self.subscriptions.document(str(subscription_id)).update(
            {
                "status": "matched",
                "matchedAt": utc_now_iso(),
                "expiresAt": datetime.now(UTC) + timedelta(days=30),
            },
            retry=_FAST_RETRY,
            timeout=10.0,
        )
        self._bump_subscription_counters(active_delta=-1, matched_delta=1)

    def get_subscription_by_unsubscribe_token(self, token: str) -> dict[str, Any] | None:
        matches = list(
            self.subscriptions.where(filter=FieldFilter("unsubscribeToken", "==", token))
            .limit(1)
            .stream(retry=_FAST_RETRY, timeout=10.0)
        )
        if not matches:
            return None
        snap = matches[0]
        return self._sub_to_dict(snap.id, snap.to_dict() or {})

    def unsubscribe_by_token(self, token: str) -> dict[str, Any] | None:
        matches = list(
            self.subscriptions.where(filter=FieldFilter("unsubscribeToken", "==", token))
            .limit(1)
            .stream(retry=_FAST_RETRY, timeout=10.0)
        )
        if not matches:
            return None
        snap = matches[0]
        data = snap.to_dict() or {}
        was_active = data.get("status") == "active"
        snap.reference.delete(retry=_FAST_RETRY, timeout=10.0)
        data["status"] = "unsubscribed"
        if was_active:
            self._bump_subscription_counters(active_delta=-1)
        return self._sub_to_dict(snap.id, data)

    def _notif_doc_id(self, subscription_id: int | str, post_id: int, entry_id: int | str) -> str:
        safe_entry = str(entry_id).replace("/", "_")
        return f"{subscription_id}_{post_id}_{safe_entry}"

    def has_notification(self, subscription_id: int | str, post_id: int, entry_id: int | str) -> bool:
        return (
            self.notifications.document(self._notif_doc_id(subscription_id, post_id, entry_id))
            .get(retry=_FAST_RETRY, timeout=10.0)
            .exists
        )

    def record_notification(
        self,
        subscription_id: int | str,
        entry_id: int | str,
        post_id: int,
        status: str,
        error_message: str | None = None,
    ) -> None:
        doc_id = self._notif_doc_id(subscription_id, post_id, entry_id)
        self.notifications.document(doc_id).set(
            {
                "subscriptionId": str(subscription_id),
                "entryId": str(entry_id),
                "postId": int(post_id),
                "status": status,
                "errorMessage": error_message,
                "sentAt": utc_now_iso(),
            },
            retry=_FAST_RETRY,
            timeout=10.0,
        )

    # ── Scan Runs & Stats ───────────────────────────────────────────────────

    def start_scan_run(self) -> str:
        started_at = utc_now_iso()
        run_id = f"{started_at.replace(':', '').replace('-', '')}_{secrets.token_hex(3)}"
        self._active_run_starts[run_id] = started_at
        self.scan_runs.document(run_id).set(
            {
                "runId": run_id,
                "startedAt": started_at,
                "finishedAt": None,
                "status": "running",
                "postsChecked": 0,
                "imagesProcessed": 0,
                "entriesExtracted": 0,
                "matchesFound": 0,
                "errorMessage": None,
            },
            retry=_FAST_RETRY,
            timeout=10.0,
        )
        return run_id

    def finish_scan_run(
        self,
        run_id: int | str,
        status: str,
        posts_checked: int,
        images_processed: int,
        entries_extracted: int,
        matches_found: int,
        error_message: str | None = None,
    ) -> None:
        run_key = str(run_id)
        finished_at = utc_now_iso()
        started_at = self._active_run_starts.pop(run_key, finished_at)
        self.scan_runs.document(run_key).set(
            {
                "finishedAt": finished_at,
                "status": status,
                "postsChecked": int(posts_checked),
                "imagesProcessed": int(images_processed),
                "entriesExtracted": int(entries_extracted),
                "matchesFound": int(matches_found),
                "errorMessage": error_message,
            },
            merge=True,
            retry=_FAST_RETRY,
            timeout=10.0,
        )
        last_scan = {
            "id": run_key,
            "started_at": started_at,
            "finished_at": finished_at,
            "status": status,
            "posts_checked": int(posts_checked),
            "images_processed": int(images_processed),
            "entries_extracted": int(entries_extracted),
            "matches_found": int(matches_found),
            "error_message": error_message,
        }
        try:
            self.meta.document("stats").set(
                {"lastScan": last_scan, "updatedAt": finished_at},
                merge=True,
                retry=_FAST_RETRY,
                timeout=10.0,
            )
        except Exception as exc:
            logger.warning("Could not update meta/stats lastScan: %s", exc)
        self._stats_cache = None
        self._stats_cache_ts = 0.0

    def get_stats(self) -> dict[str, Any]:
        now = time.monotonic()
        if self._stats_cache is not None and (now - self._stats_cache_ts) < self._stats_ttl_sec:
            return dict(self._stats_cache)

        with self._stats_lock:
            now = time.monotonic()
            if self._stats_cache is not None and (now - self._stats_cache_ts) < self._stats_ttl_sec:
                return dict(self._stats_cache)
            return self._get_stats_unlocked(now)

    def _get_stats_unlocked(self, now: float) -> dict[str, Any]:
        try:
            posts_count: int | None = None
            entries_count: int | None = None
            active_subs: int | None = None
            matched_subs: int | None = None
            last_scan: dict[str, Any] | None = None

            meta_snap = self.meta.document("stats").get(retry=_FAST_RETRY, timeout=10.0)
            if meta_snap.exists:
                meta_data = meta_snap.to_dict() or {}
                if "postsCount" in meta_data and "entriesCount" in meta_data:
                    posts_count = int(meta_data["postsCount"])
                    entries_count = int(meta_data["entriesCount"])
                if "activeSubscriptions" in meta_data and "matchedSubscriptions" in meta_data:
                    active_subs = int(meta_data["activeSubscriptions"])
                    matched_subs = int(meta_data["matchedSubscriptions"])
                if "lastScan" in meta_data and isinstance(meta_data["lastScan"], dict):
                    last_scan = meta_data["lastScan"]

            if posts_count is None or entries_count is None:
                posts_map = self._ensure_posts_loaded()
                state = self._compute_ingest_state_from_posts(posts_map)
                posts_count = state["posts_count"]
                entries_count = state["entries_count"]
                if last_scan is None:
                    last_docs = list(
                        self.scan_runs.order_by("startedAt", direction=firestore.Query.DESCENDING)
                        .limit(1)
                        .stream(retry=_FAST_RETRY, timeout=10.0)
                    )
                    if last_docs:
                        d = last_docs[0].to_dict() or {}
                        last_scan = {
                            "id": last_docs[0].id,
                            "started_at": d.get("startedAt"),
                            "finished_at": d.get("finishedAt"),
                            "status": d.get("status"),
                            "posts_checked": int(d.get("postsChecked", 0)),
                            "images_processed": int(d.get("imagesProcessed", 0)),
                            "entries_extracted": int(d.get("entriesExtracted", 0)),
                            "matches_found": int(d.get("matchesFound", 0)),
                            "error_message": d.get("errorMessage"),
                        }
                self._sync_meta_from_posts_cache(last_scan=last_scan)
                self._write_search_index(self._entries_cache or [])

            if active_subs is None or matched_subs is None:
                active_subs = int(
                    self.subscriptions.where(filter=FieldFilter("status", "==", "active"))
                    .count()
                    .get(retry=_FAST_RETRY, timeout=10.0)[0][0]
                    .value
                )
                matched_subs = int(
                    self.subscriptions.where(filter=FieldFilter("status", "==", "matched"))
                    .count()
                    .get(retry=_FAST_RETRY, timeout=10.0)[0][0]
                    .value
                )
                try:
                    self.meta.document("stats").set(
                        {
                            "activeSubscriptions": active_subs,
                            "matchedSubscriptions": matched_subs,
                            "updatedAt": utc_now_iso(),
                        },
                        merge=True,
                        retry=_FAST_RETRY,
                        timeout=10.0,
                    )
                except Exception as exc:
                    logger.warning("Could not persist subscription counts to meta/stats: %s", exc)

            active_subs = max(0, active_subs)
            matched_subs = max(0, matched_subs)
            result = {
                "posts_count": posts_count,
                "entries_count": entries_count,
                "active_subscriptions": active_subs,
                "matched_subscriptions": matched_subs,
                "last_scan": last_scan,
            }
            self._stats_cache = result
            self._stats_cache_ts = now
            return dict(result)
        except Exception as exc:
            if is_quota_error(exc) and self._stats_cache is not None:
                logger.warning("Firestore quota exceeded; serving stale stats cache")
                return dict(self._stats_cache)
            raise
