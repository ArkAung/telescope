"""CLI tool to inspect or benchmark RapidOCR extraction on local document list images.

Pass image paths directly, or supply a local JSON manifest (kept outside git) with
expected counts, dates, and row spot-checks.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.ocr import extract_with_rapidocr

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}


def _collect_samples(paths: list[str], manifest_path: str | None) -> list[dict[str, Any]]:
    samples: list[dict[str, Any]] = []
    if manifest_path:
        data = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
        samples.extend(data)
    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            for child in sorted(p.iterdir()):
                if child.suffix.lower() in IMAGE_SUFFIXES:
                    samples.append({"path": str(child), "label": child.name})
        elif p.exists():
            samples.append({"path": str(p), "label": p.name})
        else:
            print(f"[SKIP] Missing path: {raw}")
    return samples


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate Telescope OCR extraction on local images.")
    parser.add_argument("paths", nargs="*", help="Image files or directories to scan")
    parser.add_argument("--manifest", help="Optional JSON manifest with expected counts/dates/checks")
    parser.add_argument("--scale", type=float, default=1.0, help="Resize scale for images < 1600px (default: 1.0)")
    parser.add_argument("--autocontrast", action="store_true", help="Enable PIL autocontrast preprocessing")
    parser.add_argument("--verbose", action="store_true", help="Print every extracted row")
    args = parser.parse_args()

    samples = _collect_samples(args.paths, args.manifest)
    if not samples:
        parser.error("Provide at least one image path/directory or --manifest <file.json>.")

    print(f"Running OCR evaluation (scale={args.scale}, autocontrast={args.autocontrast})\n")
    total_expected = 0
    total_got = 0
    checks_passed = 0
    checks_total = 0

    for sample in samples:
        path = Path(sample["path"])
        label = sample.get("label") or path.name
        if not path.exists():
            print(f"[SKIP] {label}: missing {path}")
            continue

        t0 = time.perf_counter()
        res = extract_with_rapidocr(
            path.read_bytes(),
            scale=args.scale,
            autocontrast=args.autocontrast,
        )
        dt = time.perf_counter() - t0

        got = len(res.entries)
        exp = sample.get("expected_count")
        exp_date = sample.get("expected_date")
        count_ok = (exp is None) or (got == exp)
        date_ok = (exp_date is None) or (res.list_date == exp_date)
        status = "OK" if (count_ok and date_ok) else "WARN"

        if exp is not None:
            total_expected += exp
            total_got += min(got, exp) if exp > 0 else 0
            row_str = f"{got:2d}/{exp:2d}"
        else:
            row_str = f"{got:2d}"

        print(
            f"[{status:4s}] {label:32s} | type={res.doc_type:14s} | "
            f"rows={row_str:5s} | date={res.list_date!s:10s} | {dt:.2f}s"
        )

        for check in sample.get("checks", []):
            row_num, exp_name, exp_id = check[0], check[1], check[2]
            checks_total += 1
            hit = next(
                (
                    e
                    for e in res.entries
                    if (
                        e.normalized_name == exp_name
                        or e.normalized_name.replace(" ", "") == exp_name.replace(" ", "")
                    )
                    and (exp_id is None or e.masked_identifier == exp_id)
                ),
                None,
            )
            if hit:
                checks_passed += 1
                if args.verbose:
                    print(f"       PASS #{row_num}: {hit.normalized_name} | {hit.masked_identifier}")
            else:
                near = next((e for e in res.entries if e.row_number == row_num), None)
                print(
                    f"       MISS #{row_num}: expected ({exp_name}, {exp_id}) | "
                    f"got {near.normalized_name if near else None}, {near.masked_identifier if near else None}"
                )

        if args.verbose or not count_ok:
            for e in res.entries:
                print(
                    f"       row {e.row_number!s:>3s}: {e.normalized_name:<25s} | "
                    f"{e.masked_identifier!s:<10s} | {e.from_category}->{e.to_category}"
                )

    if total_expected > 0:
        pct = 100.0 * total_got / max(1, total_expected)
        print(f"\nSummary: rows={total_got}/{total_expected} ({pct:.1f}%) | checks={checks_passed}/{checks_total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
