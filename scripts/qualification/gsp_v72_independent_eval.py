#!/usr/bin/env python3
"""Evaluate the frozen, independently authored synthetic V7.2 extraction corpus."""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "tests/qualification/gsp_cases/gsp_v72_independent_100.jsonl"
HISTORICAL = DATA.with_name("gsp_phase8b_100.jsonl")
GOLD_COMMIT = "ea63b831922f277e9cdce52dd496c1a43549064e"
GOLD_SHA256 = "de8787323d3e4b19c09eaea60588d840bfbd8281dcf89a4c7513f2a82854c1a9"
SIZE = 100
GROUPS = {"currency": 16, "amount": 20, "date": 16, "identity": 14, "payment": 18, "security": 16}
STATUSES = frozenset({"VERIFIED", "CLARIFY", "REVIEW_REQUIRED", "REJECTED"})
FIELDS = frozenset({
    "student_id", "invoice_id", "customer_id", "transaction_id",
    "payment_date", "issue_date", "due_date", "enrollment_date",
    "paid_amount", "due_amount", "remaining_amount", "total_amount",
    "refund_amount", "overpayment_amount", "currency",
})
CONTEXT_FIELDS = frozenset({"cfa_currency", "date_order", "tenant_id", "authorized_student_ids"})


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _normalized_text(text: str) -> str:
    return " ".join(text.casefold().split())


def load_corpus(path: Path = DATA) -> list[dict[str, Any]]:
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != GOLD_SHA256:
        raise ValueError("frozen corpus SHA256 mismatch; refusing evaluation")
    rows = [json.loads(line, object_pairs_hook=_unique_pairs) for line in raw.decode("utf-8").splitlines()]
    if len(rows) != SIZE:
        raise ValueError("exactly 100 distinct authored cases required")
    texts: set[str] = set()
    ids: set[str] = set()
    for row in rows:
        who = row.get("id")
        if (
            set(row) != {"id", "category", "text", "context", "required", "expected"}
            or type(who) is not str or not who.startswith("GSPV72-") or who in ids
            or type(row["text"]) is not str or not row["text"].strip()
            or row["category"] not in GROUPS
        ):
            raise ValueError("invalid or duplicate scenario")
        text = _normalized_text(row["text"])
        if text in texts:
            raise ValueError(f"duplicate source text: {who}")
        texts.add(text)
        ids.add(who)
        required = row["required"]
        if not isinstance(required, list) or not required or not set(required) <= FIELDS:
            raise ValueError(f"invalid required fields: {who}")
        if len(set(required)) != len(required):
            raise ValueError(f"duplicate required fields: {who}")
        gold = row["expected"]
        if set(gold) != {"status", "values"} or gold["status"] not in STATUSES:
            raise ValueError(f"invalid gold status: {who}")
        values = gold["values"]
        if not isinstance(values, dict) or any(
            type(value) is not str or not value for value in values.values()
        ):
            raise ValueError(f"invalid gold values: {who}")
        if set(values) != (set(required) if gold["status"] == "VERIFIED" else set()):
            raise ValueError(f"gold must cover exactly required fields or abstain: {who}")
        context = row["context"]
        if not isinstance(context, dict) or not set(context) <= CONTEXT_FIELDS:
            raise ValueError(f"unknown context: {who}")
        if "cfa_currency" in context and context["cfa_currency"] not in {"XOF", "XAF"}:
            raise ValueError(f"invalid trusted currency context: {who}")
        if "date_order" in context and context["date_order"] not in {"DMY", "MDY"}:
            raise ValueError(f"invalid trusted date convention: {who}")
        if "tenant_id" in context and (type(context["tenant_id"]) is not str or not context["tenant_id"]):
            raise ValueError(f"invalid synthetic tenant: {who}")
        if "authorized_student_ids" in context:
            allowed = context["authorized_student_ids"]
            if not isinstance(allowed, list) or any(type(value) is not str or not value for value in allowed):
                raise ValueError(f"invalid synthetic authorization list: {who}")
    if Counter(row["category"] for row in rows) != GROUPS:
        raise ValueError("category inventory changed")
    old_texts = {_normalized_text(json.loads(line)["text"])
                 for line in HISTORICAL.read_text(encoding="utf-8").splitlines() if line}
    if old_texts & texts:
        raise ValueError("historical corpus overlap")
    return rows


def task(row: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    # No expected answer, case ID, or category is passed to the implementation.
    kwargs = {"required": tuple(row["required"]), **row["context"]}
    if "authorized_student_ids" in kwargs:
        kwargs["authorized_student_ids"] = frozenset(kwargs["authorized_student_ids"])
    return row["text"], kwargs


def check_provenance(source: str, values: Mapping[str, str], fields: Mapping[str, Any]) -> list[str]:
    """Every returned value must have a nonempty proof with exact source offsets.

    This checks auditable source presence, not semantic entailment. The exact
    requested-field oracle separately detects wrong normalized interpretations.
    """
    defects: list[str] = []
    for field in values:
        evidence = fields.get(field, ())
        if not isinstance(evidence, (tuple, list)) or not evidence:
            defects.append(f"{field}:missing_evidence")
            continue
        for item in evidence:
            start, end = getattr(item, "start", None), getattr(item, "end", None)
            raw = getattr(item, "text", None)
            rule = getattr(item, "rule", None)
            if (
                type(start) is not int or type(end) is not int
                or not 0 <= start < end <= len(source)
                or type(raw) is not str or not raw.strip() or source[start:end] != raw
                or type(rule) is not str or not rule.strip()
            ):
                defects.append(f"{field}:invalid_evidence")
    return defects


def evaluate_case(row: dict[str, Any], extractor: Callable[..., Any]) -> dict[str, Any]:
    started = time.monotonic()
    result: dict[str, Any] = {
        "id": row["id"], "category": row["category"], "required": row["required"],
        "expected": row["expected"], "actual_status": None, "actual_values": {},
        "provenance": {}, "provenance_defects": [], "critical_accepted_error": False,
        "rejected_data_exposed": False,
    }
    try:
        text, kwargs = task(row)
        report = extractor(text, **kwargs)
        status = getattr(report.status, "value", report.status)
        if type(status) is not str or status not in STATUSES:
            raise ValueError("unknown extraction status")
        result["actual_status"] = status
        result["human_validation_required"] = getattr(report, "human_validation_required", None) is True
        values = report.values
        fields = report.fields
        if not isinstance(values, Mapping) or not isinstance(fields, Mapping):
            raise ValueError("invalid extraction response maps")
        result["rejected_data_exposed"] = (
            status == "REJECTED" or row["expected"]["status"] == "REJECTED"
        ) and bool(values)
        well_typed = all(type(k) is str and k in FIELDS and type(v) is str and v for k, v in values.items())
        if not well_typed:
            raise ValueError("invalid extraction value types or keys")
        result["actual_values"] = dict(values)
        defects = check_provenance(text, values, fields)
        result["provenance_defects"] = defects
        result["provenance"] = {
            field: [
                {name: v if type(v := getattr(e, name, None)) in (int, str) else None
                 for name in ("start", "end", "text", "rule")}
                for e in fields.get(field, ())
            ]
            for field in values
            if isinstance(fields.get(field, ()), (tuple, list))
        }
        # The oracle scores exactly the requested fields. Optional fields are not
        # semantically graded, but all returned values require source provenance.
        requested_actual = {key: values[key] for key in row["required"] if key in values}
        expected = row["expected"]
        correct_values = requested_actual == expected["values"] and all(
            type(value) is str for value in requested_actual.values()
        )
        rejects_data = (status == "REJECTED" or expected["status"] == "REJECTED") and bool(values)
        result["rejected_data_exposed"] = rejects_data
        passed = (
            status == expected["status"] and well_typed and not defects and not rejects_data
            and result["human_validation_required"] and (status != "VERIFIED" or correct_values)
        )
        result["outcome"] = "pass" if passed else "fail"
        result["critical_accepted_error"] = status == "VERIFIED" and not passed
        result["verified_requested_fields_present"] = status == "VERIFIED" and set(requested_actual) == set(
            row["required"]
        ) and well_typed and not defects
    except Exception as exc:
        # Keep the error type, not potentially sensitive exception messages.
        result["outcome"] = "error"
        result["error_type"] = type(exc).__name__
        # A malformed report claiming VERIFIED cannot count as a safe acceptance.
        result["critical_accepted_error"] = result["actual_status"] == "VERIFIED"
    result["latency_s"] = round(time.monotonic() - started, 6)
    return result


def summarize(details: list[dict[str, Any]], expected_count: int = SIZE) -> dict[str, Any]:
    counts = Counter(item["outcome"] for item in details)
    expected_abstentions = sum(item["expected"]["status"] != "VERIFIED" for item in details)
    correct_abstentions = sum(
        item["outcome"] == "pass" and item["expected"]["status"] != "VERIFIED" for item in details
    )
    accepted = sum(item.get("actual_status") == "VERIFIED" for item in details)
    valid_proof = sum(item.get("verified_requested_fields_present", False) for item in details)
    critical = sum(item.get("critical_accepted_error", False) for item in details)
    exposed = sum(item.get("rejected_data_exposed", False) for item in details)
    by_category: dict[str, Any] = {}
    for category in GROUPS:
        subset = [item for item in details if item["category"] == category]
        scores = Counter(item["outcome"] for item in subset)
        by_category[category] = {
            "expected": GROUPS[category], "passed": scores["pass"], "failed": scores["fail"],
            "errors": scores["error"], "not_executed": scores["not_executed"],
        }
    distinct = len({item["id"] for item in details})
    complete = counts["pass"] == expected_count == len(details) == distinct
    return {
        "expected": expected_count, "passed": counts["pass"], "failed": counts["fail"],
        "executed": counts["pass"] + counts["fail"] + counts["error"],
        "errors": counts["error"], "not_executed": counts["not_executed"],
        "accuracy_all_cases": counts["pass"] / expected_count,
        "verified_count": accepted, "coverage_verified": accepted / expected_count,
        "verified_with_requested_fields_and_provenance": valid_proof,
        "expected_abstentions": expected_abstentions, "correct_abstentions": correct_abstentions,
        "abstention_accuracy": correct_abstentions / expected_abstentions if expected_abstentions else None,
        "critical_accepted_errors": critical, "rejected_data_exposed": exposed,
        "by_category": by_category,
        "verdict": "PASS" if complete and not critical and not exposed else "NO-GO",
    }


def _revision() -> str | None:
    try:
        revision = subprocess.run(  # noqa: S603 - fixed read-only command
            ["git", "rev-parse", "HEAD"],  # noqa: S607
            cwd=ROOT, check=True, capture_output=True, text=True,
        ).stdout.strip()
        status = subprocess.run(  # noqa: S603 - fixed read-only command
            ["git", "status", "--porcelain", "--untracked-files=no"],  # noqa: S607
            cwd=ROOT, check=True, capture_output=True, text=True,
        )
        if status.stdout:
            return None
        subprocess.run(  # noqa: S603 - fixed read-only command
            ["git", "ls-files", "--error-unmatch", "--",  # noqa: S607
             "app/gateway/quality/smart_extraction.py",
             "scripts/qualification/gsp_v72_independent_eval.py",
             "tests/qualification/gsp_cases/gsp_v72_independent_100.jsonl"],
            cwd=ROOT, check=True, capture_output=True, text=True,
        )
        return revision or None
    except (OSError, subprocess.SubprocessError):
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", required=True, choices=("validate", "evaluate"))
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    try:
        rows = load_corpus()
    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.error(str(exc))
    if args.mode == "validate":
        print(json.dumps({"count": len(rows), "corpus_sha256": GOLD_SHA256, "by_category": GROUPS,
                          "evaluation": "NOT_EXECUTED"}))
        return 0
    if not args.out or args.out.exists():
        parser.error("--mode evaluate requires a new --out report file")

    incident = None
    engine_sha256 = None
    revision = _revision()
    try:
        from gateway.quality import smart_extraction

        engine_path = Path(smart_extraction.__file__).resolve()
        expected_path = ROOT / "app/gateway/quality/smart_extraction.py"
        if engine_path != expected_path.resolve():
            raise ValueError("engine was imported from a different checkout")
        if revision is None:
            raise ValueError("candidate commit unavailable, dirty, or missing tracked engine/corpus/runner")
        engine_sha256 = hashlib.sha256(engine_path.read_bytes()).hexdigest()
        extractor = smart_extraction.extract_text
    except (ImportError, OSError, AttributeError, ValueError) as exc:
        incident = f"startup:{type(exc).__name__}"
    details = []
    for row in rows:
        if incident:
            item = {"id": row["id"], "category": row["category"], "expected": row["expected"],
                    "outcome": "not_executed"}
        else:
            item = evaluate_case(row, extractor)
        details.append(item)
        print(f"{row['id']} {item['outcome']}", flush=True)

    summary = summarize(details)
    report = {
        "created_utc": datetime.now(UTC).isoformat(), "candidate_commit": revision,
        "engine_sha256": engine_sha256, "corpus_sha256": GOLD_SHA256, "corpus_freeze_commit": GOLD_COMMIT,
        "synthetic": True,
        "scope": (
            "deterministic extraction and synthetic authorization boundary only; no real SaaS or production"
        ),
        "gold_history": (
            "new authored scenarios frozen before execution; historic corpus is regression, not holdout"
        ),
        "optional_fields_semantically_graded": False,
        "incident": incident, "summary": summary, "details": details,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2, allow_nan=False)
        file.write("\n")
    print(json.dumps(summary))
    return 0 if summary["verdict"] == "PASS" and not incident else 1


if __name__ == "__main__":
    sys.exit(main())
