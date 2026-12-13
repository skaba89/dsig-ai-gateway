"""Q08 - le rapport ne produit aucun score sans preuve ; Q06 - logique de comparaison."""
from __future__ import annotations

import json
from pathlib import Path

import nonregression as nr
import report


def test_without_evidence_score_stays_declared_and_no_go(tmp_path: Path) -> None:
    md, data = report.render(report.load_evidence([tmp_path]))
    assert data["score"] == data["declared"] == 51
    assert data["go"] is False
    assert all(c["statut"] == "NON MESURE" for c in data["criteria"])
    assert "NO-GO" in md


def _write(d: Path, name: str, doc: dict) -> None:
    (d / name).write_text(json.dumps(doc))


def _bench(acc: float = 0.8, tps: float = 12.0, incident=None) -> dict:
    res = {"wall_s": 1.0, "container_peak_mem_mib": 900, "host_min_available_mib": 5000}
    return {"kind": "model-benchmark", "generated_at": "2026-12-08T21:00:00Z", "ollama_version": "x",
            "container": {}, "skipped": [{"model": "qwen3:8b", "reason": "desactive"}], "incident": incident,
            "results": [
                {"model": "qwen3:0.6b", "type": "llm", "cold_load": res,
                 "accuracy": {"rate": acc, "passed": 8, "total": 10, "french_quality_mean": 0.9,
                              "latency_s": {"p95": 4.0}},
                 "throughput": {"gen_tps": {"p50": tps}, "ttft_s": {"p50": 0.3}, "resources": res},
                 "unload": {"seconds": 0.5},
                 "concurrency": {"levels": [{"concurrency": 1, "ok": 1, "failed": 0, "fail_status": [],
                                             "latency_s": {"p50": 1, "p95": 1}, "aggregate_tps": 10}],
                                 "saturation": {"burst": 6, "ok": 6, "rejected": [], "server_alive_after": True}},
                 "errors": [{"case": "modele_inconnu", "result": "HTTP 404", "pass": True}]},
                {"model": "bge-m3:latest", "type": "embedding", "cold_load": res, "resources": res,
                 "semantic": {"correct": 8, "triplets": 8}, "unload": {"seconds": 0.3}},
            ]}


def test_full_evidence_gives_go_and_raises_only_proven_objectives(tmp_path: Path) -> None:
    run = tmp_path / "run"
    run.mkdir()
    _write(run, "bench.json", _bench())
    (run / "guard-watch.jsonl").write_text('{"level": 0}\n{"level": 1}\n')
    _write(run, "verdict.json", {"kind": "nonregression-verdict", "generated_at": "2026-12-08T21:10:00Z",
                                 "pass": True, "apps": {"kora-finance": {"pass": True, "issues": []}}})
    _write(tmp_path, "biz.json", {"kind": "business-qualification", "generated_at": "2026-12-08T21:20:00Z",
                                  "llm": "qwen3:0.6b", "results": {"rag": {"recall_at_3": 0.92}}})
    _write(tmp_path, "restore.json", {"kind": "restore-test", "generated_at": "2026-12-08T21:30:00Z",
                                      "pass": True, "rto_measured_s": 42.0, "rpo_backup_age_s": 60.0})
    md, data = report.render(report.load_evidence([tmp_path]))
    assert data["go"] is True, data["criteria"]
    mat = {r["objectif"]: r["mesure"] for r in data["maturity"]}
    assert mat["Inference locale Qwen3 0.6B"] == 85
    assert mat["V06 RAG"] == 70
    assert mat["Exploitation (sauvegarde, rollback, restauration)"] == 70  # pas de migration verifiee
    assert mat["Securite / DevSecOps"] == 70  # rien ne prouve mieux
    assert data["score"] > data["declared"]
    assert "qwen3:8b" in md


def test_failed_criteria_block(tmp_path: Path) -> None:
    run = tmp_path / "run"
    run.mkdir()
    _write(run, "bench.json", _bench(acc=0.3, tps=2.0, incident={"reason": "reserve"}))
    _, data = report.render(report.load_evidence([tmp_path]))
    st = {c["critere"]: c["statut"] for c in data["criteria"]}
    assert st["Qwen3 0.6B : exactitude"] == "FAIL"
    assert st["Reserve 3 Gio preservee (garde-fou)"] == "FAIL"
    assert data["go"] is False
    mat = {r["objectif"]: r["mesure"] for r in data["maturity"]}
    assert mat["Inference locale Qwen3 0.6B"] == 60


def _snap(p95: float, ok: int = 10, health: str = "healthy", restarts: int = 0, oom: int = 6) -> dict:
    return {"apps": {"kora": {"containers": {"kora-api-1": {"state": "running", "health": health,
                                                            "restarts": restarts}},
                              "probes": [{"url": "https://k/", "ok": ok, "n": 10, "latency_s": {"p95": p95}}]}},
            "host": {"oom_kills": oom}}


def test_nonregression_compare() -> None:
    base = _snap(0.20)
    assert nr.compare(base, _snap(0.25), 1.5, 0.15)["pass"]
    assert nr.compare(base, _snap(0.34), 1.5, 0.15)["pass"]       # +0.14 s : dans la tolerance absolue
    assert not nr.compare(base, _snap(0.40), 1.5, 0.15)["pass"]   # > x1,5 et > +0,15 s
    assert not nr.compare(base, _snap(0.2, ok=9), 1.5, 0.15)["pass"]
    assert not nr.compare(base, _snap(0.2, health="unhealthy"), 1.5, 0.15)["pass"]
    assert not nr.compare(base, _snap(0.2, restarts=1), 1.5, 0.15)["pass"]
    assert not nr.compare(base, _snap(0.2, oom=7), 1.5, 0.15)["pass"]


def test_probe_refuses_unexpected_schemes() -> None:
    import pytest

    with pytest.raises(ValueError):
        nr.probe("file:///etc/passwd", 1, 0)
    with pytest.raises(ValueError):
        nr.probe("http://10.0.0.1/", 1, 0)


def test_later_clean_run_does_not_hide_an_earlier_stop(tmp_path: Path) -> None:
    for name, day, lvl in (("run-1", 8, 2), ("run-2", 9, 0)):
        run = tmp_path / name
        run.mkdir()
        doc = _bench() | {"generated_at": f"2026-12-0{day}T21:00:00Z"}
        if name == "run-2":  # ce banc ne teste que bge-m3
            doc["results"] = doc["results"][1:]
        _write(run, "bench.json", doc)
        (run / "guard-watch.jsonl").write_text(
            json.dumps({"level": lvl, "mem_available_mib": 3700, "findings": [
                {"level": "CRIT", "check": "oom", "detail": "oom_kill 6 -> 7"}] if lvl else []}) + "\n")
    _, data = report.render(report.load_evidence([tmp_path]))
    st = {c["critere"]: c for c in data["criteria"]}
    assert st["Qwen3 0.6B : exactitude"]["statut"] == "PASS"  # mesure de run-1 conservee
    assert st["Reserve 3 Gio preservee (garde-fou)"]["statut"] == "PASS"
    assert st["Stabilite : aucun arret par le garde-fou"]["statut"] == "FAIL"
    assert "oom_kill 6 -> 7" in st["Stabilite : aucun arret par le garde-fou"]["detail"]


def test_nonreg_verdict_without_ai_is_ignored(tmp_path: Path) -> None:
    run = tmp_path / "run"
    run.mkdir()
    _write(run, "verdict.json", {"kind": "nonregression-verdict", "generated_at": "2026-12-08T21:10:00Z",
                                 "pass": True, "apps": {}})
    _, data = report.render(report.load_evidence([tmp_path]))
    st = {c["critere"]: c["statut"] for c in data["criteria"]}
    assert st["Non-regression applications DSIG"] == "NON MESURE"
