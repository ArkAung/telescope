"""Shared zero-dependency helpers for timestamps and opaque pairing tokens."""

from __future__ import annotations

import hashlib
import secrets
import string
from datetime import UTC, datetime

_CODE_ALPHABET = string.ascii_uppercase + string.digits


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def redact_id(value: object) -> str:
    """Return a short one-way correlation hash so logs never contain raw user identifiers."""
    raw = str(value or "").strip()
    if not raw:
        return "empty"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8]


def generate_bot_link_token(length: int = 10) -> str:
    return "".join(secrets.choice(_CODE_ALPHABET) for _ in range(length))


def matches_search_query(query: str, normalized_name: str) -> bool:
    """Match a search query against a normalized name (exact, spaceless, or all multi-word tokens)."""
    q_norm = " ".join((query or "").upper().split())
    if not q_norm:
        return True
    name_norm = " ".join((normalized_name or "").upper().split())
    q_compact = q_norm.replace(" ", "")
    name_compact = name_norm.replace(" ", "")
    if q_norm in name_norm or q_compact in name_compact:
        return True
    q_tokens = [tok for tok in q_norm.split(" ") if tok]
    return bool(len(q_tokens) >= 2 and all(tok in name_compact for tok in q_tokens))

