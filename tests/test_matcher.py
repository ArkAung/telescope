"""Unit tests for name/identifier normalization, auto-masking, and fuzzy matching."""

from __future__ import annotations

from app.matcher import (
    identifier_distance,
    match_subscription,
    name_similarity,
    normalize_identifier,
    normalize_name,
)


def test_normalize_name() -> None:
    assert normalize_name("  alex   morgan-lee! ") == "ALEX MORGAN LEE"
    assert normalize_name("Sam  Doe") == "SAM DOE"
    assert normalize_name("") == ""


def test_normalize_identifier_variants() -> None:
    assert normalize_identifier("AB1256") == "AB12**56"
    assert normalize_identifier("AB12 56") == "AB12**56"
    assert normalize_identifier("AB12-56") == "AB12**56"
    assert normalize_identifier("A19987") == "A199**87"
    assert normalize_identifier("AB123456") == "AB12**56"
    assert normalize_identifier("CD 706460") == "CD70**60"
    assert normalize_identifier("AB12**56") == "AB12**56"
    assert normalize_identifier("ab12xx56") == "AB12**56"
    assert normalize_identifier("A199**87") == "A199**87"
    assert normalize_identifier("EF-1234-56") == "EF12**56"
    assert normalize_identifier("") is None
    assert normalize_identifier("   ") is None
    assert normalize_identifier("BAD") is None
    assert normalize_identifier("ABCDEF") is None


def test_identifier_distance_confusable_folding() -> None:
    assert identifier_distance("AB12**56", "AB12**56") == 0
    assert identifier_distance("CD02**04", "CDO2**O4") == 0
    assert identifier_distance("EF32**86", "E132**86") == 1
    assert identifier_distance("EF32**86", "EF32**85") == 1
    assert identifier_distance("AB12**34", "GH99**88") >= 3


def test_name_similarity_handles_collapsed_spaces() -> None:
    assert name_similarity("ALPHA BETA GAMMA", "ALPHABETAGAMMA") == 1.0
    assert name_similarity("DELTA EPSILON", "DELTA EPSILON") == 1.0
    assert name_similarity("JOHN SMITH", "JANE DOE") < 0.5


def test_match_exact_identifier_and_collapsed_name() -> None:
    sub = {"name": "ALPHA BETA", "normalized_name": "ALPHA BETA", "masked_identifier": "AB12**34"}
    entry = {"raw_name": "ALPHABETA", "normalized_name": "ALPHABETA", "masked_identifier": "AB12**34"}
    res = match_subscription(sub, entry)
    assert res is not None
    assert res.identifier_distance == 0
    assert res.reason == "exact_identifier_and_name"


def test_match_exact_identifier_and_minor_name_typo() -> None:
    sub = {"name": "CHARLIE DELTA", "normalized_name": "CHARLIE DELTA", "masked_identifier": "CD56**78"}
    entry = {"raw_name": "CHARL1E DELTA", "normalized_name": "CHARL E DELTA", "masked_identifier": "CD56**78"}
    res = match_subscription(sub, entry)
    assert res is not None
    assert res.identifier_distance == 0


def test_match_confusable_identifier() -> None:
    sub = {"name": "ECHO FOXTROT", "normalized_name": "ECHO FOXTROT", "masked_identifier": "CD02**04"}
    entry = {"raw_name": "ECHO FOXTROT", "normalized_name": "ECHO FOXTROT", "masked_identifier": "CDO2**O4"}
    res = match_subscription(sub, entry)
    assert res is not None
    assert res.identifier_distance == 0


def test_match_one_char_identifier_diff_requires_strong_name() -> None:
    sub = {"name": "VICTOR WHISKEY", "normalized_name": "VICTOR WHISKEY", "masked_identifier": "EF32**86"}
    strong_entry = {"raw_name": "VICTOR WHISKEY", "normalized_name": "VICTOR WHISKEY", "masked_identifier": "EF32**85"}
    weak_entry = {"raw_name": "VICTOR XRAY", "normalized_name": "VICTOR XRAY", "masked_identifier": "EF32**85"}
    assert match_subscription(sub, strong_entry) is not None
    assert match_subscription(sub, weak_entry) is None


def test_match_name_only_subscription_and_unidentified_list() -> None:
    name_only_sub = {"name": "SIERRA TANGO", "normalized_name": "SIERRA TANGO", "masked_identifier": None}
    entry = {"raw_name": "SIERRA TANGO", "normalized_name": "SIERRA TANGO", "masked_identifier": "AB88**11"}
    res = match_subscription(name_only_sub, entry)
    assert res is not None
    assert res.reason == "name_only_match"

    sub_with_id = {"name": "SIERRA TANGO", "normalized_name": "SIERRA TANGO", "masked_identifier": "AB88**11"}
    no_id_entry = {"raw_name": "SIERRA TANGO", "normalized_name": "SIERRA TANGO", "masked_identifier": None}
    res2 = match_subscription(sub_with_id, no_id_entry)
    assert res2 is not None
    assert res2.reason == "name_only_list_match"

    non_match = {"raw_name": "UNIFORM ZULU", "normalized_name": "UNIFORM ZULU", "masked_identifier": "AB88**11"}
    assert match_subscription(sub_with_id, non_match) is None
