"""Shared zero-dependency helpers for timestamps and opaque pairing tokens."""

from __future__ import annotations

import secrets
import string
from datetime import UTC, datetime

_CODE_ALPHABET = string.ascii_uppercase + string.digits


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def generate_bot_link_token(length: int = 10) -> str:
    return "".join(secrets.choice(_CODE_ALPHABET) for _ in range(length))
