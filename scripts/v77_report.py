"""Publish only known gate names and states, never raw service output."""

import csv
import json
import sys
import time
from pathlib import Path

STAGES = "static integration historical independent runtime multimodel gsp".split()


def summarize(live: Path, start: int, rc: int, stage: str) -> dict:
    def fresh(name: str) -> bytes:
        path = live / name
        if path.is_file() and not path.is_symlink() and start <= path.stat().st_mtime_ns <= time.time_ns():
            return path.read_bytes()
        return b""

    before = fresh("production-before.txt")
    same = bool(before) and before == fresh("production-after.txt")
    rows = list(csv.DictReader(fresh("gates.tsv").decode().splitlines(), delimiter="\t"))
    gates = {}
    for name in STAGES:
        states = [row.get("status") for row in rows if row.get("gate") == name]
        status = states[0] if len(states) == 1 else "BLOCKED"
        gates[name] = (
            status
            if status in {"PASS", "FAIL", "BLOCKED", "PARTIAL"}
            else ("PARTIAL" if status == "REUSED_PASS" else "NOT_EXECUTED")
        )
    ok = rc == 0 and same and all(gates[n] == "PASS" for n in (STAGES if stage == "all" else [stage]))
    return dict(
        gates=gates,
        production_identity="PASS" if same else "BLOCKED",
        requested_checks="PASS" if ok else "BLOCKED",
        technical="NO-GO",
        cap85="NO-GO",
        deployment=False,
        backup_restore="PARTIAL" if gates["integration"] == "PASS" else "NOT_EXECUTED",
        saas_acceptance="NOT_EXECUTED",
        human_review="NOT_EXECUTED",
    )


def main() -> int:
    if sys.argv[1:] == ["--self-test"]:
        return int(summarize(Path("/dev/null"), 0, 0, "all")["requested_checks"] != "BLOCKED")
    attempt, sha, start, rc, stage = sys.argv[1:]
    out = Path(attempt)
    report = summarize(out.parent / "current", int(start), int(rc), stage)
    report.update(
        sha=sha,
        started_ns=int(start),
        duration_ns=time.time_ns() - int(start),
        stage=stage,
        environment="Contabo candidate",
        allow_pull=False,
        exit_code=int(rc),
    )
    report["matrix"] = [
        dict(
            test_id=name,
            sha=sha,
            model_revision="see MULTIMODEL_BENCHMARK.json" if name == "multimodel" else None,
            environment=report["environment"],
            started_ns=int(start),
            campaign_duration_ns=report["duration_ns"],
            expected="PASS",
            actual=status,
            evidence="current/gates.tsv",
            reason=None if status == "PASS" else "missing or incomplete fresh gate",
            corrective_action=None
            if status == "PASS"
            else "review private stage log and run a fresh attempt",
        )
        for name, status in report["gates"].items()
    ]
    data = json.dumps(report, indent=2)
    (out / "report.json").write_text(data + "\n")
    (out / "report.md").write_text("# FINAL99 V7.7 — NO-GO\n\n~~~json\n" + data + "\n~~~\n")
    return int(report["requested_checks"] != "PASS")


if __name__ == "__main__":
    sys.exit(main())
