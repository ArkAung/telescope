"""Server-side Google Cloud Firestore storage backend matching Database's interface.

Entries are embedded inside each ``posts/{postId}`` document (schemaVersion=2) so a
full post ingest takes 1 write and a cold search load reads only ~100 post documents.
"""

from __future__ import annotations

import secrets
import time
from typing import Any

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from app.utils import generate_bot_link_token, matches_search_query, utc_now_iso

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


class FirestoreDatabase:
    def __init__(self, project_id: str | None = None, database_id: str = "telescope-db") -> None:
        self.client = firestore.Client(project=project_id or None, database=database_id)
        self.posts = self.client.collection("posts")
        self.entries = self.client.collection("entries")
        self.subscriptions = self.client.collection("subscriptions")
        self.notifications = self.client.collection("notifications")
        self.scan_runs = self.client.collection("scan_runs")
        self.bot_sessions = self.client.collection("bot_sessions")
        self._entries_cache: list[dict[str, Any]] | None = None
        self._entries_cache_ts: float = 0.0
        self._cache_ttl_sec: float = 300.0

    def _invalidate_cache(self) -> None:
        self._entries_cache = None
        self._entries_cache_ts = 0.0

    # ── Posts & Images (embedded schemaVersion=2) ───────────────────────────

    @staticmethod
    def _compact_entry(e: dict[str, Any], list_date: str | None, doc_type: str) -> dict[str, Any]:
        return {
            "rowNumber": e.get("row_number"),
            "rawName": e["raw_name"],
            "normalizedName": e["normalized_name"],
            "rawIdentifier": e.get("raw_identifier"),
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
                    "raw_identifier": item.get("rawIdentifier"),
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

    def _load_all_entries(self) -> list[dict[str, Any]]:
        now = time.monotonic()
        if self._entries_cache is not None and (now - self._entries_cache_ts) < self._cache_ttl_sec:
            return self._entries_cache

        all_entries: list[dict[str, Any]] = []
        for snap in self.posts.stream():
            all_entries.extend(self._flatten_post_entries(snap.id, snap.to_dict() or {}))

        all_entries.sort(
            key=lambda r: (
                -r["post_id"],
                r["image_index"],
                r["row_number"] if r["row_number"] is not None else 9999,
            )
        )
        self._entries_cache = all_entries
        self._entries_cache_ts = now
        return all_entries

    def get_processed_post_ids(self) -> set[int]:
        ids: set[int] = set()
        for doc in self.posts.select(["postId", "status", "schemaVersion"]).stream():
            data = doc.to_dict() or {}
            if data.get("status") in ("processed", "skipped_docs_only", "no_media") and int(
                data.get("schemaVersion", 1)
            ) >= 2:
                ids.add(int(data.get("postId", doc.id)))
        return ids

    def get_processed_image_hashes(self) -> set[str]:
        hashes: set[str] = set()
        for doc in self.posts.select(["imageHashes"]).stream():
            data = doc.to_dict() or {}
            for h in data.get("imageHashes") or []:
                if h:
                    hashes.add(str(h))
        return hashes

    def get_ingest_state(self) -> dict[str, Any]:
        processed_ids: set[int] = set()
        all_post_ids: list[int] = []
        image_hashes: set[str] = set()
        entries_count = 0

        for doc in self.posts.select(["postId", "status", "schemaVersion", "imageHashes", "entryCount"]).stream():
            data = doc.to_dict() or {}
            pid = int(data.get("postId", doc.id))
            all_post_ids.append(pid)
            entries_count += int(data.get("entryCount", 0))
            if data.get("status") in ("processed", "skipped_docs_only", "no_media") and int(
                data.get("schemaVersion", 1)
            ) >= 2:
                processed_ids.add(pid)
            for h in data.get("imageHashes") or []:
                if h:
                    image_hashes.add(str(h))

        sorted_ids = sorted(processed_ids)
        return {
            "processed_post_ids": sorted_ids,
            "processed_image_hashes": sorted(image_hashes),
            "highest_post_id": max(sorted_ids) if sorted_ids else None,
            "lowest_post_id": min(sorted_ids) if sorted_ids else None,
            "posts_count": len(all_post_ids),
            "entries_count": entries_count,
        }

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
        )
        self._invalidate_cache()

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
        self.posts.document(str(post_id)).set(doc_data)
        self._invalidate_cache()
        return self._flatten_post_entries(str(post_id), doc_data)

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
        post_snap = post_ref.get()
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
        post_ref.set(updated_fields, merge=True)
        self._invalidate_cache()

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
            "bot_link_token": data.get("botLinkToken"),
            "notify_once": 1 if data.get("notifyOnce", True) else 0,
            "status": data.get("status", "active"),
            "unsubscribe_token": data.get("unsubscribeToken", ""),
            "created_at": data.get("createdAt"),
            "matched_at": data.get("matchedAt"),
        }

    def list_recent_posts(self, limit: int = 20) -> list[dict[str, Any]]:
        query = (
            self.posts.select(_POST_SUMMARY_FIELDS)
            .order_by("postId", direction=firestore.Query.DESCENDING)
            .limit(limit)
        )
        return [self._post_to_dict(doc.id, doc.to_dict() or {}) for doc in query.stream()]

    def list_entries(self, limit: int = 50000) -> list[dict[str, Any]]:
        return self._load_all_entries()[:limit]

    def search_entries(
        self,
        query: str = "",
        masked_identifier: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        candidates = self._load_all_entries()
        if masked_identifier:
            target = masked_identifier.upper().strip()
            candidates = [c for c in candidates if (c.get("masked_identifier") or "").upper() == target]
        if query:
            candidates = [c for c in candidates if matches_search_query(query, c.get("normalized_name", ""))]
        return candidates[:limit]

    # ── Subscriptions & Notifications ───────────────────────────────────────

    def create_subscription(
        self,
        name: str,
        normalized_name: str,
        masked_identifier: str | None,
        email: str = "",
        notify_channel: str = "bot_dm",
        bot_chat_id: str | None = None,
        notify_once: bool = True,
    ) -> dict[str, Any]:
        sub_id = secrets.token_urlsafe(12)
        unsub_token = secrets.token_urlsafe(24)
        link_token = generate_bot_link_token()
        now = utc_now_iso()
        data = {
            "name": name.strip(),
            "normalizedName": normalized_name,
            "maskedIdentifier": masked_identifier,
            "notifyChannel": notify_channel,
            "email": (email or "").strip().lower(),
            "botChatId": str(bot_chat_id) if bot_chat_id is not None else None,
            "botLinkToken": link_token,
            "notifyOnce": bool(notify_once),
            "status": "active",
            "unsubscribeToken": unsub_token,
            "createdAt": now,
            "matchedAt": None,
        }
        self.subscriptions.document(sub_id).set(data)
        return self._sub_to_dict(sub_id, data)

    def link_bot_chat(self, link_token: str, chat_id: str) -> dict[str, Any] | None:
        code = (link_token or "").strip().upper()
        if not code:
            return None
        matches = list(self.subscriptions.where(filter=FieldFilter("botLinkToken", "==", code)).limit(1).stream())
        if not matches:
            return None
        snap = matches[0]
        data = snap.to_dict() or {}
        if data.get("status") == "unsubscribed":
            return None
        snap.reference.update({"botChatId": str(chat_id), "notifyChannel": "bot_dm"})
        data["botChatId"] = str(chat_id)
        data["notifyChannel"] = "bot_dm"
        return self._sub_to_dict(snap.id, data)

    def list_subscriptions_by_chat_id(self, chat_id: str) -> list[dict[str, Any]]:
        query = self.subscriptions.where(filter=FieldFilter("botChatId", "==", str(chat_id)))
        return [
            self._sub_to_dict(d.id, d.to_dict() or {})
            for d in query.stream()
            if (d.to_dict() or {}).get("status") == "active"
        ]

    def unsubscribe_by_chat_id(self, chat_id: str) -> int:
        query = self.subscriptions.where(filter=FieldFilter("botChatId", "==", str(chat_id)))
        count = 0
        for snap in query.stream():
            if (snap.to_dict() or {}).get("status") != "active":
                continue
            snap.reference.update({"status": "unsubscribed"})
            count += 1
        return count

    def get_bot_session(self, chat_id: str) -> dict[str, Any] | None:
        snap = self.bot_sessions.document(str(chat_id)).get()
        if not snap.exists:
            return None
        data = snap.to_dict() or {}
        return {
            "chat_id": str(chat_id),
            "state": data.get("state"),
            "pending_name": data.get("pendingName"),
            "updated_at": data.get("updatedAt"),
        }

    def set_bot_session(self, chat_id: str, state: str, pending_name: str | None = None) -> None:
        self.bot_sessions.document(str(chat_id)).set(
            {
                "chatId": str(chat_id),
                "state": state,
                "pendingName": pending_name,
                "updatedAt": utc_now_iso(),
            }
        )

    def clear_bot_session(self, chat_id: str) -> None:
        self.bot_sessions.document(str(chat_id)).delete()

    def list_active_subscriptions(self) -> list[dict[str, Any]]:
        query = self.subscriptions.where(filter=FieldFilter("status", "==", "active"))
        return [self._sub_to_dict(d.id, d.to_dict() or {}) for d in query.stream()]

    def mark_subscription_matched(self, subscription_id: int | str) -> None:
        self.subscriptions.document(str(subscription_id)).update(
            {"status": "matched", "matchedAt": utc_now_iso()}
        )

    def unsubscribe_by_token(self, token: str) -> dict[str, Any] | None:
        matches = list(self.subscriptions.where(filter=FieldFilter("unsubscribeToken", "==", token)).limit(1).stream())
        if not matches:
            return None
        snap = matches[0]
        snap.reference.update({"status": "unsubscribed"})
        data = snap.to_dict() or {}
        data["status"] = "unsubscribed"
        return self._sub_to_dict(snap.id, data)

    def _notif_doc_id(self, subscription_id: int | str, post_id: int, entry_id: int | str) -> str:
        safe_entry = str(entry_id).replace("/", "_")
        return f"{subscription_id}_{post_id}_{safe_entry}"

    def has_notification(self, subscription_id: int | str, post_id: int, entry_id: int | str) -> bool:
        return self.notifications.document(self._notif_doc_id(subscription_id, post_id, entry_id)).get().exists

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
            }
        )

    # ── Scan Runs & Stats ───────────────────────────────────────────────────

    def start_scan_run(self) -> str:
        run_id = f"{utc_now_iso().replace(':', '').replace('-', '')}_{secrets.token_hex(3)}"
        self.scan_runs.document(run_id).set(
            {
                "runId": run_id,
                "startedAt": utc_now_iso(),
                "finishedAt": None,
                "status": "running",
                "postsChecked": 0,
                "imagesProcessed": 0,
                "entriesExtracted": 0,
                "matchesFound": 0,
                "errorMessage": None,
            }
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
        self.scan_runs.document(str(run_id)).set(
            {
                "finishedAt": utc_now_iso(),
                "status": status,
                "postsChecked": int(posts_checked),
                "imagesProcessed": int(images_processed),
                "entriesExtracted": int(entries_extracted),
                "matchesFound": int(matches_found),
                "errorMessage": error_message,
            },
            merge=True,
        )

    def get_stats(self) -> dict[str, Any]:
        posts_count = 0
        entries_count = 0
        for snap in self.posts.select(["entryCount"]).stream():
            posts_count += 1
            entries_count += int((snap.to_dict() or {}).get("entryCount", 0))

        active_subs = int(
            self.subscriptions.where(filter=FieldFilter("status", "==", "active")).count().get()[0][0].value
        )
        matched_subs = int(
            self.subscriptions.where(filter=FieldFilter("status", "==", "matched")).count().get()[0][0].value
        )
        last_docs = list(
            self.scan_runs.order_by("startedAt", direction=firestore.Query.DESCENDING).limit(1).stream()
        )
        last_scan = None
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
        return {
            "posts_count": posts_count,
            "entries_count": entries_count,
            "active_subscriptions": active_subs,
            "matched_subscriptions": matched_subs,
            "last_scan": last_scan,
        }
