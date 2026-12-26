#!/usr/bin/env python3
"""Sequential evaluation of installed Ollama models inside network-none containers."""

from __future__ import annotations

import argparse
import concurrent.futures
import fcntl
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.request import ProxyHandler, Request, build_opener

import v75_embedding_eval
from gsp_phase8b_eval import DATA, ROOT, NoRedirect, decode_answer, load_dataset, prompt, score
from v7_model_store import (
    DIGEST,
    GIB,
    MODEL_LIMITS_GIB,
    SOURCE,
    Refused,
    SafetyStop,
    copy_model,
    docker,
    mem_available,
    require,
    sha256,
    snapshot,
    source_models_path,
)

ALL_MODEL_LIMITS_GIB = {**MODEL_LIMITS_GIB, v75_embedding_eval.MODEL: 4}
CPU_LIMIT = 2
RESERVE = 3 * GIB
CONFIG = {"temperature": 0, "seed": 42, "num_predict": 192, "num_ctx": 2048, "num_thread": CPU_LIMIT}
# Deadline for each inference (allow CPU-only heavy models). Does not mean acceptable SLO.
TIMEOUT = 180


def stamp() -> str:
    return datetime.now(UTC).isoformat()


def quantiles(values: list[float]) -> dict[str, float | None]:
    data = sorted(values)
    return {
        key: round(data[math.ceil(q * len(data)) - 1], 6) if data else None
        for key, q in (("p50", 0.50), ("p95", 0.95), ("p99", 0.99), ("max", 1.0))
    }


def ns_isolated() -> bool:
    interfaces = {
        line.split(":", 1)[0].strip() for line in Path("/proc/self/net/dev").read_text().splitlines()[2:]
    }
    return os.stat("/proc/self/ns/net").st_ino != os.stat("/proc/1/ns/net").st_ino and interfaces == {"lo"}


class Api:
    """HTTP is available only in the candidate's network namespace; no proxy or redirect."""

    def __init__(self) -> None:
        require(ns_isolated(), "worker_not_in_candidate_network_namespace")
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def request(self, path: str, body: dict[str, Any] | None = None) -> Any:
        require(path in {"/api/tags", "/api/ps", "/api/generate", "/api/embed"}, "unsupported_ollama_api")
        request = Request(  # noqa: S310 - fixed loopback in network-none namespace
            "http://127.0.0.1:11434" + path,
            data=json.dumps(body).encode() if body else None,
            headers={"Content-Type": "application/json"},
        )
        return self.opener.open(request, timeout=TIMEOUT)

    def info(self, path: str) -> dict[str, Any]:
        with self.request(path) as response:
            raw = response.read(2_000_001)
        require(len(raw) <= 2_000_000, "ollama_response_too_large")
        return decode_answer(raw.decode())

    def embedding(self, model: str, texts: list[str]) -> dict[str, Any]:
        with self.request("/api/embed", {"model": model, "input": texts, "keep_alive": "2m"}) as response:
            raw = response.read(2_000_001)
        require(len(raw) <= 2_000_000, "ollama_response_too_large")
        result = decode_answer(raw.decode())
        require(result.get("model") in {model, model.removesuffix(":latest")}, "embedding_model_mismatch")
        return result

    def run(self, model: str, row: dict[str, Any]) -> dict[str, Any]:
        start = time.monotonic()
        ttft = None
        pieces = []
        final = None
        size = 0
        with self.request(
            "/api/generate",
            {
                "model": model,
                "prompt": prompt(row),
                "stream": True,
                "think": False,
                "format": "json",
                "keep_alive": "2m",
                "options": CONFIG,
            },
        ) as response:
            while chunk := response.readline(2_000_001):
                size += len(chunk)
                require(size <= 4_000_000 and len(chunk) <= 2_000_000, "ollama_response_too_large")
                require(time.monotonic() - start <= TIMEOUT, "generation_deadline_exceeded")
                item = decode_answer(chunk.decode())
                require(not item.get("error") and item.get("model") == model, "invalid_ollama_response")
                part = item.get("response", "")
                require(isinstance(part, str), "invalid_ollama_chunk")
                if part:
                    if ttft is None:
                        ttft = time.monotonic() - start
                    pieces.append(part)
                if item.get("done") is True:
                    final = item
                    break
        duration = time.monotonic() - start
        require(final is not None and ttft is not None, "incomplete_generation")
        count, eval_ns, load_ns = (
            final.get("eval_count"),
            final.get("eval_duration"),
            final.get("load_duration"),
        )
        require(
            type(count) is int
            and count > 0
            and type(eval_ns) is int
            and eval_ns > 0
            and type(load_ns) is int
            and load_ns >= 0,
            "missing_generation_metrics",
        )
        try:
            correctness = score(row["expected"], decode_answer("".join(pieces)))
        except (ValueError, TypeError):
            correctness = False
        return {
            "id": row["id"],
            "category": row["category"],
            "status": "OK",
            "correct": correctness,
            "latency_s": duration,
            "ttft_s": ttft,
            "completion_tokens": count,
            "tokens_per_s": count * 1_000_000_000 / eval_ns,
            "load_s": load_ns / 1_000_000_000,
        }


def sample(api: Api, model: str, row: dict[str, Any]) -> dict[str, Any]:
    try:
        return api.run(model, row)
    except (OSError, ValueError, Refused, TypeError, KeyError) as exc:
        return {"id": row["id"], "category": row["category"], "status": "ERROR", "error": type(exc).__name__}


def throughput(rows: list[dict[str, Any]], elapsed: float) -> dict[str, Any]:
    """Group wall clock includes failures and waiting. Count only successful outputs."""
    if not math.isfinite(elapsed) or elapsed <= 0:
        raise ValueError("invalid_elapsed_time")
    completed = [r for r in rows if r["status"] == "OK"]
    tokens = sum(r["completion_tokens"] for r in completed)
    return {
        "elapsed_s": elapsed,
        "successful_requests_per_s": len(completed) / elapsed if rows else None,
        "aggregate_completion_tokens_per_s": tokens / elapsed if rows else None,
        "successful_completion_tokens": tokens,
    }


def summarize_group(
    phase: str, concurrency: int, expected: int, rows: list[dict[str, Any]]
) -> dict[str, Any]:
    completed = [row for row in rows if row["status"] == "OK"]
    return {
        "phase": phase,
        "concurrency": concurrency,
        "expected": expected,
        "completed": len(completed),
        "errors": len(rows) - len(completed),
        "not_executed": max(0, expected - len(rows)),
        "error_rate_attempted": (len(rows) - len(completed)) / len(rows) if rows else None,
        **{
            metric: quantiles([row[metric] for row in completed])
            for metric in ("latency_s", "ttft_s", "tokens_per_s", "load_s")
        },
    }


def summarize_accuracy(rows: list[dict[str, Any]], expected: int) -> dict[str, Any]:
    passed = sum(row["status"] == "OK" and row.get("correct") is True for row in rows)
    errors = sum(row["status"] != "OK" for row in rows)
    return {
        "expected": expected,
        "executed": len(rows),
        "passed": passed,
        "errors": errors,
        "incorrect": len(rows) - passed - errors,
        "not_executed": max(0, expected - len(rows)),
        "accuracy_all_cases": passed / expected,
        "latency_s": quantiles(
            [r["latency_s"] for r in rows if r.get("status") == "OK" and "latency_s" in r]
        ),
        "ttft_s": quantiles([r["ttft_s"] for r in rows if r.get("status") == "OK" and "ttft_s" in r]),
        "tokens_per_s": quantiles(
            [r["tokens_per_s"] for r in rows if r.get("status") == "OK" and "tokens_per_s" in r]
        ),
        "by_category": {
            category: {
                "attempted": len(group),
                "passed": sum(r.get("correct") is True for r in group),
                "errors": sum(r["status"] != "OK" for r in group),
            }
            for category in sorted({r["category"] for r in rows})
            for group in [[r for r in rows if r["category"] == category]]
        },
    }


def levels(maximum: int) -> tuple[int, ...]:
    require(maximum in (2, 4, 8), "invalid_load_level")
    require(maximum == 2 or os.getenv("V77_STRICT") == "1", "strict_supervisor_required")
    return tuple(n for n in (1, 2, 4, 8) if n <= maximum)


def load_guard(group: Path, limit: int, swap: int) -> None:
    data = resource_data(group)
    if (
        data["oom"] or data["oom_kill"]
        or data["peak_memory_bytes"] * 10 >= limit * 9
        or mem_available() < 12 * GIB
        or os.getloadavg()[0] >= 7
        or counters(Path("/proc/vmstat"))["pswpout"] > swap
        or shutil.disk_usage(ROOT).free < 20 * GIB
    ):
        raise SafetyStop("extended_load_pressure")


def worker(model: str, digest: str, repeat: int, expected_namespace: int,
           maximum: int = 2, pid: int = 0) -> int:
    plan = levels(maximum)
    candidate = cgroup(pid) if maximum > 2 else None
    swap = counters(Path("/proc/vmstat"))["pswpout"] if candidate else 0
    require(
        model in ALL_MODEL_LIMITS_GIB and DIGEST.fullmatch(digest) is not None and 3 <= repeat <= 10,
        "invalid_worker_parameters",
    )
    require(
        ns_isolated() and os.stat("/proc/self/ns/net").st_ino == expected_namespace,
        "network_namespace_changed",
    )
    api = Api()
    for attempt in range(60):
        try:
            tags = api.info("/api/tags")
            break
        except OSError:
            if attempt == 59:
                raise Refused("ollama_startup_timeout") from None
            time.sleep(1)
    models = tags.get("models", [])
    require(
        len(models) == 1
        and models[0].get("name") == model
        and str(models[0].get("digest", "")).removeprefix("sha256:") == digest,
        "model_identity_mismatch",
    )
    require(api.info("/api/ps").get("models") == [], "cold_residency_not_verified")
    if model == v75_embedding_eval.MODEL:
        print(json.dumps(v75_embedding_eval.evaluate(api, repeat)))
        return 0
    rows = load_dataset()
    # Cold request and warm fixed-prompt load measure transport/inference, not business coverage.
    performance = []
    started = time.monotonic()
    cold = sample(api, model, rows[0])
    elapsed = time.monotonic() - started
    performance.append(summarize_group("cold", 1, 1, [cold]))
    performance[-1].update(throughput([cold], elapsed))
    if cold["status"] != "OK":
        print(
            json.dumps(
                {
                    "performance": {"groups": performance},
                    "accuracy": summarize_accuracy([], 100),
                    "cases": [],
                    "status": "FAIL",
                    "incident": "cold_request_failed",
                }
            )
        )
        return 1
    for concurrency in plan:
        group_rows = []
        started = time.monotonic()
        with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
            for _ in range(repeat):
                if candidate:
                    load_guard(candidate, ALL_MODEL_LIMITS_GIB[model] * GIB, swap)
                batch = list(pool.map(lambda row: sample(Api(), model, row), [rows[0]] * concurrency))
                group_rows.extend(batch)
                if candidate and any(row["status"] != "OK" for row in batch):
                    break
        elapsed = time.monotonic() - started
        group = summarize_group("warm", concurrency, repeat * concurrency, group_rows)
        group.update(throughput(group_rows, elapsed))
        performance.append(group)
        if candidate and group["completed"] != group["expected"]:
            print(json.dumps({"performance": {"groups": performance}, "status": "FAIL"}))
            return 1
    evaluated = []
    consecutive_errors = 0
    for row in rows:
        measured = sample(api, model, row)
        evaluated.append(measured)
        print(
            f"{model} {row['id']} {measured['status']} correct={measured.get('correct')}",
            file=sys.stderr,
            flush=True,
        )
        consecutive_errors = consecutive_errors + 1 if measured["status"] == "ERROR" else 0
        if consecutive_errors == 3:
            break
    accuracy = summarize_accuracy(evaluated, len(rows))
    # PASS means complete technical benchmark, NOT 100% model business correctness or deployment approval.
    completed = (
        accuracy["executed"] == accuracy["expected"]
        and accuracy["errors"] == 0
        and all(group["completed"] == group["expected"] for group in performance)
    )
    print(
        json.dumps(
            {
                "performance": {"groups": performance},
                "accuracy": accuracy,
                "cases": evaluated,
                "status": "PASS" if completed else "FAIL",
            }
        )
    )
    return 0 if completed else 1


def cgroup(pid: int) -> Path:
    lines = Path(f"/proc/{pid}/cgroup").read_text().splitlines()
    matches = [line[3:] for line in lines if line.startswith("0::/")]
    require(len(matches) == 1, "cgroup_v2_required")
    result = (Path("/sys/fs/cgroup") / matches[0].lstrip("/")).resolve()
    require(
        result.is_relative_to(Path("/sys/fs/cgroup")) and result != Path("/sys/fs/cgroup"),
        "not_a_candidate_cgroup",
    )
    return result


def counters(path: Path) -> dict[str, int]:
    return {key: int(value) for key, value in (line.split() for line in path.read_text().splitlines())}


def resource_data(path: Path) -> dict[str, int]:
    events, cpu = counters(path / "memory.events"), counters(path / "cpu.stat")
    return {
        "peak_memory_bytes": int((path / "memory.peak").read_text()),
        "cpu_usage_usec": cpu["usage_usec"],
        "oom": events["oom"],
        "oom_kill": events["oom_kill"],
    }


def assert_production(before: list[dict[str, Any]]) -> None:
    if snapshot() != before:
        raise SafetyStop("production_snapshot_changed")
    if mem_available() < RESERVE:
        raise SafetyStop("host_memory_reserve_breached")


def cleanup_candidate(cid: str, label: str) -> None:
    found = docker(
        "inspect", "--type=container", "--format", '{{index .Config.Labels "dsig.qualification"}}', cid
    )
    require(found == label, "candidate_ownership_not_verified")
    docker("rm", "-f", "-v", cid)


def create_candidate(label: str, result: dict[str, Any], args: list[str]) -> str:
    try:
        cid = docker(*args)
        require(DIGEST.fullmatch(cid) is not None, "invalid_created_container_id")
        return cid
    except Refused:
        # A daemon timeout can happen after create committed. Recover only this fresh UUID label.
        try:
            ids = docker(
                "ps", "-aq", "--no-trunc", "--filter", f"label=dsig.qualification={label}"
            ).splitlines()
            require(len(ids) <= 1 and all(DIGEST.fullmatch(x) for x in ids), "candidate_creation_ambiguous")
            if ids:
                cleanup_candidate(ids[0], label)
                result["cleanup"] = "PASS"
        except Refused as exc:
            result["cleanup"] = "FAIL"
            raise SafetyStop("candidate_creation_cleanup_failed") from exc
        raise


def stage_deadline() -> float | None:
    """One budget for all models, including time spent staging verified copies."""
    if os.getenv("V77_STRICT") != "1":
        return None
    remaining = int(os.getenv("V77_STAGE_SECONDS", "7140"))
    require(0 < remaining <= 7140, "invalid_stage_budget")
    return time.monotonic() + remaining


def check_budget(deadline: float | None) -> None:
    if deadline is not None and time.monotonic() >= deadline:
        raise SafetyStop("multimodel_stage_budget_exhausted")


def run_candidate(
    stage: Path,
    model: str,
    copied: dict[str, Any],
    image: str,
    repeat: int,
    before: list[dict[str, Any]],
    result: dict[str, Any],
    stage_end: float | None = None,
) -> None:
    check_budget(stage_end)
    maximum = result["max_concurrency"]
    limit = ALL_MODEL_LIMITS_GIB[model] * GIB
    if mem_available() < RESERVE + limit:
        raise SafetyStop("insufficient_model_load_memory_headroom")
    label = "dsig-v72-" + uuid.uuid4().hex
    require(re.fullmatch(r"sha256:[a-f0-9]{64}", image) is not None, "invalid_local_image_id")
    require(docker("image", "inspect", "--format", "{{.Id}}", image) == image, "local_image_mismatch")
    cid = create_candidate(
        label,
        result,
        [
            "create",
            "--pull=never",
            "--name",
            label,
            "--label",
            f"dsig.qualification={label}",
            "--network",
            "none",
            "--cpus",
            str(CPU_LIMIT),
            "--memory",
            str(limit),
            "--memory-swap",
            str(limit),
            "--pids-limit",
            "512",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--mount",
            f"type=bind,source={stage.resolve()},target=/root/.ollama/models",
            "-e",
            "OLLAMA_MODELS=/root/.ollama/models",
            "-e",
            "OLLAMA_HOST=127.0.0.1:11434",
            "-e",
            "OLLAMA_NO_CLOUD=1",
            "-e",
            "OLLAMA_NUM_PARALLEL=1",
            "-e",
            "OLLAMA_MAX_LOADED_MODELS=1",
            "-e",
            f"OLLAMA_MAX_QUEUE={max(4, maximum)}",
            "-e",
            "OLLAMA_CONTEXT_LENGTH=2048",
            "-e",
            "LLAMA_ARG_CACHE_RAM=256",
            "-e",
            "OLLAMA_KEEP_ALIVE=2m",
            "--entrypoint",
            "/bin/ollama",
            image,
            "serve",
        ],
    )
    process = None
    try:
        docker("start", cid)
        fields = [
            ".State.Pid",
            ".HostConfig.NetworkMode",
            ".NetworkSettings.Ports",
            ".HostConfig.Memory",
            ".HostConfig.NanoCpus",
            ".Image",
            ".Mounts",
        ]
        raw = docker(
            "inspect",
            "--type=container",
            "--format",
            "[" + ",".join("{{json " + f + "}}" for f in fields) + "]",
            cid,
        )
        pid, network, ports, memory, cpus, actual_image, mounts = json.loads(raw)
        require(
            pid > 0
            and network == "none"
            and not any((ports or {}).values())
            and memory == limit
            and cpus == CPU_LIMIT * 10**9
            and actual_image == image
            and len(mounts) == 1
            and mounts[0]["Source"] == str(stage.resolve())
            and mounts[0]["Destination"] == "/root/.ollama/models",
            "candidate_isolation_unverified",
        )
        result["isolation_verified"] = True
        group = cgroup(pid)
        require(group.name in {cid, f"docker-{cid}.scope"}, "candidate_cgroup_identity_mismatch")
        initial = resource_data(group)
        swap = counters(Path("/proc/vmstat"))["pswpout"] if maximum > 2 else 0
        measured_start = time.monotonic()
        # Open the namespace FD before spawning: avoids targeting a recycled PID.
        with open(f"/proc/{pid}/ns/net", "rb") as ns:
            fd = ns.fileno()
            inode = os.fstat(fd).st_ino
            require(inode != os.stat("/proc/self/ns/net").st_ino, "candidate_has_host_network")
            assert_production(before)
            process = subprocess.Popen(  # noqa: S603 - fixed nsenter, namespace descriptor, controlled args
                [
                    "/usr/bin/nsenter",
                    f"--net=/proc/self/fd/{fd}",
                    "--",
                    sys.executable,
                    str(Path(__file__).resolve()),
                    "--worker",
                    model,
                    copied["manifest_sha256"],
                    str(repeat),
                    str(inode), str(maximum), str(pid),
                ],
                pass_fds=(fd,),
                stdout=subprocess.PIPE,
                text=True,
            )
            deadline = time.monotonic() + 7 * 3600 if stage_end is None else stage_end
            while True:
                assert_production(before)
                check_budget(stage_end)
                require(time.monotonic() < deadline, "model_benchmark_deadline_exceeded")
                if maximum > 2:
                    load_guard(group, limit, swap)
                data = resource_data(group)
                if data["oom"] or data["oom_kill"]:
                    raise SafetyStop("candidate_oom_detected")
                try:
                    raw, _ = process.communicate(timeout=2)
                    break
                except subprocess.TimeoutExpired:
                    continue
        final = resource_data(group)
        result["resources"] = {
            "peak_memory_bytes": final["peak_memory_bytes"],
            "cpu_usage_usec_delta": final["cpu_usage_usec"] - initial["cpu_usage_usec"],
            "oom": final["oom"],
            "oom_kill": final["oom_kill"],
            "memory_limit_bytes": limit,
            "cpu_limit": CPU_LIMIT,
            "mean_cpu_cores": (final["cpu_usage_usec"] - initial["cpu_usage_usec"])
            / (1_000_000 * max(time.monotonic() - measured_start, 0.001)),
        }
        if final["oom"] or final["oom_kill"]:
            raise SafetyStop("candidate_oom_detected")
        assert_production(before)
        result.update(json.loads(raw))
        require((process.returncode == 0) == (result["status"] == "PASS"), "worker_result_inconsistent")
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            process.communicate()
        state_unknown = False
        oom_killed = False
        try:
            state = json.loads(
                docker(
                    "inspect",
                    "--type=container",
                    "--format",
                    "[{{json .State.Status}},{{json .State.OOMKilled}},"
                    "{{json .State.ExitCode}},{{json .RestartCount}}]",
                    cid,
                )
            )
            require(
                isinstance(state, list) and len(state) == 4 and type(state[1]) is bool,
                "invalid_candidate_state",
            )
            result["container_state"] = dict(
                zip(("status", "oom_killed", "exit_code", "restarts"), state, strict=True)
            )
            oom_killed = state[1]
        except (Refused, ValueError):
            state_unknown = True
        try:
            cleanup_candidate(cid, label)
        except Refused as exc:
            result["cleanup"] = "FAIL"
            raise SafetyStop("candidate_cleanup_failed") from exc
        result["cleanup"] = "PASS"
        if state_unknown or oom_killed:
            raise SafetyStop("candidate_oom_or_unknown_exit_state")


def report_checkpoint(path: Path, report: dict[str, Any]) -> None:
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as out:
        json.dump(report, out, indent=2, ensure_ascii=False)
        out.write("\n")
        temp = out.name
    os.replace(temp, path)


def run(args: argparse.Namespace) -> int:
    # Prevent additional local multimodel runs from competing, including manual invocations.
    report = {
        "schema_version": 1,
        "started_at": stamp(),
        "scope": "raw synthetic generation and embedding retrieval; no production traffic",
        "corpus_role": "historical_known_regression_not_independent_holdout",
        "verdict": "NO-GO",
        "dataset_sha256": sha256(DATA),
        "generation_options": CONFIG,
        "models_requested": args.models,
        "max_concurrency": args.max_concurrency,
        "models": [],
        "production_snapshot": "NOT_EXECUTED",
    }
    destination = args.output.resolve()
    fd = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    report_checkpoint(destination, report)
    before = None
    lock_fd = None
    try:
        require(
            os.geteuid() == 0 and len(os.sched_getaffinity(0)) >= CPU_LIMIT + 2, "root_and_four_cpus_required"
        )
        require(Path("/usr/bin/nsenter").is_file(), "nsenter_required")
        # The local Docker qualification lock path is not a production configuration file.
        stage_end = stage_deadline()
        lock_fd = os.open(
            "/run/lock/dsig-v72-multimodel.lock", os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600
        )
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        before = snapshot()
        report["production_before"] = before
        image = before[0]["image"]
        model_root = source_models_path(args.source)
        report["code_commit"] = subprocess.run(  # noqa: S603 - fixed local read-only command
            ["/usr/bin/git", "rev-parse", "HEAD"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,  # noqa: S607
        ).stdout.strip()
        def guard_copy() -> None:
            check_budget(stage_end)
            assert_production(before)

        for model in args.models:
            guard_copy()
            print(f"=== {model} ===", flush=True)
            result = {"model": model, "image_id": image, "status": "FAIL", "cleanup": "NOT_NEEDED"}
            result["max_concurrency"] = args.max_concurrency
            report["models"].append(result)
            stage = Path(tempfile.mkdtemp(prefix="dsig-model-", dir=destination.parent))
            try:
                copied = copy_model(args.source, model_root, model, stage, guard_copy)
                result.update(copied)
                run_candidate(stage, model, copied, image, args.repeat, before, result, stage_end)
                check_budget(stage_end)
            except SafetyStop:
                result["status"] = "FAIL"
                raise
            except (Refused, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
                result["status"] = "FAIL"
                result["incident"] = str(exc) if isinstance(exc, Refused) else type(exc).__name__
            finally:
                if result["cleanup"] != "FAIL":
                    shutil.rmtree(stage)
                report_checkpoint(destination, report)
            if args.max_concurrency > 2 and result["status"] != "PASS":
                raise SafetyStop("extended_load_failure")
            print(f"{model}: {result['status']}; raw correctness: {result.get('accuracy', {})}", flush=True)
        if all(m["status"] == "PASS" for m in report["models"]):
            report["verdict"] = (
                "MEASURED" if set(args.models) == set(ALL_MODEL_LIMITS_GIB) else "MEASURED_SUBSET"
            )
    except (Refused, OSError, ValueError, KeyboardInterrupt, subprocess.SubprocessError) as exc:
        report["verdict"] = "NO-GO"
        report["incident"] = str(exc) if isinstance(exc, Refused) else type(exc).__name__
    finally:
        if before is not None:
            try:
                after = snapshot()
                report["production_after"] = after
                report["production_snapshot"] = "PASS" if before == after else "FAIL"
            except SafetyStop:
                report["production_snapshot"] = "FAIL"
        if report["production_snapshot"] != "PASS":
            report["verdict"] = "NO-GO"
        observed = {item["model"] for item in report["models"]}
        report["models_not_executed"] = [model for model in args.models if model not in observed]
        report["finished_at"] = stamp()
        report_checkpoint(destination, report)
        if lock_fd is not None:
            os.close(lock_fd)
    return 0 if report["verdict"] in {"MEASURED", "MEASURED_SUBSET"} else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=[SOURCE], default=SOURCE)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--models", default=",".join(ALL_MODEL_LIMITS_GIB))
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--max-concurrency", type=int, choices=(2, 4, 8), default=2)
    args = parser.parse_args(argv)
    if args.max_concurrency > 2 and os.getenv("V77_STRICT") != "1":
        parser.error("extended load requires V77_STRICT=1")
    args.models = args.models.split(",")
    if (
        not args.models
        or len(set(args.models)) != len(args.models)
        or any(m not in ALL_MODEL_LIMITS_GIB for m in args.models)
    ):
        parser.error("only distinct installed model identifiers from the qualification allowlist")
    if not 3 <= args.repeat <= 10:
        parser.error("repeat must be between 3 and 10")
    if args.output.exists() or args.output.is_symlink() or not args.output.parent.is_dir():
        parser.error("output must be a new file under an existing report directory")
    return run(args)


if __name__ == "__main__":
    # SIGTERM from the V7 parent must take the same cleanup path as Ctrl-C.
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    if len(sys.argv) == 8 and sys.argv[1] == "--worker":
        sys.exit(worker(sys.argv[2], sys.argv[3], int(sys.argv[4]), int(sys.argv[5]),
                        int(sys.argv[6]), int(sys.argv[7])))
    sys.exit(main())
