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
