"""Normalization, privacy identifier masking, and fuzzy matching for extracted entries."""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

# OCR confusable folding for identifier character comparisons
_CONFUSABLE_MAP = str.maketrans({
    "O": "0",
    "Q": "0",
    "I": "1",
    "L": "1",
    "S": "5",
    "B": "8",
    "Z": "2",
})

_NON_ALPHA_SPACE_RE = re.compile(r"[^A-Z\s]+")
_MULTI_SPACE_RE = re.compile(r"\s+")
_ID_MASK_RE = re.compile(r"^([A-Z0-9]{4})[\*X\.\'\"~\-\+_]{1,4}([A-Z0-9]{2})$")
_ID_PARTIAL_RE = re.compile(r"^([A-Z][A-Z0-9]\d{2})(\d{2})$")
_ID_FULL_RE = re.compile(r"^([A-Z0-9]{4})[A-Z0-9]{1,3}([A-Z0-9]{2})$")


def normalize_name(name: str) -> str:
    """Uppercase, strip punctuation, and collapse whitespace."""
    cleaned = _NON_ALPHA_SPACE_RE.sub(" ", (name or "").upper())
    return _MULTI_SPACE_RE.sub(" ", cleaned).strip()


def normalize_identifier(raw: str | None) -> str | None:
    """Convert a partial, masked, or full alphanumeric ID into canonical XXXX**XX form.

    Examples:
        "AB1256"     -> "AB12**56"  (6-char partial: first 2 chars + 2 digits + last 2 digits)
        "AB12 56"    -> "AB12**56"
        "AB12-56"    -> "AB12**56"
        "A19987"     -> "A199**87"
        "AB12**56"   -> "AB12**56"
        "ab12xx56"   -> "AB12**56"
        "A199**87"   -> "A199**87"
        "AB123456"   -> "AB12**56"  (full input auto-masked immediately)
        "CD 706460"  -> "CD70**60"
    """
    if not raw:
        return None
    compact = re.sub(r"[\s\-_/]+", "", raw.strip().upper())
    if not compact:
        return None

    m = _ID_MASK_RE.match(compact)
    if m:
        prefix, suffix = m.group(1), m.group(2)
        return f"{prefix}**{suffix}"

    m_partial = _ID_PARTIAL_RE.match(compact)
    if m_partial:
        prefix, suffix = m_partial.group(1), m_partial.group(2)
        return f"{prefix}**{suffix}"

    m_full = _ID_FULL_RE.match(compact)
    if m_full and 7 <= len(compact) <= 9:
        prefix, suffix = m_full.group(1), m_full.group(2)
        return f"{prefix}**{suffix}"

    return None


def _visible_identifier_chars(masked: str) -> str:
    return masked.replace("*", "").upper()


def identifier_distance(id1: str, id2: str) -> int:
    """Compare the 6 visible chars of two masked identifiers with OCR-confusable folding."""
    a = _visible_identifier_chars(id1).translate(_CONFUSABLE_MAP)
    b = _visible_identifier_chars(id2).translate(_CONFUSABLE_MAP)
    if len(a) != 6 or len(b) != 6:
        return 99
    return sum(1 for ch1, ch2 in zip(a, b) if ch1 != ch2)


def name_similarity(n1: str, n2: str) -> float:
    """Compute OCR-tolerant similarity between two normalized English names."""
    a = normalize_name(n1)
    b = normalize_name(n2)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0

    a_compact = a.replace(" ", "")
    b_compact = b.replace(" ", "")

    sm_spaced = SequenceMatcher(None, a, b)
    ratio_spaced = sm_spaced.ratio() if sm_spaced.quick_ratio() >= 0.65 else 0.0

    sm_compact = SequenceMatcher(None, a_compact, b_compact)
    ratio_compact = sm_compact.ratio() if sm_compact.quick_ratio() >= 0.65 else 0.0

    tokens_a = set(a.split())
    tokens_b = set(b.split())
    token_overlap = (
        len(tokens_a & tokens_b) / max(len(tokens_a), len(tokens_b))
        if tokens_a and tokens_b
        else 0.0
    )

    return max(ratio_spaced, ratio_compact, 0.5 * ratio_spaced + 0.5 * token_overlap)


@dataclass
class MatchResult:
    score: float
    identifier_distance: int | None
    reason: str


def match_subscription(subscription: dict[str, Any], entry: dict[str, Any]) -> MatchResult | None:
    """Determine whether an extracted entry matches a user's alert subscription."""
    sub_name = normalize_name(subscription.get("normalized_name") or subscription.get("name", ""))
    entry_name = normalize_name(entry.get("normalized_name") or entry.get("raw_name", ""))
    if not sub_name or not entry_name:
        return None

    sub_id = normalize_identifier(subscription.get("masked_identifier"))
    entry_id = normalize_identifier(entry.get("masked_identifier"))

    if sub_id:
        if entry_id:
            # Check identifier distance before expensive fuzzy name matching
            dist = identifier_distance(sub_id, entry_id)
            if dist > 1:
                return None
            sim = name_similarity(sub_name, entry_name)
            if dist == 0 and sim >= 0.70:
                return MatchResult(
                    score=round(0.6 + 0.4 * sim, 4),
                    identifier_distance=0,
                    reason="exact_identifier_and_name",
                )
            if dist == 1 and sim >= 0.90:
                return MatchResult(
                    score=round(0.5 + 0.4 * sim, 4),
                    identifier_distance=1,
                    reason="fuzzy_identifier_and_strong_name",
                )
            return None
        # Entry has no identifier (e.g. name-only numbered list)
        sim = name_similarity(sub_name, entry_name)
        if sim >= 0.94:
            return MatchResult(
                score=round(sim, 4),
                identifier_distance=None,
                reason="name_only_list_match",
            )
        return None

    # Subscription has no identifier (name-only watch)
    sim = name_similarity(sub_name, entry_name)
    if sim >= 0.92:
        return MatchResult(
            score=round(sim, 4),
            identifier_distance=None,
            reason="name_only_match",
        )
    return None
