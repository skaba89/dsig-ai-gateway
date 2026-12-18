"""Le depot est public : aucune preuve publiee ne doit decrire le VPS."""
from __future__ import annotations

import json
import re
from pathlib import Path

import archive_evidence as ae

ROOT = Path(__file__).resolve().parents[2]


def test_redact_keeps_measures_and_drops_infrastructure() -> None:
    doc = {"host": {"hostname": "h", "kernel": "k", "cpus": 6}, "containers": [{"name": "x"}],
           "issues": ["https://a.192-0-2-7.example/health p95 0.1s->0.4s", "vu sur 192.0.2.7"], "gen_tps": 4.8}
    out = ae.redact(doc)
    assert out["host"] == {"cpus": 6}
    assert out["gen_tps"] == 4.8
    assert out["issues"] == ["<url> p95 0.1s->0.4s", "vu sur <adresse>"]
    assert "containers" not in out


def test_run_without_bench_is_not_archived(tmp_path: Path) -> None:
    run = tmp_path / "run-1"
    run.mkdir()
    (run / "nonreg-verdict.json").write_text(json.dumps({"kind": "nonregression-verdict"}))
    assert ae.main([str(run), "--out", str(tmp_path / "out")]) == 0
    assert not (tmp_path / "out").exists()


def test_published_qualification_files_do_not_describe_the_vps() -> None:
    banned = re.compile(r"sslip\.io|vps-[0-9a-f]{8}|\"hostname\"|\"kernel\"")
    for p in [*(ROOT / "docs/qualification").rglob("*"), *(ROOT / "tests/qualification").glob("*.json")]:
        if p.is_file():
            assert not banned.search(p.read_text()), p
