#!/usr/bin/env python3
"""Exploitation des mesures brutes de qualification OVH (stdlib uniquement).

Sous-commandes :
  inference   résume l'échantillonnage mémoire pendant l'inférence
  saas-diff   compare deux instantanés des SaaS DSIG (avant / après)

Les chiffres sont recopiés tels que mesurés ; rien n'est extrapolé.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

_UNIT = {"b": 1 / 1024**2, "kib": 1 / 1024, "kb": 1 / 1024, "mib": 1, "mb": 1,
         "gib": 1024, "gb": 1024}


def mem_usage_mib(text: str) -> float:
    """'1.234GiB / 3GiB' (docker stats) -> 1263.6 (MiB consommés)."""
    m = re.match(r"\s*([\d.]+)\s*([kmg]?i?b)", text.strip().lower())
    if not m:
        raise ValueError(f"MemUsage illisible : {text!r}")
    return float(m.group(1)) * _UNIT[m.group(2)]


def summarize_inference(stats_lines: list[str], meminfo_kib: list[int], before: dict, after: dict,
                        qualify: dict | list[dict] | None, reserve_mib: int) -> dict:
    """stats_lines : '<conteneur> <MemUsage>' ; before/after : {conteneur: {oom, restarts}}."""
    peaks: dict[str, float] = {}
    for line in stats_lines:
        name, _, usage = line.strip().partition(" ")
        if not usage:
            continue
        peaks[name] = max(peaks.get(name, 0.0), mem_usage_mib(usage))
    min_avail = min(meminfo_kib) // 1024 if meminfo_kib else None
    problems = []
    for name, a in after.items():
        b = before.get(name, {"oom": False, "restarts": 0})
        if a.get("oom"):
            problems.append(f"{name}: OOMKilled")
        if a.get("restarts", 0) > b.get("restarts", 0):
            problems.append(f"{name}: redémarré pendant la mesure")
    if min_avail is not None and min_avail < reserve_mib:
        problems.append(f"MemAvailable minimal {min_avail} Mio < réserve {reserve_mib} Mio")
    reports = [] if qualify is None else ([qualify] if isinstance(qualify, dict) else qualify)
    if not reports:
        problems.append("qualification fonctionnelle absente")
    for q in reports:
        if q.get("verdict") != "PASS":
            label = q.get("model") or "?"
            problems.append(f"qualification fonctionnelle {label} {q.get('verdict')} "
                            f"({q.get('passed')}/{q.get('cases')})")
    first = reports[0] if reports else {}
    return {
        "peak_mem_mib": {k: round(v, 1) for k, v in sorted(peaks.items())},
        "min_mem_available_mib": min_avail,
        "reserve_mib": reserve_mib,
        "samples": len(meminfo_kib),
        "latency_s": first.get("latency_s"),
        "functional": {q.get("model") or f"#{i}": {k: q.get(k) for k in
                       ("cases", "passed", "passed_by_case", "capabilities", "latency_s", "verdict")}
                       for i, q in enumerate(reports)},
        "problems": problems,
        "verdict": "PASS" if not problems else "FAIL",
    }


def saas_diff(before: dict, after: dict) -> dict:
    """Régression = un point de contrôle passé de OK à KO, ou un conteneur tiers
    arrêté, redémarré ou tué par OOM entre les deux instantanés."""
    problems, warnings = [], []
    ok = lambda code: 200 <= int(code) < 400  # noqa: E731
    for name, b in before.get("endpoints", {}).items():
        a = after.get("endpoints", {}).get(name)
        if a is None:
            problems.append(f"{name}: absent du second instantané")
            continue
        if ok(b["code"]) and not ok(a["code"]):
            problems.append(f"{name}: HTTP {b['code']} -> {a['code']}")
        elif a["seconds"] > max(2 * b["seconds"], b["seconds"] + 1.0):
            warnings.append(f"{name}: latence {b['seconds']:.2f}s -> {a['seconds']:.2f}s")
    for name, b in before.get("containers", {}).items():
        a = after.get("containers", {}).get(name)
        if a is None:
            problems.append(f"{name}: conteneur disparu")
            continue
        if b.get("running") and not a.get("running"):
            problems.append(f"{name}: arrêté")
        if a.get("restarts", 0) > b.get("restarts", 0):
            problems.append(f"{name}: redémarré ({b.get('restarts', 0)} -> {a.get('restarts', 0)})")
        if a.get("oom") and not b.get("oom"):
            problems.append(f"{name}: OOMKilled")
    return {"problems": problems, "warnings": warnings,
            "verdict": "PASS" if not problems else "FAIL"}


def _load(path: str) -> dict:
    return json.loads(Path(path).read_text())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("inference")
    i.add_argument("--stats", required=True)
    i.add_argument("--meminfo", required=True, help="une valeur MemAvailable (kB) par ligne")
    i.add_argument("--before", required=True)
    i.add_argument("--after", required=True)
    i.add_argument("--qualify", action="append", default=[])
    i.add_argument("--reserve-mib", type=int, required=True)
    s = sub.add_parser("saas-diff")
    s.add_argument("before")
    s.add_argument("after")
    a = ap.parse_args(argv)
    if a.cmd == "inference":
        q = [_load(f) for f in a.qualify if Path(f).exists()] or None
        mem = [int(x) for x in Path(a.meminfo).read_text().split() if x.strip().isdigit()]
        out = summarize_inference(Path(a.stats).read_text().splitlines(), mem, _load(a.before),
                                  _load(a.after), q, a.reserve_mib)
    else:
        out = saas_diff(_load(a.before), _load(a.after))
    print(json.dumps(out, ensure_ascii=False))
    return 0 if out["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
