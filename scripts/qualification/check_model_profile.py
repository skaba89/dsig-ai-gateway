#!/usr/bin/env python3
"""Offline consistency check. Never connects, changes a registry or promotes a model."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qualify import CASES, ORACLE_VERSION, normalise_digest, valid_result  # noqa: E402

MIN_RESERVE_MIB = 3072
GENERATION_TASKS = {"chat", "rag_answer"}


def strict_report_passes(report: object, model: str, digest: str) -> bool:
    if not isinstance(report, dict):
        return False
    runs = report.get("runs")
    if (type(runs) is not int or runs < 3 or report.get("oracle_version") != ORACLE_VERSION
            or report.get("model") != model or report.get("requested_model") != model
            or normalise_digest(report.get("declared_model_digest")) != normalise_digest(digest)
            or normalise_digest(digest) is None
            or report.get("verdict") != "PASS"):
        return False
    cases = {case_id: (expected, forbidden) for case_id, _, expected, forbidden in CASES}
    count = runs * len(cases)
    results = report.get("results")
    if (not isinstance(results, list) or len(results) != count
            or report.get("cases") != count or report.get("passed") != count):
        return False
    seen = set()
    for row in results:
        if not isinstance(row, dict):
            return False
        case, run = row.get("case"), row.get("run")
        if (not isinstance(case, str) or case not in cases or type(run) is not int
                or not 1 <= run <= runs or (case, run) in seen or row.get("ok") is not True
                or not valid_result(row.get("status"), row, model, *cases[case])):
            return False
        seen.add((case, run))
    return len(seen) == count


def check_profile(registry: object, default: str, allowed: list[str], installed: list[str],
                  reports: list[object], peaks: dict[str, int], available_mib: int,
                  ollama_limit_mib: int, reserve_mib: int = MIN_RESERVE_MIB,
                  digests: dict[str, str] | None = None) -> list[str]:
    """Check declared inputs (not an attestation of live settings or measured memory)."""
    problems = []
    rows = registry.get("models") if isinstance(registry, dict) else None
    if not isinstance(rows, list) or not rows:
        return ["invalid_registry"]
    specs = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("name"), str) or not row["name"]:
            return ["invalid_registry_model"]
        name = row["name"]
        tasks, defaults = row.get("tasks"), row.get("default_for", [])
        fallback = row.get("fallback")
        if (name in specs or row.get("engine") != "ollama" or type(row.get("enabled", True)) is not bool
                or not isinstance(tasks, list) or not all(isinstance(t, str) for t in tasks)
                or not isinstance(defaults, list) or not all(isinstance(t, str) for t in defaults)
                or not set(defaults) <= set(tasks)
                or (fallback is not None and not isinstance(fallback, str))):
            return [f"invalid_registry_model:{name}"]
        if name.split(":")[0] == "bge-m3" and set(tasks) & GENERATION_TASKS:
            return [f"embedding_model_in_generation:{name}"]
        specs[name] = row
    if (default not in allowed or len(set(allowed)) != len(allowed) or not allowed):
        problems.append("invalid_allowlist_or_default")
    if reserve_mib < MIN_RESERVE_MIB or available_mib < reserve_mib or ollama_limit_mib <= 0:
        problems.append("invalid_memory_budget")
    active = {name for name in allowed if name in specs and specs[name].get("enabled", True)}
    if default not in active or "chat" not in specs.get(default, {}).get("tasks", []):
        problems.append(f"default_not_active_chat:{default}")
    # ModelRouter.default_for chooses the first enabled declared task default before AI_MODEL.
    chat_defaults = [name for name, row in specs.items()
                     if name in active and "chat" in row.get("default_for", [])]
    if chat_defaults and chat_defaults != [default]:
        problems.append("registry_chat_default_conflicts_with_declared_default")
    for name in allowed:
        row = specs.get(name)
        if row is None:
            problems.append(f"not_in_registry:{name}")
            continue
        if name not in active:
            problems.append(f"registry_disabled:{name}")
            continue
        if name not in installed:
            problems.append(f"not_installed:{name}")
        if row.get("fallback") is not None:
            # Never silently change to another model during isolated P04 qualification.
            problems.append(f"automatic_fallback_configured:{name}")
        estimate, peak = row.get("memory_mib"), peaks.get(name)
        if type(estimate) is not int or estimate <= 0:
            problems.append(f"invalid_memory_estimate:{name}")
        elif type(peak) is not int or peak <= 0:
            problems.append(f"memory_peak_not_measured:{name}")
        else:
            if estimate < peak:
                problems.append(f"registry_underestimates_measured_peak:{name}")
            if max(estimate, peak) > ollama_limit_mib or max(estimate, peak) + reserve_mib > available_mib:
                problems.append(f"insufficient_memory:{name}")
        if set(row["tasks"]) & GENERATION_TASKS:
            digest = normalise_digest((digests or {}).get(name))
            if digest is None:
                problems.append(f"declared_digest_missing_or_invalid:{name}")
            if digest is None or not any(strict_report_passes(r, name, digest) for r in reports):
                problems.append(f"strict_report_missing_or_failed:{name}")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", type=Path, required=True)
    parser.add_argument("--default", required=True, help="AI_MODEL déclaré par l'opérateur")
    parser.add_argument("--allow", action="append", required=True,
                        help="AI_ALLOWED_MODELS, une entrée par option")
    parser.add_argument("--installed", action="append", default=[], help="nom observé, une entrée par option")
    parser.add_argument("--report", type=Path, action="append", default=[])
    parser.add_argument("--digest", nargs=2, action="append", default=[], metavar=("MODEL", "SHA256"))
    parser.add_argument("--peak", nargs=2, action="append", default=[], metavar=("MODEL", "MIB"))
    parser.add_argument("--available-mib", type=int, required=True,
                        help="MemAvailable mesuré sans modèle résident")
    parser.add_argument("--ollama-limit-mib", type=int, required=True)
    parser.add_argument("--reserve-mib", type=int, default=MIN_RESERVE_MIB)
    args = parser.parse_args()
    try:
        registry = json.loads(args.registry.read_text(encoding="utf-8"))
        reports = [json.loads(path.read_text(encoding="utf-8")) for path in args.report]
        peaks = {name: int(mib) for name, mib in args.peak}
        digests = dict(args.digest)
        if len(peaks) != len(args.peak) or len(digests) != len(args.digest):
            raise ValueError("duplicate peaks or digests")
    except (OSError, ValueError):
        print(json.dumps({"verdict": "STATIC_NO_GO", "problems": ["invalid_input"]}))
        return 1
    problems = check_profile(registry, args.default, args.allow, args.installed, reports, peaks,
                             args.available_mib, args.ollama_limit_mib, args.reserve_mib, digests)
    print(json.dumps({"verdict": "STATIC_NO_GO" if problems else "STATIC_PASS_ONLY",
                      "problems": problems, "production_authorization": False,
                      "limitations": "Declared inputs, one model at a time; "
                                     "no live attestation, RAG, load or safety test."},
                     ensure_ascii=False))
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
