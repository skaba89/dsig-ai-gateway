#!/usr/bin/env python3
"""Read-only Linux host/cgroup evidence for a DEMO benchmark (run on Contabo).

Start immediately before the benchmark, using the same --run-id UUID and
sufficient --duration to cover it. Explicit cgroup v2 directories should be
resolved by the operator from the DEMO container PID's /proc/PID/cgroup.
No process IDs, raw paths, command arguments, logs or secrets enter the report.
No Docker, SSH, model or service mutation is performed by this tool.
"""
from __future__ import annotations

import argparse
import json
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

MEM_FIELDS = {"MemTotal", "MemAvailable", "SwapTotal", "SwapFree"}
CPU_FIELDS = {"usage_usec", "user_usec", "system_usec", "nr_periods", "nr_throttled", "throttled_usec"}
EVENT_FIELDS = {"low", "high", "max", "oom", "oom_kill", "oom_group_kill"}
LABELS = {"gateway", "ollama"}


def run_id(value: str) -> str:
    try:
        return str(uuid.UUID(value))
    except ValueError:
        raise argparse.ArgumentTypeError("run-id UUID requis") from None


def read_numbers(path: Path, fields: set[str]) -> dict[str, int]:
    result = {}
    for line in path.read_text().splitlines():
        parts = line.replace(":", " ", 1).split()
        if len(parts) >= 2 and parts[0] in fields and parts[1].isdigit():
            result[parts[0]] = int(parts[1])
    return result


def read_limit(path: Path) -> int | None:
    value = path.read_text().strip()
    return int(value) if value.isdigit() else None


def host_snapshot(proc: Path = Path("/proc")) -> dict:
    first = (proc / "stat").open(encoding="utf-8")
    with first:
        cpu = first.readline().split()
    if cpu[0] != "cpu" or len(cpu) < 9:
        raise ValueError("unexpected CPU counters")
    # user/nice include guest time; avoid double counting by using first 8 fields.
    ticks = [int(value) for value in cpu[1:9]]
    return {"cpu_total_ticks": sum(ticks), "cpu_idle_ticks": ticks[3] + ticks[4],
            "memory_kib": read_numbers(proc / "meminfo", MEM_FIELDS)}


def cgroup_snapshot(path: Path) -> dict:
    return {"cpu_stat": read_numbers(path / "cpu.stat", CPU_FIELDS),
            "memory_current_bytes": read_limit(path / "memory.current"),
            "memory_max_bytes": read_limit(path / "memory.max"),  # null means unlimited
            "memory_events": read_numbers(path / "memory.events", EVENT_FIELDS)}


def cgroup_arg(value: str, root: Path = Path("/sys/fs/cgroup")) -> tuple[str, Path]:
    label, sep, raw = value.partition("=")
    try:
        path = Path(raw).resolve(strict=True)
        resolved_root = root.resolve(strict=True)
        if (not sep or label not in LABELS or path == resolved_root
                or not path.is_relative_to(resolved_root) or not path.is_dir()):
            raise ValueError
        files = ("memory.current", "cpu.stat", "memory.events", "memory.max")
        if not all((path / name).is_file() for name in files):
            raise ValueError
    except (OSError, ValueError):
        raise argparse.ArgumentTypeError("cgroup v2 DEMO invalide (gateway|ollama=répertoire)") from None
    return label, path


def snapshot(cgroups: dict[str, Path]) -> dict:
    now = datetime.now(UTC).isoformat()
    try:
        host = host_snapshot()
    except (OSError, ValueError, IndexError):
        host = None
    readings = {}
    for label, path in cgroups.items():
        try:
            readings[label] = cgroup_snapshot(path)
        except (OSError, ValueError):
            readings[label] = None  # disappeared/recreated cgroup; do not silently substitute zero
    return {"timestamp_utc": now, "host": host, "cgroups": readings}


def delta(current: int | None, previous: int | None) -> int | None:
    if current is None or previous is None or current < previous:
        return None
    return current - previous


def derive(samples: list[dict]) -> None:
    """Add interval CPU deltas. One used CPU core = 100% cgroup CPU; host is 0–100%."""
    for i, current in enumerate(samples):
        previous = samples[i - 1] if i else None
        current["host_cpu_percent"] = None
        if previous is None:
            continue
        h, old = current["host"], previous["host"]
        if h and old:
            total = delta(h["cpu_total_ticks"], old["cpu_total_ticks"])
            idle = delta(h["cpu_idle_ticks"], old["cpu_idle_ticks"])
            if total and idle is not None and idle <= total:
                current["host_cpu_percent"] = round(100 * (total - idle) / total, 3)
        elapsed = current["offset_s"] - previous["offset_s"]
        for name, cg in current["cgroups"].items():
            prev = previous["cgroups"].get(name)
            if cg is not None:
                cg["cpu_core_percent"] = None
                if prev and elapsed > 0:
                    used = delta(cg["cpu_stat"].get("usage_usec"), prev["cpu_stat"].get("usage_usec"))
                    if used is not None:
                        cg["cpu_core_percent"] = round(100 * used / (elapsed * 1_000_000), 3)


def summary(samples: list[dict], labels: list[str]) -> dict:
    def peak(values):
        return max((v for v in values if v is not None), default=None)

    available = [s["host"]["memory_kib"].get("MemAvailable") for s in samples if s["host"]]
    records = {"host_cpu_peak_percent": peak(s["host_cpu_percent"] for s in samples),
               "min_host_mem_available_kib": min((v for v in available if v is not None), default=None),
               "cgroups": {}}
    for label in labels:
        seq = [s["cgroups"].get(label) for s in samples]
        present = [v for v in seq if v is not None]
        oom_deltas = {}
        for name in ("oom", "oom_kill"):
            values = [v["memory_events"].get(name) for v in present]
            changes = [delta(b, a) for a, b in zip(values, values[1:], strict=False)]
            oom_deltas[name] = (sum(changes) if len(seq) == len(present) and changes
                                and all(v is not None for v in changes) else None)
        records["cgroups"][label] = {
            "samples_present": len(present),
            "peak_memory_bytes": peak(v["memory_current_bytes"] for v in present),
            "cpu_core_peak_percent": peak(v.get("cpu_core_percent") for v in present),
            "events_delta": oom_deltas,
        }
    return records


def capture(duration: float, interval: float, cgroups: dict[str, Path], identifier: str) -> dict:
    start = time.monotonic()
    samples = []
    while True:
        row = snapshot(cgroups)
        row["offset_s"] = time.monotonic() - start
        samples.append(row)
        remaining = duration - row["offset_s"]
        if remaining <= 0:
            break
        time.sleep(min(interval, remaining))
    derive(samples)
    def valid_sample(row):
        host = row["host"]
        if not host or not {"MemTotal", "MemAvailable"}.issubset(host["memory_kib"]):
            return False
        return all(v is not None and v["memory_current_bytes"] is not None
                   and "usage_usec" in v["cpu_stat"]
                   and {"oom", "oom_kill"}.issubset(v["memory_events"])
                   for v in row["cgroups"].values())

    complete = all(valid_sample(s) for s in samples)
    return {"schema": "dsig_performance_runtime_v1", "run_id": identifier,
            "source": "local_linux_proc_and_cgroup_v2", "started_utc": samples[0]["timestamp_utc"],
            "ended_utc": samples[-1]["timestamp_utc"], "sample_interval_s": interval,
            "summary": summary(samples, sorted(cgroups)), "samples": samples,
            "capture_status": "CAPTURED" if complete else "INCOMPLETE", "production_qualified": False}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--run-id", required=True, type=run_id)
    ap.add_argument("--confirm-demo", required=True, choices=["ISOLATED_SYNTHETIC_DEMO"])
    ap.add_argument("--duration", required=True, type=float, help="secondes (max 7200)")
    ap.add_argument("--interval", type=float, default=1)
    ap.add_argument("--cgroup", type=cgroup_arg, action="append", default=[])
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    if not 0.25 <= a.interval <= 60 or not a.interval <= a.duration <= 7200:
        ap.error("durée/intervalle hors limites")
    if len(dict(a.cgroup)) != len(a.cgroup) or set(dict(a.cgroup)) != LABELS:
        ap.error("cgroups DEMO gateway et ollama, distincts et explicites, requis")
    if len(set(dict(a.cgroup).values())) != len(LABELS):
        ap.error("cgroups gateway et ollama identiques : refus")
    try:
        with a.out.open("x", encoding="utf-8") as out:
            report = capture(a.duration, a.interval, dict(a.cgroup), a.run_id)
            json.dump(report, out, ensure_ascii=False, indent=2)
            out.write("\n")
    except FileExistsError:
        ap.error("rapport existant : nouveau fichier requis")
    print(report["capture_status"])
    return 0 if report["capture_status"] == "CAPTURED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
