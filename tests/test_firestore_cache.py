"""Unit tests for FirestoreDatabase meta-document and in-memory caching."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from unittest.mock import patch

import app.firestore_db as firestore_db_module
from app.firestore_db import FirestoreDatabase


class ResourceExhausted(Exception):
    """Test double matching google.api_core.exceptions.ResourceExhausted by name."""


@dataclass
class _FakeSnap:
    id: str
    _data: dict[str, Any] | None

    @property
    def exists(self) -> bool:
        return self._data is not None

    def to_dict(self) -> dict[str, Any]:
        return dict(self._data or {})


class _FakeAggResult:
    def __init__(self, value: int) -> None:
        self.value = value


class _FakeCountQuery:
    def __init__(self, value: int) -> None:
        self._value = value

    def get(self) -> list[list[_FakeAggResult]]:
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
                snaps.append(_FakeSnap(doc_id, data))
        if self._order_field:
            snaps.sort(key=lambda s: str(s.to_dict().get(self._order_field) or ""), reverse=self._order_desc)
        if self._limit is not None:
            snaps = snaps[: self._limit]
        return snaps

    def stream(self) -> list[_FakeSnap]:
        self._collection.stream_calls += 1
        return self._matches()

    def count(self) -> _FakeCountQuery:
        return _FakeCountQuery(len(self._matches()))


class _FakeDocRef:
    def __init__(self, collection: _FakeCollection, doc_id: str) -> None:
        self._collection = collection
        self.id = doc_id

    def get(self) -> _FakeSnap:
        self._collection.get_calls += 1
        return _FakeSnap(self.id, self._collection.docs.get(self.id))

    def set(self, data: dict[str, Any], merge: bool = False) -> None:
        if merge and self.id in self._collection.docs:
            merged = dict(self._collection.docs[self.id])
            merged.update(data)
            self._collection.docs[self.id] = merged
        else:
            self._collection.docs[self.id] = dict(data)

    def update(self, data: dict[str, Any]) -> None:
        merged = dict(self._collection.docs.get(self.id) or {})
        merged.update(data)
        self._collection.docs[self.id] = merged

    def delete(self) -> None:
        self._collection.docs.pop(self.id, None)


class _FakeCollection:
    def __init__(self, name: str, docs: dict[str, dict[str, Any]] | None = None) -> None:
        self.name = name
        self.docs: dict[str, dict[str, Any]] = docs if docs is not None else {}
        self.stream_calls = 0
        self.get_calls = 0

    def document(self, doc_id: str) -> _FakeDocRef:
        return _FakeDocRef(self, doc_id)

    def select(self, _fields: list[str]) -> _FakeCollection:
        return self

    def stream(self) -> list[_FakeSnap]:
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

    # Second call within TTL hits in-memory stats cache (0 extra reads)
    meta_gets_before = client1.collection("meta").get_calls
    stats2 = db1.get_stats()
    assert stats2 == stats1
    assert client1.collection("posts").stream_calls == 1
    assert client1.collection("meta").get_calls == meta_gets_before

    # Fresh instance (simulates Cloud Run cold start): reads meta docs, 0 posts.stream() calls
    db2, client2 = _make_db(store)
    cold_stats = db2.get_stats()
    assert cold_stats["posts_count"] == 1
    assert cold_stats["entries_count"] == 1
    assert client2.collection("posts").stream_calls == 0
    assert client2.collection("meta").get_calls == 1

    state = db2.get_ingest_state()
    assert state["processed_post_ids"] == [101]
    assert state["processed_image_hashes"] == ["sha1"]
    assert client2.collection("posts").stream_calls == 0


def test_save_post_bundle_and_finish_scan_update_meta_without_rescan() -> None:
    store: dict[str, dict[str, dict[str, Any]]] = {}
    db, client = _make_db(store)

    # Prime empty cache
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
    assert client.collection("posts").stream_calls == 1

    run_id = db.start_scan_run()
    db.finish_scan_run(
        run_id=run_id,
        status="completed",
        posts_checked=1,
        images_processed=1,
        entries_extracted=1,
        matches_found=0,
    )

    # Fresh instance sees both the new post count and last_scan from meta/stats
    db_fresh, client_fresh = _make_db(store)
    stats = db_fresh.get_stats()
    assert stats["posts_count"] == 1
    assert stats["entries_count"] == 1
    assert stats["last_scan"] is not None
    assert stats["last_scan"]["id"] == run_id
    assert client_fresh.collection("posts").stream_calls == 0


def test_stale_cache_fallback_on_resource_exhausted() -> None:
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
    # Prime stats cache and populate posts cache
    assert db.get_stats()["posts_count"] == 1
    assert len(db.list_entries()) == 1

    # Expire TTLs and simulate ResourceExhausted from Firestore
    db._posts_cache_ts = -999999.0
    db._stats_cache_ts = -999999.0

    def _boom(*_args: Any, **_kwargs: Any) -> Any:
        raise ResourceExhausted("quota exceeded")

    with (
        patch.object(client.collection("posts"), "stream", side_effect=_boom),
        patch.object(client.collection("meta"), "document", side_effect=_boom),
    ):
        assert db.get_stats()["posts_count"] == 1
        assert db.search_entries(query="SAM")[0]["raw_name"] == "SAM LEE"
