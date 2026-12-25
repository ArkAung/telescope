"""Zero-dependency security helpers: constant-time verifier auth and bounded rate limiting."""

from __future__ import annotations

import hashlib
import hmac
import math
import os
import time
from collections import deque
from collections.abc import Mapping


def verify_secret(
    provided: str | None,
    plain_secret: str | None = None,
    expected_sha256: str | None = None,
) -> bool:
    """Verify a presented secret in constant time against plaintext or a SHA-256 hex digest."""
    if not provided:
        return False
    plain = (plain_secret or "").strip()
    if plain and hmac.compare_digest(provided, plain):
        return True
    digest_target = (expected_sha256 or "").strip().lower()
    if digest_target:
        actual = hashlib.sha256(provided.encode("utf-8")).hexdigest()
        return hmac.compare_digest(actual, digest_target)
    return False


def get_client_ip(
    headers: Mapping[str, str],
    fallback_host: str | None,
    trust_rightmost_xff: bool | None = None,
) -> str:
    """Extract the originating client IP from X-Forwarded-For or socket metadata.

    On managed proxies like Cloud Run (K_SERVICE set), the edge proxy appends the real client IP
    as the rightmost hop, so using the rightmost value prevents spoofing via forged leading hops.
    """
    xff = headers.get("x-forwarded-for") or headers.get("X-Forwarded-For") or ""
    if xff:
        parts = [p.strip() for p in xff.split(",") if p.strip()]
        if parts:
            use_rightmost = bool(os.environ.get("K_SERVICE")) if trust_rightmost_xff is None else trust_rightmost_xff
            chosen = parts[-1] if use_rightmost else parts[0]
            return chosen[:64]
    return (fallback_host or "unknown")[:64]


class SlidingWindowLimiter:
    """Bounded in-memory per-(bucket, client_ip) sliding-window rate limiter."""

    def __init__(self, max_keys: int = 5000) -> None:
        self._max_keys = max(100, max_keys)
        self._buckets: dict[tuple[str, str], deque[float]] = {}
        self._windows: dict[tuple[str, str], float] = {}

    def check(
        self,
        bucket: str,
        key: str,
        limit: int,
        window_seconds: int,
    ) -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds)."""
        now = time.monotonic()
        win = float(window_seconds)
        cutoff = now - win
        composite = (bucket, key)

        dq = self._buckets.get(composite)
        if dq is None:
            if len(self._buckets) >= self._max_keys:
                self._prune(now)
            dq = deque()
            self._buckets[composite] = dq
        self._windows[composite] = win

        while dq and dq[0] <= cutoff:
            dq.popleft()

        if len(dq) >= limit:
            retry_after = max(1, math.ceil((dq[0] + win) - now))
            return False, retry_after

        dq.append(now)
        return True, 0

    def _prune(self, now: float) -> None:
        stale = [
            k
            for k, dq in self._buckets.items()
            if not dq or dq[-1] <= now - max(600.0, self._windows.get(k, 600.0))
        ]
        for k in stale:
            self._buckets.pop(k, None)
            self._windows.pop(k, None)
        if len(self._buckets) >= self._max_keys:
            # Drop oldest inserted keys until under cap
            excess = len(self._buckets) - (self._max_keys // 2)
            for k in list(self._buckets.keys())[:excess]:
                self._buckets.pop(k, None)
                self._windows.pop(k, None)
