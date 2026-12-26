"""Multi-format OCR and geometric table/list parser for scanned document images."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import logging
import re
import statistics
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.matcher import normalize_identifier, normalize_name

logger = logging.getLogger(__name__)


def compute_image_sha256(image_bytes: bytes) -> str:
    """Return the hex SHA-256 digest for image deduplication and hash caching."""
    return hashlib.sha256(image_bytes).hexdigest()

# Lazily initialized RapidOCR singleton
_rapid_ocr_instance: Any = None


def _get_rapid_ocr() -> Any:
    global _rapid_ocr_instance
    if _rapid_ocr_instance is None:
        from rapidocr_onnxruntime import RapidOCR

        _rapid_ocr_instance = RapidOCR()
    return _rapid_ocr_instance


@dataclass
class OcrBox:
    x_min: float
    y_min: float
    x_max: float
    y_max: float
    text: str
    score: float

    @property
    def y_center(self) -> float:
        return (self.y_min + self.y_max) / 2.0

    @property
    def height(self) -> float:
        return max(1.0, self.y_max - self.y_min)


@dataclass
class ExtractedEntry:
    row_number: int | None
    raw_name: str
    normalized_name: str
    raw_identifier: str | None
    masked_identifier: str | None
    from_category: str | None = None
    to_category: str | None = None
    list_date: str | None = None
    list_type: str = "unknown"
    confidence: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "row_number": self.row_number,
            "raw_name": self.raw_name,
            "normalized_name": self.normalized_name,
            "raw_identifier": self.raw_identifier,
            "masked_identifier": self.masked_identifier,
            "from_category": self.from_category,
            "to_category": self.to_category,
            "list_date": self.list_date,
            "list_type": self.list_type,
            "confidence": round(self.confidence, 4),
        }


@dataclass
class OcrPageResult:
    doc_type: str
    list_date: str | None
    entries: list[ExtractedEntry] = field(default_factory=list)
    raw_text_lines: list[str] = field(default_factory=list)
    ocr_engine: str = "rapidocr"


# ── Regexes & Cleaning Helpers ──────────────────────────────────────────────

_DATE_RE = re.compile(r"(?<!\d)(\d{1,2})\s*[-./]\s*(\d{1,2})\s*[-./]\s*(20\d{2})(?!\d)")
_CATEGORY_CODE_RE = re.compile(r"^[A-Z]{2}$")
_CATEGORY_NOISE = {"NO", "ID", "TO", "BY", "OF", "IN", "ON", "OR", "AT", "AS", "IS", "AN", "IF", "OK"}
_ROW_NUM_RE = re.compile(r"^(\d{1,3})[.\)]?$")
_NUMBERED_LINE_RE = re.compile(r"^\s*(\d{1,3})[.\)]\s*([A-Za-z][A-Za-z\s.'\-]{1,60})$")

# OCR digit confusion fixer for positions expected to be digits
_DIGIT_FIX = str.maketrans({
    "O": "0",
    "o": "0",
    "Q": "0",
    "I": "1",
    "l": "1",
    "|": "1",
    "S": "5",
    "B": "8",
    "Z": "2",
    "G": "6",
})

# Masked identifier OCR variants: e.g. AB12**56, AB12*56, AB12..56, AB12 56, A199**87, AB12''56
_MASKED_ID_RE = re.compile(
    r"^\s*([A-Za-z0-9]{4})[\*\.\'\"~`\-+_\s,;:°•·xX#]{0,4}([0-9OoQIl|SBZG]{2})\s*$"
)
# Unmasked 2-char prefix + 6-digit ID: e.g. AB 123456, CD767566
_UNMASKED_ID_RE = re.compile(
    r"^\s*([A-Za-z][A-Za-z0-9])\s*([0-9OoQIl|SBZG]{6})\s*$"
)

# Stop words that must not be treated as person names in cover pages or table headers
_NAME_STOPWORDS = {
    "NOTICE",
    "ANNOUNCEMENT",
    "SERIAL",
    "NUMBER",
    "TYPE",
    "DATE",
    "REMARK",
    "NAME",
    "OTHER",
    "CARD",
    "DATA",
    "COPY",
    "COPPY",
    "REPUBLIC",
    "UNION",
    "OFFICE",
    "OFFICIAL",
    "DOCUMENT",
    "LIST",
    "PAGE",
    "WHATSAPP",
}


def _clean_ocr_id_prefix(prefix: str) -> str | None:
    p = prefix.upper()
    if len(p) != 4:
        return None
    if not p[0].isalpha() or not p[1].isalnum():
        return None
    pos23 = p[2:].translate(_DIGIT_FIX)
    if not pos23.isdigit():
        return None
    return f"{p[0]}{p[1]}{pos23}"


def _clean_ocr_id_suffix(suffix: str) -> str | None:
    s = suffix.translate(_DIGIT_FIX)
    if len(s) == 2 and s.isdigit():
        return s
    return None


def extract_identifier_token(text: str) -> tuple[str, str, bool] | None:
    """Return (raw_identifier, canonical_masked_identifier, is_unmasked) or None."""
    cleaned = text.strip().strip("|[](){}")
    if not cleaned:
        return None

    # Check unmasked 2-char prefix + 6 digits (e.g. "CD 706460")
    m_full = _UNMASKED_ID_RE.match(cleaned)
    if m_full:
        head = m_full.group(1).upper()
        digits = m_full.group(2).translate(_DIGIT_FIX)
        if digits.isdigit() and len(digits) == 6:
            masked = f"{head}{digits[:2]}**{digits[-2:]}"
            return f"{head} {digits}", masked, True

    compact_candidates = [cleaned]
    if " " in cleaned:
        parts = cleaned.split()
        if len(parts) >= 2:
            compact_candidates.append(" ".join(parts[-2:]))

    for cand in compact_candidates:
        m = _MASKED_ID_RE.match(cand)
        if m:
            raw_prefix, raw_suffix = m.group(1), m.group(2)
            sep = cand[len(raw_prefix) : len(cand) - len(raw_suffix)]
            if not sep and len(cand) == 6:
                continue
            prefix = _clean_ocr_id_prefix(raw_prefix)
            suffix = _clean_ocr_id_suffix(raw_suffix)
            if prefix and suffix:
                return cleaned, f"{prefix}**{suffix}", False

        # Fallback: extract masked substring
        sub_m = re.search(
            r"([A-Za-z][A-Za-z0-9][0-9OoQIl|SBZG]{2})[\*\.\'\"~`\-+_\s,;:°•·]{1,4}([0-9OoQIl|SBZG]{2})",
            cand,
        )
        if sub_m:
            prefix = _clean_ocr_id_prefix(sub_m.group(1))
            suffix = _clean_ocr_id_suffix(sub_m.group(2))
            if prefix and suffix:
                return sub_m.group(0).strip(), f"{prefix}**{suffix}", False

    return None


def extract_list_date(boxes: list[OcrBox], page_height: float) -> str | None:
    """Scan top 30% of image boxes for a date like 23-12-2026 or 28.12.2026."""
    cutoff = page_height * 0.30
    top_text = " ".join(b.text for b in sorted(boxes, key=lambda x: (x.y_center, x.x_min)) if b.y_center <= cutoff)
    m = _DATE_RE.search(top_text)
    if m:
        day, month, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= day <= 31 and 1 <= month <= 12:
            return f"{day:02d}-{month:02d}-{year}"
    return None


def clean_name_text(raw: str) -> str:
    """Keep clean ASCII name characters and collapse whitespace."""
    s = re.sub(r"^\s*\d{1,3}[.\)\s]+", "", raw)
    s = re.sub(r"[^A-Za-z\s'\-]", " ", s)
    s = re.sub(r"\s+", " ", s).strip(" '-")
    return s.upper()


def is_valid_english_name(name: str, strict_stopwords: bool = True) -> bool:
    norm = normalize_name(name)
    if len(norm) < 3 or len(norm) > 60:
        return False
    tokens = norm.split()
    if len(tokens) > 8:
        return False
    if not any(len(t) >= 2 for t in tokens):
        return False
    if strict_stopwords and any(t in _NAME_STOPWORDS for t in tokens):
        return False
    return not (len(tokens) == 1 and len(tokens[0]) < 4)


def cluster_boxes_into_rows(boxes: list[OcrBox]) -> list[list[OcrBox]]:
    """Group OCR boxes into horizontal rows using median box height tolerance."""
    if not boxes:
        return []

    heights = [b.height for b in boxes if b.height >= 4]
    median_h = statistics.median(heights) if heights else 16.0
    y_tol = max(6.0, 0.55 * median_h)

    sorted_boxes = sorted(boxes, key=lambda b: b.y_center)
    rows: list[list[OcrBox]] = []
    row_centers: list[float] = []

    for box in sorted_boxes:
        placed = False
        for i in range(len(rows) - 1, -1, -1):
            if abs(box.y_center - row_centers[i]) <= y_tol:
                rows[i].append(box)
                row_centers[i] = sum(b.y_center for b in rows[i]) / len(rows[i])
                placed = True
                break
        if not placed:
            rows.append([box])
            row_centers.append(box.y_center)

    for row in rows:
        row.sort(key=lambda b: b.x_min)
    return rows


def parse_ocr_boxes(boxes: list[OcrBox], page_height: float = 800.0, ocr_engine: str = "rapidocr") -> OcrPageResult:
    """Parse structured name/identifier entries from OCR bounding boxes across table and list layouts."""
    if not boxes:
        return OcrPageResult(
            doc_type="non_list",
            list_date=None,
            entries=[],
            raw_text_lines=[],
            ocr_engine=ocr_engine,
        )

    list_date = extract_list_date(boxes, page_height)
    rows = cluster_boxes_into_rows(boxes)
    raw_lines = [" | ".join(b.text for b in r) for r in rows]

    # ── Pass 1: Tabular lists with identifier column ────────────────────────
    table_entries: list[ExtractedEntry] = []
    has_category_cols = False
    has_unmasked = False
    has_inline_date_col = False

    for row in rows:
        id_idx = None
        id_info = None
        for idx, box in enumerate(row):
            info = extract_identifier_token(box.text)
            if info:
                id_idx = idx
                id_info = info
                break

        if id_idx is None or id_info is None:
            continue

        raw_id, masked_id, is_unmasked = id_info
        id_box = row[id_idx]

        left_boxes = row[:id_idx]
        right_boxes = row[id_idx + 1 :]

        row_num: int | None = None
        name_boxes = list(left_boxes)
        if name_boxes:
            first_txt = name_boxes[0].text.strip()
            m_num = _ROW_NUM_RE.match(first_txt)
            if m_num:
                row_num = int(m_num.group(1))
                name_boxes = name_boxes[1:]
            else:
                m_lead = re.match(r"^(\d{1,3})[.\)\s]+(.+)$", first_txt)
                if m_lead:
                    row_num = int(m_lead.group(1))
                    remainder = m_lead.group(2).strip()
                    name_boxes = [
                        OcrBox(
                            x_min=name_boxes[0].x_min,
                            y_min=name_boxes[0].y_min,
                            x_max=name_boxes[0].x_max,
                            y_max=name_boxes[0].y_max,
                            text=remainder,
                            score=name_boxes[0].score,
                        ),
                        *name_boxes[1:],
                    ]

        raw_name_joined = " ".join(b.text for b in name_boxes)
        raw_name = clean_name_text(raw_name_joined)
        if not is_valid_english_name(raw_name, strict_stopwords=True):
            continue

        # Parse optional 2-letter category codes and inline dates to the right of the ID column
        categories_found: list[str] = []
        row_date: str | None = list_date
        for rb in right_boxes:
            tok = rb.text.strip().upper().replace("0", "O")
            if _CATEGORY_CODE_RE.match(tok) and tok not in _CATEGORY_NOISE:
                categories_found.append(tok)
            else:
                dm = _DATE_RE.search(rb.text)
                if dm:
                    d, mo, yr = int(dm.group(1)), int(dm.group(2)), int(dm.group(3))
                    if 1 <= d <= 31 and 1 <= mo <= 12:
                        row_date = f"{d:02d}-{mo:02d}-{yr}"
                        has_inline_date_col = True

        from_category = categories_found[0] if len(categories_found) >= 1 else None
        to_category = categories_found[1] if len(categories_found) >= 2 else None
        if from_category or to_category:
            has_category_cols = True
        if is_unmasked:
            has_unmasked = True

        scores = [id_box.score] + [b.score for b in name_boxes]
        avg_conf = sum(scores) / len(scores) if scores else 0.0

        table_entries.append(
            ExtractedEntry(
                row_number=row_num,
                raw_name=raw_name,
                normalized_name=normalize_name(raw_name),
                raw_identifier=raw_id,
                masked_identifier=masked_id,
                from_category=from_category,
                to_category=to_category,
                list_date=row_date,
                confidence=avg_conf,
            )
        )

    if len(table_entries) >= 2:
        if has_category_cols:
            doc_type = "category_table"
        elif has_unmasked or has_inline_date_col:
            doc_type = "dated_id_table"
        else:
            doc_type = "id_table"
        for e in table_entries:
            e.list_type = doc_type
        return OcrPageResult(
            doc_type=doc_type,
            list_date=list_date,
            entries=table_entries,
            raw_text_lines=raw_lines,
            ocr_engine=ocr_engine,
        )

    # ── Pass 2: Borderless numbered uppercase name lists ────────────────────
    median_h = statistics.median([b.height for b in boxes]) if boxes else 16.0
    list_entries: list[ExtractedEntry] = []

    for r_idx, row in enumerate(rows):
        row_y = sum(b.y_center for b in row) / len(row)
        first_text = row[0].text.strip()
        row_num = None
        name_part = ""

        m_num_only = _ROW_NUM_RE.match(first_text)
        if m_num_only and len(row) >= 2:
            row_num = int(m_num_only.group(1))
            name_part = row[1].text.strip()
        else:
            m_inline = _NUMBERED_LINE_RE.match(first_text)
            if m_inline:
                row_num = int(m_inline.group(1))
                name_part = m_inline.group(2).strip()

        if row_num is None:
            continue

        # Accept predominantly uppercase Latin names (reject non-Latin script OCR noise and prose)
        if not re.match(r"^[A-Za-z][A-Za-z\s.'\-]+$", name_part):
            continue
        cleaned_name = clean_name_text(name_part)
        if not is_valid_english_name(cleaned_name, strict_stopwords=True):
            continue
        if len(cleaned_name.split()) > 5:
            continue
        if sum(1 for c in name_part if c.islower()) > 2:
            continue

        # Look for an optional identifier token on this row or within the next 2 nearby rows
        raw_id = None
        masked_id = None
        for b in row:
            info = extract_identifier_token(b.text)
            if info:
                raw_id, masked_id, _ = info
                break
        if not masked_id:
            for look_idx in range(r_idx + 1, min(len(rows), r_idx + 3)):
                next_row = rows[look_idx]
                next_y = sum(b.y_center for b in next_row) / len(next_row)
                if next_y - row_y > 3.0 * median_h:
                    break
                if _ROW_NUM_RE.match(next_row[0].text.strip()) or _NUMBERED_LINE_RE.match(next_row[0].text.strip()):
                    break
                for b in next_row:
                    info = extract_identifier_token(b.text)
                    if info:
                        raw_id, masked_id, _ = info
                        break
                if masked_id:
                    break

        avg_conf = sum(b.score for b in row[:2]) / min(len(row), 2)
        list_entries.append(
            ExtractedEntry(
                row_number=row_num,
                raw_name=cleaned_name,
                normalized_name=normalize_name(cleaned_name),
                raw_identifier=raw_id,
                masked_identifier=masked_id,
                list_date=list_date,
                list_type="numbered_list",
                confidence=avg_conf,
            )
        )

    if len(list_entries) >= 2:
        return OcrPageResult(
            doc_type="numbered_list",
            list_date=list_date,
            entries=list_entries,
            raw_text_lines=raw_lines,
            ocr_engine=ocr_engine,
        )

    return OcrPageResult(
        doc_type="non_list",
        list_date=list_date,
        entries=[],
        raw_text_lines=raw_lines,
        ocr_engine=ocr_engine,
    )


def preprocess_image(image_bytes: bytes, scale: float = 1.0, autocontrast: bool = False) -> tuple[Any, int]:
    """Load image bytes and optionally upscale + normalize contrast for small scans."""
    import numpy as np
    from PIL import Image, ImageOps

    img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    if scale != 1.0 and max(img.size) < 1600:
        new_size = (int(img.width * scale), int(img.height * scale))
        img = img.resize(new_size, Image.Resampling.LANCZOS)
    if autocontrast:
        img = ImageOps.autocontrast(img, cutoff=1)
    arr = np.array(img)
    return arr, img.height


def extract_with_rapidocr(image_bytes: bytes, scale: float = 1.0, autocontrast: bool = False) -> OcrPageResult:
    """Run local RapidOCR on an image and parse structured entries."""
    import numpy as np
    from PIL import Image

    arr, height = preprocess_image(image_bytes, scale=scale, autocontrast=autocontrast)
    ocr = _get_rapid_ocr()
    # Disable angle classifier: portrait document scans are upright and cls can flip short ID cells
    raw_result, _ = ocr(arr, use_cls=False)
    boxes: list[OcrBox] = []
    if raw_result:
        for item in raw_result:
            quad, text, score = item[0], str(item[1]), float(item[2])
            xs = [pt[0] for pt in quad]
            ys = [pt[1] for pt in quad]
            boxes.append(
                OcrBox(
                    x_min=min(xs),
                    y_min=min(ys),
                    x_max=max(xs),
                    y_max=max(ys),
                    text=text,
                    score=score,
                )
            )
    result = parse_ocr_boxes(boxes, page_height=float(height), ocr_engine="rapidocr")

    # Retry top 20% with sensitive detection if a list header date was missed
    if result.entries and result.list_date is None and result.doc_type in ("category_table", "id_table"):
        img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
        crop = img.crop((0, 0, img.width, int(img.height * 0.20)))
        hdr_res, _ = ocr(np.array(crop), use_cls=False, box_thresh=0.3, text_score=0.3)
        if hdr_res:
            hdr_text = " ".join(str(it[1]) for it in hdr_res)
            m = _DATE_RE.search(hdr_text)
            if m:
                d, mo, yr = int(m.group(1)), int(m.group(2)), int(m.group(3))
                if 1 <= d <= 31 and 1 <= mo <= 12:
                    found_date = f"{d:02d}-{mo:02d}-{yr}"
                    result.list_date = found_date
                    for e in result.entries:
                        if e.list_date is None:
                            e.list_date = found_date

    return result


def should_use_gemini_fallback(
    rapid_result: OcrPageResult,
    *,
    image_index: int = 0,
    total_images: int = 1,
) -> bool:
    """Return True when a RapidOCR result should be escalated to Gemini Vision."""
    entries = rapid_result.entries
    if not entries:
        return image_index > 0 or total_images == 1
    if len(entries) < 10:
        return True
    if rapid_result.doc_type == "numbered_list":
        return True
    avg_conf = sum(e.confidence for e in entries) / len(entries)
    return avg_conf < 0.85


async def extract_with_gemini(
    image_bytes: bytes,
    api_key: str,
    model: str = "gemini-3.1-flash-lite",
    mime_type: str = "image/jpeg",
    caption_context: str = "",
) -> OcrPageResult:
    """Optional Gemini Vision API OCR backend for unusual layouts and PDF documents."""
    b64 = base64.b64encode(image_bytes).decode("ascii")
    prompt = (
        "You are classifying and extracting data from a document or image posted to a public announcement feed.\n"
        "Determine if it is a formal PUBLISHED NAME LIST (a table or numbered list of people approved for an "
        "appointment, renewal, or service).\n"
        "IMPORTANT: Return doc_type='non_list' and entries=[] for ALL of the following:\n"
        "- Lost-and-found or unclaimed-property notices and item lists (even if they list people's names)\n"
        "- Event invitations, flyers, posters, infographics\n"
        "- Official policy letters, notices, instructions, or cover pages with no list of people\n"
        "- Chat or social-media screenshots and scam warnings (even if a person's name appears in the screenshot)\n\n"
        "Return strict JSON matching this schema:\n"
        '{"doc_type": "category_table|id_table|dated_id_table|numbered_list|non_list", '
        '"list_date": "DD-MM-YYYY or null", '
        '"entries": [{"row_number": 1, "name": "FULL NAME", "identifier": "AB12**56 or full or null", '
        '"from_category": "AA or null", "to_category": "BB or null"}]}'
    )
    cap_clean = (caption_context or "").strip()[:400]
    if cap_clean:
        prompt += (
            "\n\nPost caption context (use this to judge whether the post is a lost-and-found/"
            "unclaimed-items list or other non-target notice; if so, return doc_type='non_list' and entries=[]): "
            f"{cap_clean}"
        )
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    headers = {"x-goog-api-key": api_key}
    payload = {
        "contents": [
            {
                "parts": [
                    {"text": prompt},
                    {"inline_data": {"mime_type": mime_type, "data": b64}},
                ]
            }
        ],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0},
    }
    async with httpx.AsyncClient(timeout=60.0) as client:
        data: dict[str, Any] = {}
        for attempt in range(3):
            resp = await client.post(url, headers=headers, json=payload)
            if resp.status_code in (429, 503) and attempt < 2:
                retry_after = resp.headers.get("Retry-After", "").strip()
                if retry_after.isdigit():
                    delay = min(15.0, float(retry_after))
                else:
                    delay = min(15.0, 2.0 * (2 ** attempt))
                logger.warning(
                    "Gemini OCR HTTP %d on attempt %d, retrying in %.1fs",
                    resp.status_code,
                    attempt + 1,
                    delay,
                )
                await asyncio.sleep(delay)
                continue
            resp.raise_for_status()
            data = resp.json()
            break

    text = data["candidates"][0]["content"]["parts"][0]["text"]
    parsed = json.loads(text)
    doc_type = parsed.get("doc_type") or "non_list"
    list_date = parsed.get("list_date") or None
    entries: list[ExtractedEntry] = []

    for item in parsed.get("entries", []):
        raw_name = clean_name_text(str(item.get("name") or ""))
        if not is_valid_english_name(raw_name, strict_stopwords=True):
            continue
        raw_id = item.get("identifier")
        masked = normalize_identifier(raw_id) if raw_id else None
        entries.append(
            ExtractedEntry(
                row_number=item.get("row_number"),
                raw_name=raw_name,
                normalized_name=normalize_name(raw_name),
                raw_identifier=str(raw_id) if raw_id else None,
                masked_identifier=masked,
                from_category=item.get("from_category"),
                to_category=item.get("to_category"),
                list_date=list_date,
                list_type=doc_type,
                confidence=0.99,
            )
        )

    if not entries:
        doc_type = "non_list"
    elif doc_type != "non_list" and any(e.from_category or e.to_category for e in entries):
        doc_type = "category_table"
    for entry in entries:
        entry.list_type = doc_type

    return OcrPageResult(
        doc_type=doc_type,
        list_date=list_date,
        entries=entries,
        raw_text_lines=[],
        ocr_engine=f"gemini:{model}",
    )


async def extract_entries_from_image(
    image_bytes: bytes,
    provider: str = "rapidocr",
    gemini_api_key: str | None = None,
    gemini_model: str = "gemini-3.1-flash-lite",
    *,
    image_index: int = 0,
    total_images: int = 1,
    mime_type: str = "image/jpeg",
    caption_context: str = "",
) -> OcrPageResult:
    """Dispatch OCR extraction to the configured provider (rapidocr, gemini, or hybrid)."""
    if mime_type == "application/pdf":
        if not gemini_api_key:
            raise ValueError("GEMINI_API_KEY is required for PDF OCR")
        return await extract_with_gemini(
            image_bytes,
            api_key=gemini_api_key,
            model=gemini_model,
            mime_type="application/pdf",
            caption_context=caption_context,
        )
    if provider == "gemini" and gemini_api_key:
        try:
            return await extract_with_gemini(
                image_bytes,
                api_key=gemini_api_key,
                model=gemini_model,
                mime_type=mime_type,
                caption_context=caption_context,
            )
        except Exception as exc:
            logger.warning("Gemini OCR failed, falling back to RapidOCR: %s", exc)
            return extract_with_rapidocr(image_bytes)
    if provider == "hybrid" and gemini_api_key:
        rapid = extract_with_rapidocr(image_bytes)
        if should_use_gemini_fallback(rapid, image_index=image_index, total_images=total_images):
            try:
                return await extract_with_gemini(
                    image_bytes,
                    api_key=gemini_api_key,
                    model=gemini_model,
                    mime_type=mime_type,
                    caption_context=caption_context,
                )
            except Exception as exc:
                logger.warning("Hybrid Gemini fallback failed, keeping RapidOCR result: %s", exc)
        return rapid
    return extract_with_rapidocr(image_bytes)
