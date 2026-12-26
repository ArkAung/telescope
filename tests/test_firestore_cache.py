"""Unit tests for FirestoreDatabase meta-document, search index, and session caching."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from unittest.mock import patch

import pytest

pytest.importorskip("google.cloud.firestore")

import app.firestore_db as firestore_db_module
from app.firestore_db import FirestoreDatabase


class ResourceExhausted(Exception):
    """Test double matching google.api_core.exceptions.ResourceExhausted by name."""


class RetryError(Exception):
    """Test double matching google.api_core.exceptions.RetryError by name."""


@dataclass
class _FakeSnap:
    id: str
    _data: dict[str, Any] | None
    reference: Any = None

    @property
    def exists(self) -> bool:
        return self._data is not None

    def to_dict(self) -> dict[str, Any]:
        return dict(self._data or {})


class _FakeAggResult:
    def __init__(self, value: int) -> None:
        self.value = value


class _FakeCountQuery:
    def __init__(self, collection: _FakeCollection, value: int) -> None:
        self._collection = collection
        self._value = value

    def get(self, **_kwargs: Any) -> list[list[_FakeAggResult]]:
        self._collection.count_calls += 1
        return [[_FakeAggResult(self._value)]]


class _FakeQuery:
    def __init__(self, collection: _FakeCollection, filters: list[tuple[str, str, Any]] | None = None) -> None:
        self._collection = collection
        self._filters = filters or []
        self._limit: int | None = None
        self._order_field: str | None = None
        self._order_desc: bool = False

    def where(self, filter: Any) -> _FakeQuery:
        return _FakeQuery(
            self._collection,
            [*self._filters, (filter.field_path, filter.op_string, filter.value)],
        )

    def order_by(self, field: str, direction: Any = None) -> _FakeQuery:
        self._order_field = field
        self._order_desc = str(direction).upper().endswith("DESCENDING")
        return self

    def limit(self, n: int) -> _FakeQuery:
        self._limit = n
        return self

    def _matches(self) -> list[_FakeSnap]:
        snaps: list[_FakeSnap] = []
        for doc_id, data in self._collection.docs.items():
            ok = True
            for field, op, val in self._filters:
                if op == "==" and data.get(field) != val:
                    ok = False
                    break
            if ok:
                snaps.append(_FakeSnap(doc_id, data, reference=_FakeDocRef(self._collection, doc_id)))
        if self._order_field:
            snaps.sort(key=lambda s: str(s.to_dict().get(self._order_field) or ""), reverse=self._order_desc)
        if self._limit is not None:
            snaps = snaps[: self._limit]
        return snaps

    def stream(self, **_kwargs: Any) -> list[_FakeSnap]:
        self._collection.stream_calls += 1
        return self._matches()

    def count(self) -> _FakeCountQuery:
        return _FakeCountQuery(self._collection, len(self._matches()))


def _apply_updates(existing: dict[str, Any], updates: dict[str, Any]) -> dict[str, Any]:
    merged = dict(existing)
    for k, v in updates.items():
        if type(v).__name__ == "Increment":
            merged[k] = int(merged.get(k, 0)) + int(v.value)
        elif v is firestore_db_module.firestore.DELETE_FIELD:
            merged.pop(k, None)
        else:
            merged[k] = v
    return merged


class _FakeDocRef:
    def __init__(self, collection: _FakeCollection, doc_id: str) -> None:
        self._collection = collection
        self.id = doc_id

    @property
    def reference(self) -> _FakeDocRef:
        return self

    def get(self, **_kwargs: Any) -> _FakeSnap:
        self._collection.get_calls += 1
        return _FakeSnap(self.id, self._collection.docs.get(self.id))

    def set(self, data: dict[str, Any], merge: bool = False, **_kwargs: Any) -> None:
        self._collection.set_calls += 1
        if merge and self.id in self._collection.docs:
            self._collection.docs[self.id] = _apply_updates(self._collection.docs[self.id], data)
        else:
            self._collection.docs[self.id] = _apply_updates({}, data)

    def update(self, data: dict[str, Any], **_kwargs: Any) -> None:
        self._collection.set_calls += 1
        self._collection.docs[self.id] = _apply_updates(self._collection.docs.get(self.id) or {}, data)

    def delete(self, **_kwargs: Any) -> None:
        self._collection.delete_calls += 1
        self._collection.docs.pop(self.id, None)


class _FakeCollection:
    def __init__(self, name: str, docs: dict[str, dict[str, Any]] | None = None) -> None:
        self.name = name
        self.docs: dict[str, dict[str, Any]] = docs if docs is not None else {}
        self.stream_calls = 0
        self.get_calls = 0
        self.set_calls = 0
        self.delete_calls = 0
        self.count_calls = 0

    def document(self, doc_id: str) -> _FakeDocRef:
        return _FakeDocRef(self, doc_id)

    def select(self, _fields: list[str]) -> _FakeCollection:
        return self

    def stream(self, **_kwargs: Any) -> list[_FakeSnap]:
        self.stream_calls += 1
        return [_FakeSnap(k, v) for k, v in self.docs.items()]

    def where(self, filter: Any) -> _FakeQuery:
        return _FakeQuery(self, [(filter.field_path, filter.op_string, filter.value)])

    def order_by(self, field: str, direction: Any = None) -> _FakeQuery:
        return _FakeQuery(self).order_by(field, direction=direction)


class _FakeClient:
    def __init__(self, store: dict[str, dict[str, dict[str, Any]]] | None = None) -> None:
        self._store = store if store is not None else {}
        self._collections: dict[str, _FakeCollection] = {}

    def collection(self, name: str) -> _FakeCollection:
        if name not in self._collections:
            self._store.setdefault(name, {})
            self._collections[name] = _FakeCollection(name, self._store[name])
        return self._collections[name]


def _make_db(store: dict[str, dict[str, dict[str, Any]]]) -> tuple[FirestoreDatabase, _FakeClient]:
    client = _FakeClient(store)
    with patch.object(firestore_db_module.firestore, "Client", return_value=client):
        db = FirestoreDatabase(project_id="test-proj", database_id="test-db")
    return db, client


def test_stats_and_ingest_state_use_meta_docs_across_cold_starts() -> None:
    store: dict[str, dict[str, dict[str, Any]]] = {
        "posts": {
            "101": {
                "postId": 101,
                "sourceName": "sample",
                "sourceUrl": "https://example.com/101",
                "postedAt": "2026-12-20T00:00:00+00:00",
                "status": "processed",
                "schemaVersion": 2,
                "imageHashes": ["sha1"],
                "entryCount": 1,
                "images": {
                    "0": {
                        "imageUrl": "https://example.com/101.jpg",
                        "messageUrl": "https://example.com/101?single",
                        "imageSha256": "sha1",
                        "docType": "dated_id_table",
                        "listDate": "20-12-2026",
                        "entries": [
                            {
                                "rowNumber": 1,
                                "rawName": "ALEX MORGAN",
                                "normalizedName": "ALEX MORGAN",
                                "rawIdentifier": "AB123456",
                                "maskedIdentifier": "AB12**56",
                            }
                        ],
                    }
                },
            }
        }
    }

    db1, client1 = _make_db(store)
    stats1 = db1.get_stats()
    assert stats1["posts_count"] == 1
    assert stats1["entries_count"] == 1
    assert client1.collection("posts").stream_calls == 1
    assert "search_index" in store["meta"]

    # Second call within TTL hits in-memory stats cache (0 extra reads)
    meta_gets_before = client1.collection("meta").get_calls
    stats2 = db1.get_stats()
    assert stats2 == stats1
    assert client1.collection("posts").stream_calls == 1
    assert client1.collection("meta").get_calls == meta_gets_before

    # Fresh instance (simulates Cloud Run cold start): reads ONLY meta/stats (0 posts stream, 0 counts!)
    db2, client2 = _make_db(store)
    cold_stats = db2.get_stats()
    assert cold_stats["posts_count"] == 1
    assert cold_stats["entries_count"] == 1
    assert client2.collection("posts").stream_calls == 0
    assert client2.collection("subscriptions").count_calls == 0
    assert client2.collection("meta").get_calls == 1

    # Cold-start search reads ONLY meta/search_index (0 posts stream!) and never exposes raw_identifier
    results = db2.search_entries(query="ALEX")
    assert len(results) == 1
    assert results[0]["masked_identifier"] == "AB12**56"
    assert "raw_identifier" not in results[0]
    assert client2.collection("posts").stream_calls == 0

    state = db2.get_ingest_state()
    assert state["processed_post_ids"] == [101]
    assert state["processed_image_hashes"] == ["sha1"]
    assert client2.collection("posts").stream_calls == 0

    db2.save_post_bundle(
        {"post_id": 102, "source_name": "sample", "source_url": "https://example.com/102", "status": "skipped_excluded"},
        images=[],
    )
    assert 102 in db2.get_ingest_state()["processed_post_ids"]


def test_save_post_bundle_updates_search_index_on_warm_and_cold_instances() -> None:
    store: dict[str, dict[str, dict[str, Any]]] = {}
    db, client = _make_db(store)

    # Prime empty cache & meta docs
    assert db.get_ingest_state()["posts_count"] == 0
    assert client.collection("posts").stream_calls == 1

    db.save_post_bundle(
        {
            "post_id": 202,
            "source_name": "sample",
            "source_url": "https://example.com/202",
            "status": "processed",
        },
        [
            {
                "image_index": 0,
                "image_url": "https://example.com/202.jpg",
                "image_sha256": "sha2",
                "doc_type": "dated_id_table",
                "entries": [
                    {
                        "row_number": 1,
                        "raw_name": "JANE DOE",
                        "normalized_name": "JANE DOE",
                        "masked_identifier": "CD34**78",
                    }
                ],
            }
        ],
    )
    assert client.collection("posts").stream_calls == 1
    assert db.search_entries(query="JANE")[0]["masked_identifier"] == "CD34**78"

    run_id = db.start_scan_run()
    db.finish_scan_run(
        run_id=run_id,
        status="completed",
        posts_checked=1,
        images_processed=1,
        entries_extracted=1,
        matches_found=0,
    )

    # Cold instance ingests another post directly -> updates meta/search_index incrementally with 0 posts.stream()
    db_cold, client_cold = _make_db(store)
    db_cold.save_post_bundle(
        {
            "post_id": 203,
            "source_name": "sample",
            "source_url": "https://example.com/203",
            "status": "processed",
        },
        [
            {
                "image_index": 0,
                "image_url": "https://example.com/203.jpg",
                "image_sha256": "sha3",
                "doc_type": "dated_id_table",
                "entries": [
                    {
                        "row_number": 1,
                        "raw_name": "TAYLOR KIM",
                        "normalized_name": "TAYLOR KIM",
                        "masked_identifier": "EF56**90",
                    }
                ],
            }
        ],
    )
    assert client_cold.collection("posts").stream_calls == 0

    # Another cold instance reads both posts purely from meta/search_index & meta/stats
    db_verify, client_verify = _make_db(store)
    stats = db_verify.get_stats()
    assert stats["posts_count"] == 2
    assert stats["entries_count"] == 2
    assert stats["last_scan"] is not None
    assert stats["last_scan"]["id"] == run_id
    assert len(db_verify.search_entries(query="JANE")) == 1
    assert len(db_verify.search_entries(query="TAYLOR")) == 1
    assert client_verify.collection("posts").stream_calls == 0


def test_subscription_counters_stay_synced_in_meta_stats() -> None:
    store: dict[str, dict[str, dict[str, Any]]] = {}
    db, _ = _make_db(store)

    # Prime meta/stats
    initial = db.get_stats()
    assert initial["active_subscriptions"] == 0
    assert initial["matched_subscriptions"] == 0

    # Unlinked web alert starts pending_link with expiresAt (~48h) and must NOT inflate active_subscriptions
    pending = db.create_subscription("PENDING WEB", "PENDING WEB", None)
    assert pending["status"] == "pending_link"
    assert "expiresAt" in store["subscriptions"][pending["id"]]
    assert db.get_stats()["active_subscriptions"] == 0

    # Linking flips pending_link -> active, clears expiresAt, and increments active_subscriptions by 1
    linked = db.link_bot_chat(pending["bot_link_token"], "1001")
    assert linked is not None and linked["status"] == "active"
    assert "expiresAt" not in store["subscriptions"][pending["id"]]
    assert db.get_stats()["active_subscriptions"] == 1

    sub1 = db.create_subscription("ALEX MORGAN", "ALEX MORGAN", None, bot_chat_id="1002")
    sub2 = db.create_subscription("JANE DOE", "JANE DOE", None, bot_chat_id="1003")
    db.mark_subscription_matched(sub1["id"])
    assert "expiresAt" in store["subscriptions"][sub1["id"]]

    db_fresh, client_fresh = _make_db(store)
    stats = db_fresh.get_stats()
    assert stats["active_subscriptions"] == 2
    assert stats["matched_subscriptions"] == 1
    assert client_fresh.collection("subscriptions").count_calls == 0

    # Unsubscribe hard-deletes the document and updates meta/stats
    db_fresh.unsubscribe_by_token(sub2["unsubscribe_token"])
    assert sub2["id"] not in store["subscriptions"]
    stats_after = db_fresh.get_stats()
    assert stats_after["active_subscriptions"] == 1
    assert stats_after["matched_subscriptions"] == 1


def test_bot_sessions_cache_skips_redundant_reads_and_deletes() -> None:
    store: dict[str, dict[str, dict[str, Any]]] = {}
    db, client = _make_db(store)
    sessions_col = client.collection("bot_sessions")

    assert db.get_bot_session("123") is None
    assert sessions_col.get_calls == 0

    # Setting, reading, and clearing stay strictly in memory (0 Firestore reads/writes/deletes)
    db.set_bot_session("123", "awaiting_search")
    sess = db.get_bot_session("123")
    assert sess is not None and sess["state"] == "awaiting_search"
    assert sessions_col.get_calls == 0
    assert sessions_col.set_calls == 0
    assert store.get("bot_sessions", {}) == {}

    db.clear_bot_session("123")
    assert db.get_bot_session("123") is None
    assert sessions_col.delete_calls == 0
    assert sessions_col.get_calls == 0


def test_stale_cache_fallback_on_quota_and_retry_error() -> None:
    store: dict[str, dict[str, dict[str, Any]]] = {}
    db, client = _make_db(store)
    db.save_post_bundle(
        {"post_id": 303, "source_name": "sample", "source_url": "https://example.com/303", "status": "processed"},
        [
            {
                "image_index": 0,
                "image_url": "https://example.com/303.jpg",
                "image_sha256": "sha3",
                "doc_type": "dated_id_table",
                "entries": [{"raw_name": "SAM LEE", "normalized_name": "SAM LEE"}],
            }
        ],
    )
    assert db.get_stats()["posts_count"] == 1
    assert len(db.list_entries()) == 1

    # Expire TTLs and simulate both ResourceExhausted and quota RetryError
    db._posts_cache_ts = -999999.0
    db._entries_cache_ts = -999999.0
    db._stats_cache_ts = -999999.0

    def _boom_re(*_args: Any, **_kwargs: Any) -> Any:
        raise ResourceExhausted("quota exceeded")

    def _boom_retry(*_args: Any, **_kwargs: Any) -> Any:
        raise RetryError("Timeout of 60.0s exceeded, last exception: 429 Quota limit exceeded")

    with (
        patch.object(client.collection("posts"), "stream", side_effect=_boom_re),
        patch.object(client.collection("meta"), "document", side_effect=_boom_retry),
    ):
        assert db.get_stats()["posts_count"] == 1
        assert db.search_entries(query="SAM")[0]["raw_name"] == "SAM LEE"


def test_no_raw_identifier_stored_and_single_flight_search_index() -> None:
    import threading
    import time as time_mod

    store: dict[str, dict[str, dict[str, Any]]] = {}
    db1, _ = _make_db(store)
    db1.save_post_bundle(
        {"post_id": 404, "source_name": "sample", "source_url": "https://example.com/404", "status": "processed"},
        [
            {
                "image_index": 0,
                "image_url": "https://example.com/404.jpg",
                "image_sha256": "sha4",
                "doc_type": "dated_id_table",
                "entries": [
                    {
                        "row_number": 1,
                        "raw_name": "ALPHABETA GAMMA",
                        "normalized_name": "ALPHABETA GAMMA",
                        "raw_identifier": "XY998877",
                        "masked_identifier": "XY99**77",
                    }
                ],
            }
        ],
    )
    # Data minimization: rawIdentifier must NEVER be persisted in posts/{postId}
    saved_entry = store["posts"]["404"]["images"]["0"]["entries"][0]
    assert "rawIdentifier" not in saved_entry
    assert saved_entry["maskedIdentifier"] == "XY99**77"

    # Build meta/search_index on db1
    assert len(db1.search_entries(query="ALPHA GAMMA")) == 1

    # Cold instance: 10 concurrent threads hit search_entries simultaneously -> only 1 meta/search_index read!
    db2, client2 = _make_db(store)
    orig_read = db2._read_search_index
    read_calls = 0
    read_lock = threading.Lock()

    def _slow_read() -> list[dict[str, Any]] | None:
        nonlocal read_calls
        time_mod.sleep(0.05)
        with read_lock:
            read_calls += 1
        return orig_read()

    db2._read_search_index = _slow_read  # type: ignore[method-assign]
    results_list: list[int] = []
    threads = [
        threading.Thread(
            target=lambda: results_list.append(len(db2.search_entries(query="ALPHA GAMMA", masked_identifier="XY99**77")))
        )
        for _ in range(10)
    ]
    for th in threads:
        th.start()
    for th in threads:
        th.join()

    assert results_list == [1] * 10
    assert read_calls == 1
    assert client2.collection("posts").stream_calls == 0


def test_delete_post_prunes_notifications_cache_and_meta() -> None:
    store: dict[str, dict[str, dict[str, Any]]] = {}
    db1, _ = _make_db(store)
    db1.save_post_bundle(
        {"post_id": 100, "source_name": "sample", "source_url": "https://example.com/100", "status": "processed"},
        [
            {
                "image_index": 0,
                "image_url": "https://example.com/100.jpg",
                "image_sha256": "sha100",
                "doc_type": "dated_id_table",
                "entries": [{"raw_name": "KEEP PERSON", "normalized_name": "KEEP PERSON"}],
            }
        ],
    )
    db1.save_post_bundle(
        {"post_id": 999999, "source_name": "smoke_test", "source_url": "https://example.com", "status": "processed"},
        [
            {
                "image_index": 0,
                "image_url": "",
                "image_sha256": "sha999",
                "doc_type": "name_id_list",
                "entries": [
                    {
                        "raw_name": "SMOKE PERSON",
                        "normalized_name": "SMOKE PERSON",
                        "masked_identifier": "ZZ99**00",
                    }
                ],
            }
        ],
    )
    db1.record_notification("sub1", "999999_0_1", 999999, "logged_only")
    db1.record_notification("sub2", "100_0_1", 100, "sent")
    # Populate meta/search_index, meta/ingest_state, and meta/stats via cold-like rebuild
    assert len(db1.search_entries(query="SMOKE")) == 1
    assert db1.get_ingest_state()["posts_count"] == 2
    assert db1.get_stats()["entries_count"] == 2

    # Cold instance (no _posts_cache) deletes post 999999
    db2, _ = _make_db(store)
    assert db2.delete_post(999999) is True
    assert db2.delete_post(999999) is False
    assert "999999" not in store["posts"]
    # Only notification for post 999999 was removed
    assert len(store["notifications"]) == 1
    remaining_notif = next(iter(store["notifications"].values()))
    assert remaining_notif["postId"] == 100

    # Incremental meta/index updates stayed consistent
    assert db2.search_entries(query="SMOKE") == []
    assert len(db2.search_entries(query="KEEP")) == 1
    state = db2.get_ingest_state()
    assert state["processed_post_ids"] == [100]
    assert state["processed_image_hashes"] == ["sha100"]
    assert state["posts_count"] == 1
    assert state["entries_count"] == 1
    stats = db2.get_stats()
    assert stats["posts_count"] == 1
    assert stats["entries_count"] == 1


def test_subscription_bot_username_persisted() -> None:
    store: dict[str, dict[str, dict[str, Any]]] = {}
    db, _ = _make_db(store)

    created = db.create_subscription(
        name="ALEX MORGAN",
        normalized_name="ALEX MORGAN",
        masked_identifier="AB12**56",
        notify_channel="bot_dm",
        bot_chat_id="1001",
        bot_username="alex_dev",
    )
    assert created["bot_username"] == "alex_dev"
    assert store["subscriptions"][created["id"]]["botUsername"] == "alex_dev"

    pending = db.create_subscription(
        name="JORDAN LEE",
        normalized_name="JORDAN LEE",
        masked_identifier=None,
        notify_channel="bot_dm",
    )
    assert pending["bot_username"] is None
    linked = db.link_bot_chat(pending["bot_link_token"], "1002", bot_username="jordan_dev")
    assert linked is not None
    assert linked["bot_username"] == "jordan_dev"
    assert store["subscriptions"][pending["id"]]["botUsername"] == "jordan_dev"
