"""Server-side Google Cloud Firestore storage backend matching Database's interface."""

from __future__ import annotations

import secrets
from typing import Any

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from app.utils import generate_bot_link_token, utc_now_iso


class FirestoreDatabase:
    def __init__(self, project_id: str | None = None, database_id: str = "telescope-db") -> None:
        self.client = firestore.Client(project=project_id or None, database=database_id)
        self.posts = self.client.collection("posts")
        self.entries = self.client.collection("entries")
        self.subscriptions = self.client.collection("subscriptions")
        self.notifications = self.client.collection("notifications")
        self.scan_runs = self.client.collection("scan_runs")

    # ── Posts & Images ──────────────────────────────────────────────────────

    def get_processed_post_ids(self) -> set[int]:
        ids: set[int] = set()
        for doc in self.posts.select(["postId", "status"]).stream():
            data = doc.to_dict() or {}
            if data.get("status") in ("processed", "skipped_docs_only", "no_media"):
                ids.add(int(data.get("postId", doc.id)))
        return ids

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
                "scrapedAt": utc_now_iso(),
            },
            merge=True,
        )

    def replace_post_image_entries(
        self,
        post_id: int,
        image_index: int,
        image_url: str,
        doc_type: str,
        list_date: str | None,
        ocr_engine: str,
        entries: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        now = utc_now_iso()
        post_ref = self.posts.document(str(post_id))
        post_snap = post_ref.get()
        post_data = post_snap.to_dict() if post_snap.exists else {}
        source_name = post_data.get("sourceName", "")
        source_url = post_data.get("sourceUrl", "")
        posted_at = post_data.get("postedAt")

        # Delete previous entries for this (post_id, image_index)
        # Query by single field to avoid requiring a composite index.
        existing_query = self.entries.where(filter=FieldFilter("postId", "==", int(post_id)))
        batch = self.client.batch()
        ops = 0
        for snap in existing_query.stream():
            if int((snap.to_dict() or {}).get("imageIndex", -1)) != int(image_index):
                continue
            batch.delete(snap.reference)
            ops += 1
            if ops >= 400:
                batch.commit()
                batch = self.client.batch()
                ops = 0
        if ops > 0:
            batch.commit()

        # Batch-write new entries
        stored: list[dict[str, Any]] = []
        batch = self.client.batch()
        ops = 0
        for idx, e in enumerate(entries):
            doc_id = f"{post_id}_{image_index}_{idx}"
            entry_doc = {
                "postId": int(post_id),
                "imageIndex": int(image_index),
                "rowNumber": e.get("row_number"),
                "rawName": e["raw_name"],
                "normalizedName": e["normalized_name"],
                "rawIdentifier": e.get("raw_identifier"),
                "maskedIdentifier": e.get("masked_identifier"),
                "fromCategory": e.get("from_category"),
                "toCategory": e.get("to_category"),
                "listDate": e.get("list_date") or list_date,
                "listType": e.get("list_type") or doc_type,
                "sourceName": source_name,
                "sourceUrl": source_url,
                "imageUrl": image_url,
                "postedAt": posted_at,
                "confidence": float(e.get("confidence", 0.0)),
                "createdAt": now,
            }
            batch.set(self.entries.document(doc_id), entry_doc)
            ops += 1
            if ops >= 400:
                batch.commit()
                batch = self.client.batch()
                ops = 0

            row = dict(e)
            row["id"] = doc_id
            row["post_id"] = int(post_id)
            row["image_index"] = int(image_index)
            row["source_name"] = source_name
            row["source_url"] = source_url
            row["image_url"] = image_url
            row["posted_at"] = posted_at
            stored.append(row)
        if ops > 0:
            batch.commit()

        # Update summary fields on parent post document for fast list_recent_posts queries
        images_meta = dict(post_data.get("images") or {})
        images_meta[str(image_index)] = {
            "imageUrl": image_url,
            "docType": doc_type,
            "listDate": list_date,
            "rowCount": len(entries),
            "ocrEngine": ocr_engine,
            "processedAt": now,
        }
        total_entries = sum(int(v.get("rowCount", 0)) for v in images_meta.values())
        doc_types = sorted({v["docType"] for v in images_meta.values() if v.get("docType") and v["docType"] != "non_list"})
        list_dates = sorted({v["listDate"] for v in images_meta.values() if v.get("listDate")})
        post_ref.set(
            {
                "images": images_meta,
                "entryCount": total_entries,
                "docTypes": doc_types,
                "listDates": list_dates,
            },
            merge=True,
        )
        return stored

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
    def _entry_to_dict(doc_id: str, data: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": doc_id,
            "post_id": int(data.get("postId", 0)),
            "image_index": int(data.get("imageIndex", 0)),
            "row_number": data.get("rowNumber"),
            "raw_name": data.get("rawName", ""),
            "normalized_name": data.get("normalizedName", ""),
            "raw_identifier": data.get("rawIdentifier"),
            "masked_identifier": data.get("maskedIdentifier"),
            "from_category": data.get("fromCategory"),
            "to_category": data.get("toCategory"),
            "list_date": data.get("listDate"),
            "list_type": data.get("listType", "unknown"),
            "source_name": data.get("sourceName", ""),
            "source_url": data.get("sourceUrl", ""),
            "image_url": data.get("imageUrl"),
            "posted_at": data.get("postedAt"),
            "confidence": float(data.get("confidence", 0.0)),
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
        query = self.posts.order_by("postId", direction=firestore.Query.DESCENDING).limit(limit)
        return [self._post_to_dict(doc.id, doc.to_dict() or {}) for doc in query.stream()]

    def list_entries(self, limit: int = 5000) -> list[dict[str, Any]]:
        docs = [self._entry_to_dict(d.id, d.to_dict() or {}) for d in self.entries.limit(limit).stream()]
        docs.sort(key=lambda r: (-r["post_id"], r["image_index"], r["row_number"] if r["row_number"] is not None else 9999))
        return docs

    def search_entries(
        self,
        query: str = "",
        masked_identifier: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        base_query: Any = self.entries
        if masked_identifier:
            base_query = base_query.where(
                filter=FieldFilter("maskedIdentifier", "==", masked_identifier.upper().strip())
            )
        candidates = [self._entry_to_dict(d.id, d.to_dict() or {}) for d in base_query.limit(5000).stream()]
        if query:
            q_norm = " ".join(query.upper().split())
            q_compact = q_norm.replace(" ", "")
            candidates = [
                c
                for c in candidates
                if q_norm in c["normalized_name"] or q_compact in c["normalized_name"].replace(" ", "")
            ]
        candidates.sort(
            key=lambda r: (-r["post_id"], r["image_index"], r["row_number"] if r["row_number"] is not None else 9999)
        )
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
        posts_count = int(self.posts.count().get()[0][0].value)
        entries_count = int(self.entries.count().get()[0][0].value)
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
