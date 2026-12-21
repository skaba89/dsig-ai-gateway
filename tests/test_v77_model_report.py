import json
import os
import time

import pytest

from scripts.v77_report import MODELS, attach_models


def sample(model):
    bge = model == MODELS[-1]
    n = 20 if bge else 100
    row = dict(
        model=model,
        manifest_sha256="b" * 64,
        verified=True,
        isolation_verified=True,
        container_state=dict(oom_killed=False),
        status="PASS",
        cleanup="PASS",
        resources=dict(peak_memory_bytes=100, memory_limit_bytes=200, oom=0, oom_kill=0, mean_cpu_cores=0.7),
        accuracy=dict(expected=n, executed=n, passed=n - 1, incorrect=1, errors=0),
        cases=[{"answer": "private-fixture"}],
    )
    if bge:
        row.update(
            task="embedding_retrieval",
            dimensions=1024,
            semantic_gate="FAIL",
            cold_batch_s=2,
            warm_batches_s=[1] * 3,
            mrr=0.96,
            recall_at_1=0.95,
            recall_at_3=0.95,
            recall_at_5=1,
            tied_queries=0,
            warm_embeddings_per_s=10,
        )
    else:
        groups = []
        for phase, c, size in (("cold", 1, 1), ("warm", 1, 3), ("warm", 2, 6)):
            group = dict(
                phase=phase,
                concurrency=c,
                expected=size,
                completed=size,
                errors=0,
                aggregate_completion_tokens_per_s=4,
            )
            for key in ("latency_s", "tokens_per_s", "load_s", "ttft_s"):
                group[key] = dict(p50=1, p95=2, p99=3)
            groups.append(group)
        row["performance"] = {"groups": groups}
    return row


@pytest.fixture
def benchmark(tmp_path):
    folder = tmp_path / "multimodel"
    folder.mkdir()
    path = folder / "MULTIMODEL_BENCHMARK.json"
    payload = dict(
        code_commit="c" * 40,
        dataset_sha256="a" * 64,
        schema_version=1,
        verdict="MEASURED",
        production_snapshot="PASS",
        models_requested=list(MODELS),
        models_not_executed=[],
        models=[sample(m) for m in MODELS],
    )

    def check(stale=False):
        report = dict(
            gates={"multimodel": "PASS"},
            requested_checks="PASS",
            started_ns=time.time_ns() - 1000000000,
            sha="c" * 40,
        )
        path.write_text(json.dumps(payload))
        if stale:
            os.utime(path, (1, 1))
        attach_models(report, tmp_path / "attempt")
        return report

    return payload, check


def test_separate_business_results(benchmark):
    payload, check = benchmark
    report = check()
    assert report["requested_checks"] == "PASS"
    assert report["models"][MODELS[-1]]["semantic_gate"] == "FAIL"
    assert report["models"][MODELS[-1]]["mrr"] == 0.96
    assert report["models"][MODELS[0]]["accuracy"] == 0.99
    assert "private-fixture" not in json.dumps(report)
    assert check(stale=True)["requested_checks"] == "BLOCKED"


@pytest.mark.parametrize(
    "mutate",
    [
        lambda p: p.update(code_commit="d" * 40),
        lambda p: p.update(production_snapshot="FAIL"),
        lambda p: p["models"].pop(),
        lambda p: p["models"][0].update(model=MODELS[1]),
        lambda p: p["models"][0]["resources"].update(oom_kill=1),
        lambda p: p["models"][0]["resources"].update(mean_cpu_cores=float("nan")),
        lambda p: p["models"][0]["performance"]["groups"][1].update(completed=2),
        lambda p: p["models"][0]["performance"]["groups"][2]["latency_s"].update(p50=4),
        lambda p: p["models"][-1].update(dimensions=True),
        lambda p: p["models"][-1].update(mrr=2),
        lambda p: p["models"][0].update(manifest_sha256="private-fixture"),
    ],
)
def test_invalid_benchmark(benchmark, mutate):
    payload, check = benchmark
    mutate(payload)
    report = check()
    assert report["requested_checks"] == report["gates"]["multimodel"] == "BLOCKED"
    assert "models" not in report


def test_real_report_entrypoint(benchmark, tmp_path):
    import subprocess

    _, check = benchmark
    check()
    live = tmp_path / "current"
    live.mkdir()
    for side in ("before", "after"):
        (live / f"production-{side}.txt").write_text("private-fixture")
    (live / "gates.tsv").write_text("gate\tstatus\nmultimodel\tPASS\n")
    for run in (1, 2):
        out = tmp_path / f"run-{run}"
        out.mkdir()
        args = ["python3", "-I", "scripts/v77_report.py", str(out), "c" * 40, "0", "0", "multimodel"]
        result = subprocess.run(args)
        assert result.returncode == run - 1
        data = json.loads((out / "report.json").read_text())
        assert data["technical"] == "NO-GO"
        assert "private-fixture" not in (out / "report.md").read_text()
        if run == 1:
            assert len(data["models"]) == 6
            assert data["requested_checks"] == "PASS"
            (tmp_path / "multimodel" / "MULTIMODEL_BENCHMARK.json").write_text("{}")
        else:
            assert data["requested_checks"] == "BLOCKED"
