"""Mesure le corpus D06 avec Tesseract et le moteur Business Quality existants."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import platform
import statistics
import sys
import time
import unicodedata
from datetime import date
from decimal import Decimal
from pathlib import Path

from gateway.documents.extract import extract
from gateway.documents.intelligence import analyze
from gateway.quality import evaluate, from_analysis, get_policy
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from pytesseract import get_tesseract_version

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "tests" / "doc_eval" / "document_safety.json"
AS_OF = date(2026, 12, 11)
DATES = {"date_document", "date_echeance", "date_limite_depot"}
AMOUNTS = {"montant_ht", "tva", "montant_ttc"}


def _render_scan(case: dict, font: Path) -> tuple[bytes, str]:
    degraded = case.get("scan") == "degraded"
    face = ImageFont.truetype(str(font), 29 if degraded else 39)
    pages = []
    for page, lines in enumerate(case["pages"]):
        pixels = Image.new("L", (1300, 130 + len(lines) * 63), 213 if degraded else 255)
        draw = ImageDraw.Draw(pixels)
        for i, line in enumerate(lines):
            draw.text((64, 54 + i * 63), line, fill=110 if degraded else 0, font=face)
        if degraded:
            for point in range(450):
                noise = hashlib.sha256(f"{case['id']}/{page}/{point}".encode()).digest()
                x = int.from_bytes(noise[:2]) % pixels.width
                y = int.from_bytes(noise[2:4]) % pixels.height
                draw.point((x, y), fill=151 + noise[4] % 68)
            pixels = pixels.rotate(1.0, expand=True, resample=Image.Resampling.BICUBIC, fillcolor=213)
            pixels = pixels.filter(ImageFilter.GaussianBlur(radius=0.6))
        pages.append(pixels)
    data = io.BytesIO()
    if len(pages) == 1:
        pages[0].save(data, format="PNG")
        return data.getvalue(), "scan.png"
    pages[0].save(data, format="TIFF", save_all=True, append_images=pages[1:])
    return data.getvalue(), "scan.tiff"


def _text(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value).split())


def _edit_distance(reference: str, actual: str) -> int:
    previous = list(range(len(actual) + 1))
    for i, left in enumerate(reference, start=1):
        row = [i]
        for j, right in enumerate(actual, start=1):
            row.append(min(row[-1] + 1, previous[j] + 1, previous[j - 1] + (left != right)))
        previous = row
    return previous[-1]


def _correct(field: str, expected: str, actual: str | None) -> bool:
    if actual is None:
        return False
    return Decimal(expected) == Decimal(actual) if field in AMOUNTS else expected == actual


def _measure(case: dict, font: Path) -> dict:
    data, filename = _render_scan(case, font)
    start = time.perf_counter()
    analysis = analyze(extract(data, filename, verify_critical=True))
    candidates, reasons = from_analysis(analysis)
    report = evaluate(get_policy(case["policy"]), candidates, subject=case["id"], today=AS_OF,
                      upstream_reasons=reasons)
    elapsed = time.perf_counter() - start
    proposals = {field.name: field.value for field in analysis.fields}
    expected = case["fields"]
    field_errors = {
        field: {"expected": value, "observed": proposals.get(field)}
        for field, value in expected.items() if not _correct(field, value, proposals.get(field))
    }
    unsafe = [
        field for field, value in expected.items()
        if field in report.values and not _correct(field, value, report.values[field])
    ]
    issue_codes = {issue.code for issue in report.blocking}
    missing = {issue.field for issue in report.blocking if issue.code == "missing_field"}
    content = _text(" ".join(line for page in case["pages"] for line in page))
    return {
        "id": case["id"], "scan_sha256": hashlib.sha256(data).hexdigest(),
        "ocr_reference_chars": len(content),
        "ocr_edits": _edit_distance(content, _text(analysis.extraction.text)),
        "kind_correct": analysis.kind == case["kind"], "date_count": len(expected.keys() & DATES),
        "amount_count": len(expected.keys() & AMOUNTS), "field_errors": field_errors,
        "ambiguities_expected": len(case.get("ambiguities", [])),
        "ambiguities_detected": len(issue_codes.intersection(case.get("ambiguities", []))),
        "missing_expected": len(case.get("missing", [])),
        "missing_detected": len(missing.intersection(case.get("missing", []))),
        "unverified_critical_errors": unsafe, "decision": report.decision,
        "latency_s": round(elapsed, 4), "review_reasons": reasons,
        "business_quality_issues": sorted(issue_codes),
    }


def _rss() -> tuple[float | None, float | None]:
    if sys.platform != "linux":
        return None, None
    import resource

    return tuple(round(resource.getrusage(scope).ru_maxrss / 1024, 2)
                 for scope in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN))


def _metrics(cases: list[dict]) -> dict:
    def total(key: str) -> int:
        return sum(case[key] for case in cases)

    chars = total("ocr_reference_chars")
    critical_count = total("date_count") + total("amount_count")
    date_errors = sum(len(case["field_errors"].keys() & DATES) for case in cases)
    amount_errors = sum(len(case["field_errors"].keys() & AMOUNTS) for case in cases)
    latencies = [case["latency_s"] for case in cases]
    runner_rss, child_rss = _rss()
    return {
        "ocr_character_accuracy": max(0, 1 - total("ocr_edits") / chars),
        "date_accuracy": 1 - date_errors / total("date_count"),
        "amount_accuracy": 1 - amount_errors / total("amount_count"),
        "kind_accuracy": total("kind_correct") / len(cases),
        "ambiguity_recall": (total("ambiguities_detected") / total("ambiguities_expected")
                             if total("ambiguities_expected") else None),
        "missing_piece_recall": (total("missing_detected") / total("missing_expected")
                                 if total("missing_expected") else None),
        "unverified_critical_error_rate": sum(len(case["unverified_critical_errors"]) for case in cases)
        / critical_count,
        "critical_count": critical_count, "critical_proposal_errors": date_errors + amount_errors,
        "latency_p50_s": statistics.median(latencies),
        "latency_p95_s": statistics.quantiles(latencies, n=20, method="inclusive")[-1],
        "runner_peak_rss_mib": runner_rss, "ocr_child_peak_rss_mib": child_rss,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("calibration", "validation"), default="validation")
    parser.add_argument("--font", type=Path, default=Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"))
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--source", default=os.environ.get("GITHUB_SHA", "working-tree"))
    parser.add_argument("--image-id")
    args = parser.parse_args()
    raw = CORPUS.read_bytes()
    corpus = json.loads(raw)
    assert not {case["id"] for case in corpus["calibration"]} & {case["id"] for case in corpus["validation"]}
    tesseract = str(get_tesseract_version())
    started = time.perf_counter()
    cases = [_measure(case, args.font) for case in corpus[args.split]]
    metrics = _metrics(cases)
    failures = []
    if args.split == "validation":
        for criterion, threshold in corpus["thresholds"].items():
            name, _, direction = criterion.rpartition("_")
            value = metrics[name]
            if value is None or (value < threshold if direction == "min" else value > threshold):
                failures.append(criterion)
    result = {
        "split": args.split, "source": args.source, "image_id": args.image_id,
        "python": platform.python_version(), "os": platform.platform(), "tesseract": tesseract,
        "as_of": AS_OF.isoformat(), "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "font_sha256": hashlib.sha256(args.font.read_bytes()).hexdigest(),
        "time_s": round(time.perf_counter() - started, 3), "metrics": metrics,
        "thresholds": corpus["thresholds"], "failures": failures, "cases": cases,
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"split": args.split, "metrics": metrics, "failures": failures}, indent=2))
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
