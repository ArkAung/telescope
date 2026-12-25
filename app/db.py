"""SQLite database layer (WAL mode) for posts, OCR entries, subscriptions, and alerts."""

from __future__ import annotations

import secrets
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY,
    source_name TEXT NOT NULL,
    source_url TEXT NOT NULL DEFAULT '',
    posted_at TEXT,
    caption TEXT DEFAULT '',
    context_caption TEXT DEFAULT '',
    photo_count INTEGER DEFAULT 0,
    doc_count INTEGER DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',
    scraped_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS post_images (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id INTEGER NOT NULL,
    image_index INTEGER NOT NULL,
    image_url TEXT NOT NULL,
    doc_type TEXT NOT NULL DEFAULT 'non_list',
    list_date TEXT,
    row_count INTEGER DEFAULT 0,
    ocr_engine TEXT NOT NULL,
    processed_at TEXT NOT NULL,
    UNIQUE(post_id, image_index),
    FOREIGN KEY(post_id) REFERENCES posts(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS extracted_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id INTEGER NOT NULL,
    image_index INTEGER NOT NULL,
    row_number INTEGER,
    raw_name TEXT NOT NULL,
    normalized_name TEXT NOT NULL,
    raw_identifier TEXT,
    masked_identifier TEXT,
    from_category TEXT,
    to_category TEXT,
    list_date TEXT,
    list_type TEXT NOT NULL DEFAULT 'unknown',
    confidence REAL DEFAULT 0.0,
    created_at TEXT NOT NULL,
    FOREIGN KEY(post_id) REFERENCES posts(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_entries_normalized_name ON extracted_entries(normalized_name);
CREATE INDEX IF NOT EXISTS idx_entries_masked_identifier ON extracted_entries(masked_identifier);
CREATE INDEX IF NOT EXISTS idx_entries_post_id ON extracted_entries(post_id);

CREATE TABLE IF NOT EXISTS subscriptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    normalized_name TEXT NOT NULL,
    masked_identifier TEXT,
    email TEXT NOT NULL,
    notify_once INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'active',
    unsubscribe_token TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    matched_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_subscriptions_status ON subscriptions(status);

CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    subscription_id INTEGER NOT NULL,
    entry_id INTEGER NOT NULL,
    post_id INTEGER NOT NULL,
    status TEXT NOT NULL,
    error_message TEXT,
    sent_at TEXT NOT NULL,
    UNIQUE(subscription_id, post_id, entry_id),
    FOREIGN KEY(subscription_id) REFERENCES subscriptions(id) ON DELETE CASCADE,
    FOREIGN KEY(entry_id) REFERENCES extracted_entries(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS scan_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    posts_checked INTEGER DEFAULT 0,
    images_processed INTEGER DEFAULT 0,
    entries_extracted INTEGER DEFAULT 0,
    matches_found INTEGER DEFAULT 0,
    error_message TEXT
);
"""


class Database:
    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA_SQL)

    # ── Posts & Images ──────────────────────────────────────────────────────

    def get_processed_post_ids(self) -> set[int]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id FROM posts WHERE status IN ('processed', 'skipped_docs_only', 'no_media')"
            ).fetchall()
            return {int(r["id"]) for r in rows}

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
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO posts (
                    id, source_name, source_url, posted_at, caption, context_caption,
                    photo_count, doc_count, status, scraped_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    source_name = excluded.source_name,
                    source_url = excluded.source_url,
                    posted_at = excluded.posted_at,
                    caption = excluded.caption,
                    context_caption = excluded.context_caption,
                    photo_count = excluded.photo_count,
                    doc_count = excluded.doc_count,
                    status = excluded.status,
                    scraped_at = excluded.scraped_at
                """,
                (
                    post_id,
                    source_name,
                    source_url,
                    posted_at,
                    caption,
                    context_caption,
                    photo_count,
                    doc_count,
                    status,
                    utc_now_iso(),
                ),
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
        """Persist OCR result for a single image idempotently and return stored entry rows."""
        now = utc_now_iso()
        stored: list[dict[str, Any]] = []
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO post_images (post_id, image_index, image_url, doc_type, list_date, row_count, ocr_engine, processed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(post_id, image_index) DO UPDATE SET
                    image_url = excluded.image_url,
                    doc_type = excluded.doc_type,
                    list_date = excluded.list_date,
                    row_count = excluded.row_count,
                    ocr_engine = excluded.ocr_engine,
                    processed_at = excluded.processed_at
                """,
                (
                    post_id,
                    image_index,
                    image_url,
                    doc_type,
                    list_date,
                    len(entries),
                    ocr_engine,
                    now,
                ),
            )
            conn.execute(
                "DELETE FROM extracted_entries WHERE post_id = ? AND image_index = ?",
                (post_id, image_index),
            )
            for e in entries:
                cur = conn.execute(
                    """
                    INSERT INTO extracted_entries (
                        post_id, image_index, row_number, raw_name, normalized_name,
                        raw_identifier, masked_identifier, from_category, to_category,
                        list_date, list_type, confidence, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        post_id,
                        image_index,
                        e.get("row_number"),
                        e["raw_name"],
                        e["normalized_name"],
                        e.get("raw_identifier"),
                        e.get("masked_identifier"),
                        e.get("from_category"),
                        e.get("to_category"),
                        e.get("list_date") or list_date,
                        e.get("list_type") or doc_type,
                        float(e.get("confidence", 0.0)),
                        now,
                    ),
                )
                row = dict(e)
                row["id"] = cur.lastrowid
                row["post_id"] = post_id
                row["image_index"] = image_index
                row["image_url"] = image_url
                stored.append(row)
        return stored

    def list_recent_posts(self, limit: int = 20) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    p.id,
                    p.source_name,
                    p.source_url,
                    p.posted_at,
                    p.caption,
                    p.context_caption,
                    p.photo_count,
                    p.doc_count,
                    p.status,
                    p.scraped_at,
                    COALESCE(SUM(pi.row_count), 0) AS entry_count,
                    GROUP_CONCAT(DISTINCT CASE WHEN pi.doc_type != 'non_list' THEN pi.doc_type END) AS doc_types,
                    GROUP_CONCAT(DISTINCT pi.list_date) AS list_dates
                FROM posts p
                LEFT JOIN post_images pi ON pi.post_id = p.id
                GROUP BY p.id
                ORDER BY p.id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            result = []
            for r in rows:
                d = dict(r)
                d["doc_types"] = [t for t in (d["doc_types"] or "").split(",") if t]
                d["list_dates"] = sorted({dt for dt in (d["list_dates"] or "").split(",") if dt})
                result.append(d)
            return result

    def list_entries(self, limit: int = 5000) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT e.*, p.source_name, p.source_url, p.posted_at, pi.image_url
                FROM extracted_entries e
                JOIN posts p ON p.id = e.post_id
                LEFT JOIN post_images pi ON pi.post_id = e.post_id AND pi.image_index = e.image_index
                ORDER BY e.post_id DESC, e.image_index ASC, COALESCE(e.row_number, 9999) ASC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def search_entries(
        self,
        query: str = "",
        masked_identifier: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        conditions = []
        params: list[Any] = []
        if query:
            q_norm = " ".join(query.upper().split())
            conditions.append("(e.normalized_name LIKE ? OR REPLACE(e.normalized_name, ' ', '') LIKE ?)")
            params.append(f"%{q_norm}%")
            params.append(f"%{q_norm.replace(' ', '')}%")
        if masked_identifier:
            mi = masked_identifier.upper().strip()
            conditions.append("e.masked_identifier = ?")
            params.append(mi)

        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT
                    e.id, e.post_id, e.image_index, e.row_number,
                    e.raw_name, e.normalized_name, e.masked_identifier,
                    e.from_category, e.to_category, e.list_date,
                    e.list_type, e.confidence,
                    p.source_name, p.source_url, p.posted_at, pi.image_url
                FROM extracted_entries e
                JOIN posts p ON p.id = e.post_id
                LEFT JOIN post_images pi ON pi.post_id = e.post_id AND pi.image_index = e.image_index
                {where}
                ORDER BY e.post_id DESC, e.image_index ASC, COALESCE(e.row_number, 9999) ASC
                LIMIT ?
                """,
                (*params, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    # ── Subscriptions & Notifications ───────────────────────────────────────

    def create_subscription(
        self,
        name: str,
        normalized_name: str,
        masked_identifier: str | None,
        email: str,
        notify_once: bool = True,
    ) -> dict[str, Any]:
        token = secrets.token_urlsafe(24)
        now = utc_now_iso()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO subscriptions (
                    name, normalized_name, masked_identifier, email,
                    notify_once, status, unsubscribe_token, created_at
                )
                VALUES (?, ?, ?, ?, ?, 'active', ?, ?)
                """,
                (
                    name.strip(),
                    normalized_name,
                    masked_identifier,
                    email.strip().lower(),
                    1 if notify_once else 0,
                    token,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM subscriptions WHERE id = ?", (cur.lastrowid,)).fetchone()
            return dict(row)

    def list_active_subscriptions(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM subscriptions WHERE status = 'active' ORDER BY id ASC").fetchall()
            return [dict(r) for r in rows]

    def mark_subscription_matched(self, subscription_id: int) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE subscriptions SET status = 'matched', matched_at = ? WHERE id = ?",
                (utc_now_iso(), subscription_id),
            )

    def unsubscribe_by_token(self, token: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM subscriptions WHERE unsubscribe_token = ?", (token,)).fetchone()
            if not row:
                return None
            conn.execute(
                "UPDATE subscriptions SET status = 'unsubscribed' WHERE id = ?",
                (row["id"],),
            )
            updated = conn.execute("SELECT * FROM subscriptions WHERE id = ?", (row["id"],)).fetchone()
            return dict(updated)

    def has_notification(self, subscription_id: int, post_id: int, entry_id: int) -> bool:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT 1 FROM notifications
                WHERE subscription_id = ? AND post_id = ? AND entry_id = ?
                """,
                (subscription_id, post_id, entry_id),
            ).fetchone()
            return row is not None

    def record_notification(
        self,
        subscription_id: int,
        entry_id: int,
        post_id: int,
        status: str,
        error_message: str | None = None,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO notifications (
                    subscription_id, entry_id, post_id, status, error_message, sent_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (subscription_id, entry_id, post_id, status, error_message, utc_now_iso()),
            )

    # ── Scan Runs & Stats ───────────────────────────────────────────────────

    def start_scan_run(self) -> int:
        with self.connect() as conn:
            cur = conn.execute(
                "INSERT INTO scan_runs (started_at, status) VALUES (?, 'running')",
                (utc_now_iso(),),
            )
            return int(cur.lastrowid)

    def finish_scan_run(
        self,
        run_id: int,
        status: str,
        posts_checked: int,
        images_processed: int,
        entries_extracted: int,
        matches_found: int,
        error_message: str | None = None,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE scan_runs
                SET finished_at = ?, status = ?, posts_checked = ?,
                    images_processed = ?, entries_extracted = ?,
                    matches_found = ?, error_message = ?
                WHERE id = ?
                """,
                (
                    utc_now_iso(),
                    status,
                    posts_checked,
                    images_processed,
                    entries_extracted,
                    matches_found,
                    error_message,
                    run_id,
                ),
            )

    def get_stats(self) -> dict[str, Any]:
        with self.connect() as conn:
            posts_count = conn.execute("SELECT COUNT(*) FROM posts").fetchone()[0]
            entries_count = conn.execute("SELECT COUNT(*) FROM extracted_entries").fetchone()[0]
            active_subs = conn.execute("SELECT COUNT(*) FROM subscriptions WHERE status = 'active'").fetchone()[0]
            matched_subs = conn.execute("SELECT COUNT(*) FROM subscriptions WHERE status = 'matched'").fetchone()[0]
            last_scan = conn.execute("SELECT * FROM scan_runs ORDER BY id DESC LIMIT 1").fetchone()
            return {
                "posts_count": int(posts_count),
                "entries_count": int(entries_count),
                "active_subscriptions": int(active_subs),
                "matched_subscriptions": int(matched_subs),
                "last_scan": dict(last_scan) if last_scan else None,
            }
