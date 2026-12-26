"""Unit and synthetic end-to-end tests for multi-format OCR parsing."""

from __future__ import annotations

import io

from PIL import Image, ImageDraw, ImageFont

from app.ocr import OcrBox, extract_identifier_token, extract_with_rapidocr, parse_ocr_boxes


def _box(x1: float, y: float, text: str, x2: float | None = None, h: float = 18.0, score: float = 0.98) -> OcrBox:
    return OcrBox(x_min=x1, y_min=y, x_max=x2 if x2 is not None else x1 + len(text) * 9, y_max=y + h, text=text, score=score)


def test_extract_identifier_token_variants() -> None:
    assert extract_identifier_token("AB12**56") == ("AB12**56", "AB12**56", False)
    assert extract_identifier_token("AB12*56") == ("AB12*56", "AB12**56", False)
    assert extract_identifier_token("AB12..56") == ("AB12..56", "AB12**56", False)
    assert extract_identifier_token('CD08""10') == ('CD08""10', "CD08**10", False)
    assert extract_identifier_token("A199**87") == ("A199**87", "A199**87", False)
    assert extract_identifier_token("CD 706460") == ("CD 706460", "CD70**60", True)
    assert extract_identifier_token("EF767566") == ("EF 767566", "EF76**66", True)
    assert extract_identifier_token("HELLO WORLD") is None


def test_parse_category_table() -> None:
    boxes = [
        _box(150, 60, "23-12-2026 notice"),
        _box(50, 140, "1"),
        _box(90, 140, "TEST ALPHA"),
        _box(280, 140, "AB12**34"),
        _box(380, 140, "AA"),
        _box(450, 140, "BB"),
        _box(50, 170, "2"),
        _box(90, 170, "TEST BETA"),
        _box(280, 170, "CD56**78"),
        _box(380, 170, "AA"),
        _box(450, 170, "CC"),
    ]
    res = parse_ocr_boxes(boxes, page_height=800)
    assert res.doc_type == "category_table"
    assert res.list_date == "23-12-2026"
    assert len(res.entries) == 2
    assert res.entries[0].normalized_name == "TEST ALPHA"
    assert res.entries[0].masked_identifier == "AB12**34"
    assert (res.entries[0].from_category, res.entries[0].to_category) == ("AA", "BB")
    assert res.entries[1].to_category == "CC"


def test_parse_id_table_and_adjacent_date() -> None:
    boxes = [
        _box(120, 40, "0q28.12.2026q9"),
        _box(50, 140, "91"),
        _box(90, 140, "SAMPLE ONE"),
        _box(320, 140, "CD12**34"),
        _box(50, 170, "92"),
        _box(90, 170, "SABE"),
        _box(320, 170, "AB56**78"),
    ]
    res = parse_ocr_boxes(boxes, page_height=800)
    assert res.doc_type == "id_table"
    assert res.list_date == "28-12-2026"
    assert [e.normalized_name for e in res.entries] == ["SAMPLE ONE", "SABE"]


def test_parse_dated_id_table_unmasked() -> None:
    boxes = [
        _box(50, 160, "1."),
        _box(90, 160, "ITEM ONE"),
        _box(260, 160, "CD 706460"),
        _box(370, 160, "7/12/ 2026"),
        _box(50, 190, "2."),
        _box(90, 190, "ITEM TWO"),
        _box(260, 190, "EF 484228"),
        _box(370, 190, "7/12/ 2026"),
    ]
    res = parse_ocr_boxes(boxes, page_height=800)
    assert res.doc_type == "dated_id_table"
    assert len(res.entries) == 2
    assert res.entries[0].masked_identifier == "CD70**60"
    assert res.entries[1].masked_identifier == "EF48**28"


def test_parse_numbered_list_without_space_after_dot() -> None:
    boxes = [
        _box(60, 120, "13.ALPHA PERSON"),
        _box(60, 170, "14.BETA PERSON"),
        _box(60, 220, "24.GAMMA PERSON"),
        _box(250, 245, "GH75**63"),
    ]
    res = parse_ocr_boxes(boxes, page_height=800)
    assert res.doc_type == "numbered_list"
    assert len(res.entries) == 3
    assert res.entries[0].normalized_name == "ALPHA PERSON"
    assert res.entries[0].masked_identifier is None
    assert res.entries[2].normalized_name == "GAMMA PERSON"
    assert res.entries[2].masked_identifier == "GH75**63"


def test_non_list_notice_returns_zero_entries() -> None:
    boxes = [
        _box(120, 60, "Official Notice of the Central Office"),
        _box(180, 90, "Document Summary"),
        _box(60, 180, "1. Please bring your original document and copy."),
        _box(60, 230, "2. Office hours are 9:30 AM to 11:30 AM."),
    ]
    res = parse_ocr_boxes(boxes, page_height=800)
    assert res.doc_type == "non_list"
    assert res.entries == []


def test_synthetic_table_image_end_to_end_rapidocr() -> None:
    img = Image.new("RGB", (760, 360), "white")
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 20)
    except OSError:
        font = ImageFont.load_default()

    draw.rectangle((30, 25, 730, 320), outline="black", width=2)
    draw.text((220, 45), "Schedule: 15-01-2027", fill="black", font=font)

    rows = [
        ("1", "TEST ALPHA", "AB12**34", "AA", "BB"),
        ("2", "TEST BETA", "CD56**78", "AA", "BB"),
        ("3", "TEST GAMMA", "EF90**12", "AA", "CC"),
    ]
    col_x = [50, 110, 360, 535, 635]
    y = 115
    draw.line((30, 95, 730, 95), fill="black", width=2)
    for row in rows:
        for cx, cell in zip(col_x, row):
            draw.text((cx, y), cell, fill="black", font=font)
        draw.line((30, y + 40, 730, y + 40), fill="black", width=1)
        y += 58

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    res = extract_with_rapidocr(buf.getvalue())

    assert res.doc_type == "category_table"
    assert res.list_date == "15-01-2027"
    assert len(res.entries) == 3
    names = [e.normalized_name.replace(" ", "") for e in res.entries]
    assert names == ["TESTALPHA", "TESTBETA", "TESTGAMMA"]
    assert [e.masked_identifier for e in res.entries] == ["AB12**34", "CD56**78", "EF90**12"]


def test_should_use_gemini_fallback_rules() -> None:
    from app.ocr import ExtractedEntry, OcrPageResult, should_use_gemini_fallback

    empty = OcrPageResult(doc_type="non_list", list_date=None, entries=[])
    assert should_use_gemini_fallback(empty, image_index=0, total_images=5) is False
    assert should_use_gemini_fallback(empty, image_index=1, total_images=5) is True
    assert should_use_gemini_fallback(empty, image_index=0, total_images=1) is True

    def _entry(conf: float = 0.96, lt: str = "id_table") -> ExtractedEntry:
        return ExtractedEntry(
            row_number=1,
            raw_name="TEST ALPHA",
            normalized_name="TEST ALPHA",
            raw_identifier="AB12**34",
            masked_identifier="AB12**34",
            list_type=lt,
            confidence=conf,
        )

    small = OcrPageResult(doc_type="id_table", list_date=None, entries=[_entry() for _ in range(5)])
    assert should_use_gemini_fallback(small, image_index=1, total_images=3) is True

    numbered = OcrPageResult(
        doc_type="numbered_list",
        list_date=None,
        entries=[_entry(lt="numbered_list") for _ in range(15)],
    )
    assert should_use_gemini_fallback(numbered, image_index=1, total_images=3) is True

    low_conf = OcrPageResult(doc_type="id_table", list_date=None, entries=[_entry(conf=0.72) for _ in range(15)])
    assert should_use_gemini_fallback(low_conf, image_index=1, total_images=3) is True

    clean_big = OcrPageResult(doc_type="id_table", list_date=None, entries=[_entry(conf=0.95) for _ in range(15)])
    assert should_use_gemini_fallback(clean_big, image_index=1, total_images=3) is False


async def test_extract_with_gemini_header_pdf_and_category_normalization(monkeypatch) -> None:
    import json

    import httpx

    from app.ocr import extract_with_gemini

    captured: dict[str, object] = {}

    class _FakeResp:
        status_code = 200

        def __init__(self) -> None:
            self.headers: dict[str, str] = {}

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, object]:
            return {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": json.dumps({
                                        "doc_type": "dated_id_table",
                                        "list_date": "10-01-2027",
                                        "entries": [
                                            {
                                                "row_number": 1,
                                                "name": "TEST ALPHA",
                                                "identifier": "AB 123456",
                                                "from_category": "AA",
                                                "to_category": "BB",
                                            }
                                        ],
                                    })
                                }
                            ]
                        }
                    }
                ]
            }

    async def _fake_post(self, url, headers=None, json=None, **kwargs):
        captured["url"] = url
        captured["headers"] = headers
        captured["payload"] = json
        return _FakeResp()

    monkeypatch.setattr(httpx.AsyncClient, "post", _fake_post)
    res = await extract_with_gemini(b"%PDF-1.4", api_key="secret-k", model="gemini-3.1-flash-lite", mime_type="application/pdf")
    assert "?key=" not in str(captured["url"])
    assert captured["headers"] == {"x-goog-api-key": "secret-k"}
    payload = captured["payload"]
    assert isinstance(payload, dict)
    inline = payload["contents"][0]["parts"][1]["inline_data"]
    assert inline["mime_type"] == "application/pdf"
    assert res.doc_type == "category_table"
    assert res.entries[0].masked_identifier == "AB12**56"
    assert res.entries[0].list_type == "category_table"


async def test_extract_entries_hybrid_mode_and_fallback(monkeypatch) -> None:
    import pytest

    from app import ocr

    def _entry(conf: float = 0.96) -> ocr.ExtractedEntry:
        return ocr.ExtractedEntry(
            row_number=1,
            raw_name="TEST ALPHA",
            normalized_name="TEST ALPHA",
            raw_identifier="AB12**34",
            masked_identifier="AB12**34",
            list_type="id_table",
            confidence=conf,
        )

    gemini_calls = 0

    async def _fake_gemini(image_bytes, api_key, model="gemini-3.1-flash-lite", mime_type="image/jpeg", caption_context=""):
        nonlocal gemini_calls
        gemini_calls += 1
        return ocr.OcrPageResult(
            doc_type="id_table",
            list_date="11-01-2027",
            entries=[_entry(0.99)],
            ocr_engine=f"gemini:{model}",
        )

    monkeypatch.setattr(ocr, "extract_with_gemini", _fake_gemini)

    # High-confidence large RapidOCR result -> Gemini is NOT called
    monkeypatch.setattr(
        ocr,
        "extract_with_rapidocr",
        lambda b: ocr.OcrPageResult(doc_type="id_table", list_date="11-01-2027", entries=[_entry() for _ in range(12)]),
    )
    res_big = await ocr.extract_entries_from_image(
        b"img", provider="hybrid", gemini_api_key="k", image_index=1, total_images=3
    )
    assert res_big.ocr_engine == "rapidocr"
    assert gemini_calls == 0

    # Small RapidOCR result -> escalates to Gemini
    monkeypatch.setattr(
        ocr,
        "extract_with_rapidocr",
        lambda b: ocr.OcrPageResult(doc_type="id_table", list_date="11-01-2027", entries=[_entry() for _ in range(3)]),
    )
    res_small = await ocr.extract_entries_from_image(
        b"img", provider="hybrid", gemini_api_key="k", image_index=0, total_images=1
    )
    assert res_small.ocr_engine == "gemini:gemini-3.1-flash-lite"
    assert gemini_calls == 1

    # PDF without API key raises ValueError
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        await ocr.extract_entries_from_image(b"%PDF", provider="rapidocr", gemini_api_key=None, mime_type="application/pdf")

    # Hybrid fallback failure gracefully returns RapidOCR result
    async def _failing_gemini(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(ocr, "extract_with_gemini", _failing_gemini)
    res_fallback = await ocr.extract_entries_from_image(
        b"img", provider="hybrid", gemini_api_key="k", image_index=0, total_images=1
    )
    assert res_fallback.ocr_engine == "rapidocr"
    assert len(res_fallback.entries) == 3


async def test_extract_with_gemini_includes_caption_context(monkeypatch) -> None:
    import json

    import httpx

    from app.ocr import extract_with_gemini

    captured_prompt = ""

    class _FakeResp:
        status_code = 200

        def __init__(self) -> None:
            self.headers: dict[str, str] = {}

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, object]:
            return {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": json.dumps({
                                        "doc_type": "non_list",
                                        "list_date": None,
                                        "entries": [],
                                    })
                                }
                            ]
                        }
                    }
                ]
            }

    async def _fake_post(self, url, headers=None, json=None, **kwargs):
        nonlocal captured_prompt
        captured_prompt = json["contents"][0]["parts"][0]["text"]
        return _FakeResp()

    monkeypatch.setattr(httpx.AsyncClient, "post", _fake_post)
    res = await extract_with_gemini(
        b"fake",
        api_key="k",
        model="gemini-3.1-flash-lite",
        caption_context="Unclaimed lost and found items notice",
    )
    assert res.doc_type == "non_list"
    assert res.entries == []
    assert "Unclaimed lost and found items notice" in captured_prompt
    assert "unclaimed-property" in captured_prompt


