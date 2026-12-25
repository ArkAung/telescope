"""Storage backend factory (SQLite locally, Firestore on Cloud Run)."""

from __future__ import annotations

from typing import Any

from app.config import Settings


def create_database(settings: Settings) -> Any:
    if settings.effective_storage_backend == "firestore":
        from app.firestore_db import FirestoreDatabase

        return FirestoreDatabase(
            project_id=settings.firestore_project_id,
            database_id=settings.firestore_database_id,
        )
    from app.db import Database

    return Database(settings.db_path)
