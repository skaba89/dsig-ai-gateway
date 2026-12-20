#!/usr/bin/env python3
"""Phase 8B.8: bounded, isolated, real Gateway/Ollama performance gate."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import re
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import performance_engine_benchmark as bench
import performance_engine_runtime_capture as runtime

PROJECT = re.compile(r"[a-z0-9][a-z0-9_-]{1,60}-demo\Z")
CID = re.compile(r"[a-f0-9]{64}\Z")
MODEL = "gsp-qwen3:1.7b"
RESERVE_MIB = 3072
GIB = 1024**3
# This literal matches a Docker mount destination; it is never opened on the host.
CONTAINER_TMPFS_DESTINATION = "/tmp"  # noqa: S108
THRESHOLDS = {
    "cold": {"latency_s": 45, "ttft_s": None},
    "warm_1": {"latency_s": 15, "ttft_s": 8},
    "warm_2": {"latency_s": 30, "ttft_s": 20},
}


class Refused(Exception):
    """No load is permitted (or further load is stopped)."""


def require(ok: bool, code: str) -> None:
    if not ok:
        raise Refused(code)


def docker(*args: str) -> str:
    """Fixed local daemon socket; never emit stderr or inspect secret environment."""
    try:
        # Fixed argv, no shell; arguments are only validated or Docker-returned IDs.
        result = subprocess.run(  # noqa: S603
            ["/usr/bin/docker", "--host", "unix:///var/run/docker.sock", *args],
            capture_output=True, text=True, timeout=15, check=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise Refused("local_docker_unavailable") from exc
    return result.stdout.strip()


def formatted(kind: str, identifier: str, fields: list[str]) -> list:
    template = "\n".join("{{json " + field + "}}" for field in fields)
    try:
        return [json.loads(line) for line in docker(
            kind, "inspect", "--format", template, identifier,
        ).splitlines()]
    except ValueError as exc:
        raise Refused("invalid_docker_metadata") from exc


def container(project: str, service: str) -> dict:
    ids = docker(
        "ps", "-q", "--no-trunc", "--filter", f"label=com.docker.compose.project={project}",
        "--filter", f"label=com.docker.compose.service={service}",
    ).splitlines()
    require(len(ids) == 1 and CID.fullmatch(ids[0]) is not None, "candidate_not_unique_running")
    fields = [
        ".State.Running", ".State.Pid", ".State.StartedAt", ".State.OOMKilled", ".RestartCount",
        ".HostConfig.Memory", ".HostConfig.NanoCpus", ".HostConfig.NetworkMode",
        ".NetworkSettings.Ports", ".NetworkSettings.Networks", ".Mounts",
    ]
    values = formatted("container", ids[0], fields)
    require(len(values) == len(fields), "invalid_container_metadata")
    running, pid, started, oom, restarts, mem, cpu, netmode, ports, nets, mounts = values
    require(running is True and oom is False and type(pid) is int and pid > 0, "candidate_not_healthy")
    require(type(mem) is int and 0 < mem <= (GIB if service == "gateway" else 6 * GIB),
            "candidate_memory_limit_missing_or_excessive")
    require(type(cpu) is int and 0 < cpu <= (10**9 if service == "gateway" else 4 * 10**9),
            "candidate_cpu_limit_missing_or_excessive")
    require(netmode not in {"host", "bridge", "default", "none"}, "candidate_network_not_private")
    require(isinstance(ports, dict) and isinstance(nets, dict), "candidate_missing_network_metadata")
    require(isinstance(mounts, list), "candidate_missing_mount_metadata")
    for bindings in ports.values():
        for binding in bindings or []:
            require(binding.get("HostIp") == "127.0.0.1", "non_loopback_publication")
    return {"id": ids[0], "pid": pid, "started": started, "restarts": restarts, "memory_bytes": mem,
            "nano_cpus": cpu, "networks": nets, "ports": ports, "mounts": mounts}


def candidate_store_isolated(mounts: list[dict], expected: str) -> bool:
    if len(mounts) != 2 or not re.fullmatch(
        r"/opt/dsig-perf-demo/reports/phase8b-v7-[A-Za-z0-9-]+/work/runtime-[A-Za-z0-9]{6}/model-copy",
        expected,
    ):
        return False
    store = Path(expected)
    if not store.is_dir() or store.resolve() != store or store.parent.stat().st_uid != 0:
        return False
    if store.parent.stat().st_mode & 0o077:
        return False
    return any(m.get("Type") == "tmpfs" and m.get("Destination") == "/root/.ollama"
               and m.get("RW") is True for m in mounts) and any(
        m.get("Type") == "bind" and m.get("Destination") == "/candidate-models"
        and m.get("Source") == expected and m.get("RW") is False for m in mounts
    )


def verify_isolation(project: str, target: str) -> dict[str, dict]:
    require(PROJECT.fullmatch(project) is not None, "candidate_project_suffix_required")
    gw, ol = (container(project, name) for name in ("gateway", "ollama"))
    port = str(urlsplit(target).port)
    require(gw["ports"].get("8000/tcp") == [{"HostIp": "127.0.0.1", "HostPort": port}],
            "target_not_verified_gateway_port")
    require(not any(bindings for name, bindings in gw["ports"].items() if name != "8000/tcp"),
            "unexpected_gateway_publication")
    require(not any(bindings for name, bindings in ol["ports"].items() if name != "11434/tcp"),
            "unexpected_ollama_publication")
    bindings = ol["ports"].get("11434/tcp") or []
    require(len(bindings) <= 1, "unexpected_ollama_publication")
    require(gw["id"] != ol["id"], "candidate_service_identity_collision")
    candidate_ids = {gw["id"], ol["id"]}
    network_names = set(gw["networks"]) | set(ol["networks"])
    private_shared = False
    for name in network_names:
        require(name.startswith(project + "-") or name.startswith(project + "_"),
                "candidate_attached_to_foreign_network")
        values = formatted("network", name, [".Internal", ".Driver", ".Containers"])
        require(len(values) == 3, "invalid_network_metadata")
        internal, driver, participants = values
        members = set(participants or {})
        require(driver == "bridge" and bool(members) and members <= candidate_ids,
                "foreign_network_members")
        if (internal is True and members == candidate_ids
                and name in gw["networks"] and name in ol["networks"]):
            require("ollama" in (ol["networks"][name].get("Aliases") or []),
                    "candidate_ollama_alias_missing")
            private_shared = True
    require(private_shared, "shared_internal_gateway_ollama_network_missing")
    # Print only the whitelisted value, never arbitrary container environment.
    template = (
        '{{range .Config.Env}}{{if eq (index (split . "=") 0) "OLLAMA_URL"}}'
        '{{println .}}{{end}}{{end}}'
    )
    backend = docker("container", "inspect", "--format", template, gw["id"])
    require(backend == "OLLAMA_URL=http://ollama:11434", "candidate_backend_not_verified")
    # Candidate must use its own model volume; never write a shared production volume.
    mounts = ol["mounts"]
    model_mounts = [x for x in mounts if x.get("Destination") == "/root/.ollama"]
    require(len(model_mounts) == 1, "dedicated_model_volume_required")
    mount = model_mounts[0]
    if expected := os.environ.get("V76_CANDIDATE_STORE"):
        require(candidate_store_isolated(mounts, expected), "private_readonly_candidate_store_required")
    else:
        require(mount.get("Type") == "volume" and mount.get("RW") is True
                and (str(mount.get("Name", "")).startswith(project + "-")
                     or str(mount.get("Name", "")).startswith(project + "_")),
                "dedicated_model_volume_required")
    require(not any(x.get("RW") for x in mounts if x is not mount),
            "unexpected_writable_ollama_mount")
    require(not any(x.get("RW") and not (x.get("Type") == "tmpfs"
                                        and x.get("Destination") == CONTAINER_TMPFS_DESTINATION)
                    for x in gw["mounts"]), "unexpected_writable_gateway_mount")
    return {"gateway": gw, "ollama": ol}


def residency(container_id: str) -> set[str]:
    require(CID.fullmatch(container_id) is not None, "invalid_container_id")
    lines = docker("exec", "-e", "OLLAMA_HOST=127.0.0.1:11434", container_id, "ollama", "ps").splitlines()
    require(bool(lines) and lines[0].split()[0] == "NAME", "invalid_ollama_residency")
    return {line.split()[0] for line in lines[1:] if line.strip()}


def cgroups(containers: dict[str, dict]) -> dict[str, Path]:
    result = {}
    for name, data in containers.items():
        try:
            rows = Path(f"/proc/{data['pid']}/cgroup").read_text().splitlines()
            path = next(row.removeprefix("0::") for row in rows if row.startswith("0::"))
            result[name] = runtime.cgroup_arg(name + "=/sys/fs/cgroup" + path)[1]
        except (OSError, StopIteration, argparse.ArgumentTypeError) as exc:
            raise Refused("candidate_cgroup_v2_unavailable") from exc
    require(len(set(result.values())) == 2, "candidate_cgroup_collision")
    return result


def mem_available_kib(row: dict) -> int:
    host = row.get("host") or {}
    available = host.get("memory_kib", {}).get("MemAvailable")
    require(type(available) is int and available >= RESERVE_MIB * 1024, "host_ram_reserve_breach")
    return available


def verify_resource_sample(row: dict) -> None:
    mem_available_kib(row)
    for cg in row.get("cgroups", {}).values():
        require(cg is not None and cg["memory_current_bytes"] is not None
                and "usage_usec" in cg["cpu_stat"]
                and {"oom", "oom_kill"} <= cg["memory_events"].keys(),
                "candidate_resource_observation_missing")


def validate_peak_resources(resources: dict) -> None:
    for label in ("gateway", "ollama"):
        row = resources["cgroups"][label]
        require(row["peak_memory_bytes"] is not None and row["events_delta"] == {"oom": 0, "oom_kill": 0},
                "candidate_oom_or_unverified_resources")


def metric_ok(n: object, maximum: float | None = None) -> bool:
    return type(n) in (int, float) and math.isfinite(n) and n > 0 and (maximum is None or n <= maximum)


def summarize_gate(rows: list[dict], repeat: int) -> tuple[list[dict], bool]:
    groups = []
    for phase, concurrency, protocol, count in [
        ("cold", 1, "legacy", 1),
        *[("warm", c, p, repeat * c) for p in ("legacy", "sse") for c in (1, 2)],
    ]:
        selected = [r for r in rows if (r["phase"], r["concurrency"], r["protocol"])
                    == (phase, concurrency, protocol)]
        passed = [r for r in selected if r.get("outcome") == "ok" and r.get("model") == MODEL
                  and metric_ok(r.get("latency_s")) and metric_ok(r.get("completion_tokens"))
                  and (protocol != "sse" or metric_ok(r.get("ttft_s")))]
        latency = bench.quantiles([r["latency_s"] for r in passed])
        ttft = bench.quantiles([r["ttft_s"] for r in passed if r.get("ttft_s") is not None])
        threshold = THRESHOLDS["cold" if phase == "cold" else f"warm_{concurrency}"]
        ok = (len(passed) == len(selected) == count
              and metric_ok(latency["p95"], threshold["latency_s"])
              and (protocol != "sse" or metric_ok(ttft["p95"], threshold["ttft_s"])))
        groups.append({"phase": phase, "protocol": protocol, "concurrency": concurrency,
                       "expected": count, "attempted": len(selected), "success": len(passed),
                       "failed_or_missing": count - len(passed), "latency_s": latency, "ttft_s": ttft,
                       "effective_tokens_s": bench.quantiles([r["effective_tokens_s"] for r in passed
                                                              if metric_ok(r.get("effective_tokens_s"))]),
                       "pass": ok})
    return groups, all(g["pass"] for g in groups)


async def run(a: argparse.Namespace, keys: list[str], report: dict) -> None:
    rows = report["samples"]
    containers = await asyncio.to_thread(verify_isolation, a.project, a.target)
    cg = cgroups(containers)
    initial = runtime.snapshot(cg)
    verify_resource_sample(initial)
    require(mem_available_kib(initial) >= RESERVE_MIB * 1024
            + containers["ollama"]["memory_bytes"] // 1024,
            "cold_load_ram_headroom_insufficient")
    ol = containers["ollama"]["id"]
    require(not await asyncio.to_thread(residency, ol), "candidate_model_already_loaded")
    report["isolation_verified"] = True
    report["cold_residency_verified"] = True
    report["candidate_resource_limits"] = {
        label: {k: v[k] for k in ("memory_bytes", "nano_cpus")} for label, v in containers.items()
    }
    started = time.monotonic()
    initial["offset_s"] = 0.0
    resource_samples = [initial]
    stop = asyncio.Event()
    violation = asyncio.Event()

    async def monitor() -> None:
        while not stop.is_set():
            try:
                row = runtime.snapshot(cg)
                row["offset_s"] = time.monotonic() - started
                resource_samples.append(row)
                verify_resource_sample(row)
            except Refused:
                violation.set()
                return
            try:
                await asyncio.wait_for(stop.wait(), timeout=0.5)
            except TimeoutError:
                pass

    async def measured(c: int, protocol: str, phase: str, rep: int) -> None:
        require(not violation.is_set(), "host_or_cgroup_guard")
        tasks = [asyncio.create_task(bench.measure_one(
            client, base=a.target, protocol=protocol, key=keys[i], case="short",
            model=MODEL, timeout=a.timeout,
        )) for i in range(c)]
        alarm = asyncio.create_task(violation.wait())
        batch = asyncio.gather(*tasks)
        try:
            done, _ = await asyncio.wait({batch, alarm}, return_when=asyncio.FIRST_COMPLETED)
            require(alarm not in done, "host_or_cgroup_guard")
            for idx, row in enumerate(await batch):
                # measure_one never records prompt, response body, auth, or error text.
                rows.append({**row, "phase": phase, "protocol": protocol, "repeat": rep,
                             "concurrency": c, "virtual_user": idx + 1})
        finally:
            alarm.cancel()
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(batch, alarm, return_exceptions=True)

    sampler = asyncio.create_task(monitor())
    try:
        async with httpx.AsyncClient(timeout=a.timeout, trust_env=False, follow_redirects=False) as client:
            response = await client.get(a.target + "/readyz", timeout=5)
            payload = response.json()
            require(response.status_code == 200 and isinstance(payload, dict)
                    and payload.get("status") == "ready" and payload.get("model") == MODEL,
                    "candidate_not_ready")
            await measured(1, "legacy", "cold", 1)
            require(rows[-1]["outcome"] == "ok", "cold_inference_failed")
            for protocol in ("legacy", "sse"):
                for concurrency in (1, 2):
                    for rep in range(1, a.repeat + 1):
                        await asyncio.sleep(a.pause)
                        require(not violation.is_set(), "host_or_cgroup_guard")
                        require(await asyncio.to_thread(residency, ol) == {MODEL},
                                "warm_residency_not_verified")
                        await measured(concurrency, protocol, "warm", rep)
                        # Avoid continuing load after a timeout, rejection, bad protocol, etc.
                        require(all(r["outcome"] == "ok" for r in rows[-concurrency:]),
                                "warm_inference_failed")
                        # A response cannot establish model residency; verify actual isolated engine.
            report["warm_residency_verified"] = True
    finally:
        stop.set()
        await sampler
        final = runtime.snapshot(cg)
        final["offset_s"] = time.monotonic() - started
        resource_samples.append(final)
        runtime.derive(resource_samples)
        report["resources"] = runtime.summary(resource_samples, sorted(cg))
        verify_resource_sample(final)
        require(not violation.is_set(), "host_or_cgroup_guard")
        validate_peak_resources(report["resources"])
    after = await asyncio.to_thread(verify_isolation, a.project, a.target)
    for label, before in containers.items():
        require(all(after[label][k] == before[k] for k in ("id", "pid", "started", "restarts")),
                "candidate_restarted_during_measurement")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", required=True, type=bench.loopback_target)
    parser.add_argument("--project", required=True)
    parser.add_argument("--model", default=MODEL, choices=[MODEL])
    parser.add_argument("--confirm-demo", choices=["ISOLATED_SYNTHETIC_DEMO"], required=True)
    parser.add_argument("--repeat", type=int, default=5)
    parser.add_argument("--pause", type=float, default=6)
    parser.add_argument("--timeout", type=float, default=60)
    parser.add_argument("--out", type=Path, required=True)
    a = parser.parse_args(argv)
    if (urlsplit(a.target).hostname != "127.0.0.1" or not PROJECT.fullmatch(a.project)
            or not 1 <= a.repeat <= 5 or not 0 <= a.pause <= 30 or not 10 <= a.timeout <= 90):
        parser.error("target/project/repeat/pause/timeout outside safe bounds")
    try:
        keys = json.loads(os.getenv("DSIG_BENCHMARK_KEYS", "[]"))
        require(isinstance(keys, list) and 2 <= len(keys) <= 5
                and all(isinstance(k, str) and 32 <= len(k) <= 256 and k.isascii()
                        and all(33 <= ord(c) <= 126 for c in k) for k in keys)
                and len(set(keys)) == len(keys), "two_distinct_temporary_chat_keys_required")
    except (ValueError, Refused):
        parser.error("DSIG_BENCHMARK_KEYS must contain distinct temporary chat keys")
    os.umask(0o077)
    report = {"schema": "dsig_phase8b_performance_gate_v1", "model": MODEL,
              "started_utc": datetime.now(UTC).isoformat(), "samples": [],
              "repeat_per_protocol_concurrency": a.repeat, "pause_s": a.pause, "timeout_s": a.timeout,
              "thresholds": THRESHOLDS, "isolation_verified": False, "cold_residency_verified": False,
              "warm_residency_verified": False, "production_qualified": False,
              "verdict": "NO_GO", "errors": []}
    try:
        with a.out.open("x", encoding="utf-8") as out:
            try:
                asyncio.run(run(a, keys, report))
            except Refused as exc:
                report["errors"].append(str(exc))
            except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, httpx.HTTPError):
                report["errors"].append("qualification_runtime_error")
            groups, success = summarize_gate(report["samples"], a.repeat)
            report["groups"] = groups
            if (success and not report["errors"] and report["isolation_verified"]
                    and report["cold_residency_verified"] and report["warm_residency_verified"]
                    and "resources" in report):
                report["verdict"] = "ISOLATED_PERFORMANCE_PASS"
            report["ended_utc"] = datetime.now(UTC).isoformat()
            json.dump(report, out, ensure_ascii=False, indent=2)
            out.write("\n")
    except FileExistsError:
        parser.error("existing evidence file; choose a fresh path")
    print(report["verdict"])
    return 0 if report["verdict"] == "ISOLATED_PERFORMANCE_PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
