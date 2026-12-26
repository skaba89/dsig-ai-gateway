"""Publish only known gate names and states, never raw service output."""

import csv
import hashlib
import json
import os
import re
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
    raw = fresh("gates.tsv")
    rows = list(csv.DictReader(raw.decode(errors="replace").splitlines(), delimiter="\t"))
    if any(len(row) != 2 or None in row or not row.get("status") for row in rows):
        rows = []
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
        interrupted=rc in (130, 143),
        source_sha256=hashlib.sha256(raw).hexdigest() if raw else None,
        production_identity="PASS" if same else "BLOCKED",
        requested_checks="PASS" if ok else "BLOCKED",
        technical="NO-GO",
        cap85="NO-GO",
        deployment=False,
        backup_restore="PARTIAL" if gates["integration"] == "PASS" else "NOT_EXECUTED",
        saas_acceptance="NOT_EXECUTED",
        human_review="NOT_EXECUTED",
    )


MODELS = ("qwen3:0.6b", "qwen3:1.7b", "qwen3:4b", "qwen3:8b", "gsp-qwen3:1.7b", "bge-m3:latest")


def require(ok: bool) -> None:
    if not ok:
        raise ValueError("invalid benchmark")


def number(value: object) -> float:
    if isinstance(value, (float, int)) and not isinstance(value, bool) and 0 <= value < 1e18:
        return value
    raise ValueError("invalid metric")


def count(value: object) -> int:
    if type(value) is not int or value < 0 or value >= 10**18:
        raise ValueError("invalid count")
    return value


def digest(value: str) -> str:
    require(bool(re.fullmatch("[0-9a-f]{64}", value)))
    return value


def model_summary(item: dict, maximum: int = 2) -> dict:
    name = item["model"]
    require(name in MODELS and item["status"] == "PASS" and item["cleanup"] == "PASS")
    require(
        item["verified"] is True
        and item["isolation_verified"] is True
        and item["container_state"]["oom_killed"] is False
    )
    resource = item["resources"]
    require(count(resource["oom"]) == count(resource["oom_kill"]) == 0)
    peak = count(resource["peak_memory_bytes"])
    require(0 < peak <= count(resource["memory_limit_bytes"]))
    score = item["accuracy"]
    expected = count(score["expected"])
    passed = count(score["passed"])
    require(0 < expected == count(score["executed"]) and passed <= expected)
    require(count(score["errors"]) == 0 and count(score["incorrect"]) == expected - passed)
    result: dict = dict(
        model=name,
        manifest_sha256=digest(item["manifest_sha256"]),
        peak_memory_bytes=peak,
        mean_cpu_cores=number(resource["mean_cpu_cores"]),
        oom=0,
        technical="PASS",
        passed=passed,
        expected=expected,
        accuracy=passed / expected,
        errors=0,
    )
    if name == MODELS[-1]:
        require(count(item["dimensions"]) == 1024 and item["task"] == "embedding_retrieval")
        warm = item["warm_batches_s"]
        require(isinstance(warm, list) and 3 <= len(warm) <= 10 and expected == 5 * (len(warm) + 1))
        semantic = "PASS" if passed == expected else "FAIL"
        require(item["semantic_gate"] == semantic)
        result.update(
            dimensions=1024,
            cold_batch_s=number(item["cold_batch_s"]),
            warm_batches_s=[number(v) for v in warm],
            semantic_gate=semantic,
        )
        if "mrr" in item:
            for field in ("mrr", "recall_at_1", "recall_at_3", "recall_at_5"):
                result[field] = number(item[field])
                require(result[field] <= 1)
            require(result["recall_at_1"] <= result["recall_at_3"] <= result["recall_at_5"])
            result["tied_queries"] = count(item["tied_queries"])
            require(result["tied_queries"] <= expected)
            if item["warm_embeddings_per_s"] is not None:
                result["warm_embeddings_per_s"] = number(item["warm_embeddings_per_s"])
        return result
    groups = item["performance"]["groups"]
    levels = [v for v in (1, 2, 4, 8) if v <= maximum]
    require(expected == 100 and isinstance(groups, list) and len(groups) == len(levels) + 1)
    repeat = count(groups[1]["expected"])
    require(3 <= repeat <= 10)
    result["groups"] = []
    for group, (phase, concurrency, size) in zip(
        groups, [("cold", 1, 1)] + [("warm", level, level * repeat) for level in levels], strict=True
    ):
        require(group["phase"] == phase and count(group["concurrency"]) == concurrency)
        require(count(group["expected"]) == count(group["completed"]) == size and count(group["errors"]) == 0)
        data: dict = dict(
            phase=phase,
            concurrency=concurrency,
            completed=size,
            aggregate_completion_tokens_per_s=number(group["aggregate_completion_tokens_per_s"]),
        )
        for key in ("latency_s", "ttft_s", "load_s", "tokens_per_s"):
            stats = {q: number(group[key][q]) for q in ("p50", "p95", "p99")}
            require(stats["p50"] <= stats["p95"] <= stats["p99"])
            data[key] = stats
        result["groups"].append(data)
    return result


def unique(pairs: list) -> dict:
    result = dict(pairs)
    require(len(pairs) == len(result))
    return result


def attach_models(report: dict, out: Path) -> None:
    if report["gates"]["multimodel"] != "PASS":
        return
    path = out.parent / "multimodel" / "MULTIMODEL_BENCHMARK.json"
    try:
        require(not path.parent.is_symlink() and not path.is_symlink() and path.is_file())
        meta = path.stat()
        require(
            report["started_ns"] <= meta.st_mtime_ns <= time.time_ns() and 0 < meta.st_size <= 16 * 1024**2
        )
        raw = path.read_bytes()
        benchmark = json.loads(raw, object_pairs_hook=unique)
        require(benchmark["code_commit"] == report["sha"] and count(benchmark["schema_version"]) == 1)
        require(benchmark["verdict"] == "MEASURED" and benchmark["production_snapshot"] == "PASS")
        require(
            sorted(benchmark["models_requested"]) == sorted(MODELS) and benchmark["models_not_executed"] == []
        )
        rows = benchmark["models"]
        require(isinstance(rows, list) and len(rows) == len(MODELS))
        maximum = count(benchmark.get("max_concurrency", 2))
        require(maximum in (2, 4, 8) and maximum == report.get("max_concurrency", 2))
        models = {row["model"]: model_summary(row, maximum) for row in rows}
        require(set(models) == set(MODELS))
        report.update(
            models=models,
            benchmark_sha256=hashlib.sha256(raw).hexdigest(),
            dataset_sha256=digest(benchmark["dataset_sha256"]),
        )
    except (ValueError, TypeError, KeyError, IndexError, OSError, RecursionError):
        report["gates"]["multimodel"] = "BLOCKED"
        report["requested_checks"] = "BLOCKED"
        report["model_evidence"] = "missing, stale or inconsistent"


def generation_review(models: dict, verified: bool) -> dict:
    """Expose historical errors without treating the public corpus as acceptance."""
    if not verified or set(models) != set(MODELS):
        return {"status": "BLOCKED"}
    incorrect = {}
    for name in MODELS[:-1]:
        passed = models[name].get("passed")
        if models[name].get("expected") != 100 or type(passed) is not int or not 0 <= passed <= 100:
            return {"status": "BLOCKED"}
        incorrect[name] = 100 - passed
    return {
        "status": "ERRORS_FOUND" if any(incorrect.values()) else "REVIEW_REQUIRED",
        "incorrect_by_model": incorrect,
        "corpus": "historical_known_regression_not_independent_holdout",
    }


def exit_status(report: dict) -> int:
    if report["requested_checks"] != "PASS":
        return 1
    return int(report["stage"] == "all" and report["technical"] != "GO")


def decide(report: dict, out: Path) -> None:
    """Candidate run only. Acceptance and deployment are separate decisions."""
    blockers = []
    if report["stage"] != "all" or report["requested_checks"] != "PASS":
        blockers.append("full_run")
    if report["production_identity"] != "PASS" or report["exit_code"] != 0:
        blockers.append("runtime_integrity")
    models = report.get("models", {})
    if set(models) != set(MODELS):
        blockers.append("six_models")
    else:
        bge = models[MODELS[-1]]
        if bge["semantic_gate"] != "PASS" or bge.get("recall_at_1") != 1 or bge.get("tied_queries") != 0:
            blockers.append("embedding_retrieval")
        if any(m.get("errors") != 0 or m.get("oom") != 0 for m in models.values()):
            blockers.append("model_health")
    manifests = {}
    for name in STAGES:
        if report["gates"][name] != "PASS":
            blockers.append(name)
            continue
        folder = out.parent / name
        manifest = folder / "evidence.sha256"
        receipt = folder / "pass.sha"
        try:
            require(not folder.is_symlink())
            for path in (manifest, receipt):
                require(path.is_file() and not path.is_symlink())
                stat = path.stat()
                require(
                    report["started_ns"] <= stat.st_mtime_ns <= time.time_ns() and 0 < stat.st_size <= 1024**2
                )
            key, expected = receipt.read_text().splitlines()
            digest(key)
            raw = manifest.read_bytes()
            require(hashlib.sha256(raw).hexdigest() == digest(expected))
            checked = set()
            for entry in raw.decode().splitlines():
                checksum, relative = entry.split("  ./", 1)
                require(relative not in checked and Path(relative).name == relative and relative != "..")
                artifact = folder / relative
                require(artifact.is_file() and not artifact.is_symlink())
                with artifact.open("rb") as stream:
                    require(hashlib.file_digest(stream, "sha256").hexdigest() == digest(checksum))
                checked.add(relative)
            require(
                "dependency-key.txt" in checked and (folder / "dependency-key.txt").read_text().strip() == key
            )
            if name == "multimodel":
                line = report["benchmark_sha256"] + "  ./MULTIMODEL_BENCHMARK.json"
                require(line.encode() in raw.splitlines())
            manifests[name] = expected
        except (ValueError, OSError, KeyError, TypeError):
            blockers.append(name + "_manifest")
    report.update(
        generation_review=generation_review(models, "multimodel" in manifests),
        stage_manifests=manifests,
        technical_blockers=blockers,
        technical="NO-GO" if blockers else "GO",
        cap85_pending=[
            "main_ci",
            "security_review",
            "performance_acceptance",
            "saas_e2e",
            "independent_rag",
            "full_recovery",
            "resilience",
            "maturity_review",
        ],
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
        max_concurrency=int(os.getenv("V77_MAX_CONCURRENCY", "2")),
        exit_code=int(rc),
    )
    attach_models(report, out)
    decide(report, out)
    # Freeze only allowlisted names and states. Never copy raw logs or identifiers.
    evidence = "test_id\tstatus\n" + "".join(
        f"{name}\t{status}\n" for name, status in report["gates"].items()
    )
    with (out / "gates.tsv").open("x") as stream:
        stream.write(evidence)
    report["evidence_sha256"] = hashlib.sha256(evidence.encode()).hexdigest()
    report["matrix"] = [
        dict(
            test_id=name,
            sha=sha,
            model_revision=(
                {k: v["manifest_sha256"] for k, v in report["models"].items()}
                if name == "multimodel" and "models" in report
                else None
            ),
            environment=report["environment"],
            started_ns=int(start),
            campaign_duration_ns=report["duration_ns"],
            expected="PASS",
            actual=status,
            evidence="gates.tsv",
            reason=None if status == "PASS" else "missing or incomplete fresh gate",
            corrective_action=None
            if status == "PASS"
            else "review private stage log and run a fresh attempt",
        )
        for name, status in report["gates"].items()
    ]
    data = json.dumps(report, indent=2)
    (out / "report.json").write_text(data + "\n")
    (out / "report.md").write_text("# FINAL99 V7.7 — CAP 85 NO-GO\n\n~~~json\n" + data + "\n~~~\n")
    return exit_status(report)


if __name__ == "__main__":
    sys.exit(main())
