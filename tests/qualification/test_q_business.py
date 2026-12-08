"""Q07 - metriques, jeux synthetiques reproductibles, taches hors ligne."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import business_eval as be
import business_metrics as m
import make_datasets as md
import pytest

DATA = Path(__file__).resolve().parent / "datasets"


def test_metrics() -> None:
    assert m.cer("bonjour", "bonjour") == 0.0
    assert m.cer("abcd", "abed") == 0.25
    assert m.levenshtein("kitten", "sitting") == 3
    assert m.accuracy(["a", "b"], ["a", "c"]) == 0.5
    assert m.macro_f1(["a", "a", "b"], ["a", "b", "b"]) == pytest.approx((2 / 3 + 2 / 3) / 2, abs=1e-3)
    assert m.recall_at_k([["x", "y"], ["y", "x"]], ["x", "x"], 1) == 0.5
    assert m.mrr([["x", "y"], ["y", "x"]], ["x", "x"]) == 0.75
    assert m.mae([1, 2], [2, 4]) == 1.5
    assert m.seasonal_naive([1, 2, 3, 4], 3, 2) == [3, 4, 3]
    assert m.detection_scores([10, 20], [10, 30]) == {"precision": 0.5, "recall": 0.5, "f1": 0.5}


def test_robust_z_finds_outliers() -> None:
    vals = [10.0] * 50 + [10.5, 9.5] * 10
    vals[7] = 40.0
    assert m.robust_z_anomalies(vals) == [7]


def test_datasets_are_reproducible(tmp_path: Path) -> None:
    md.write(tmp_path)
    for f in sorted(DATA.glob("*.jsonl")):
        assert hashlib.sha256(f.read_bytes()).digest() == hashlib.sha256((tmp_path / f.name).read_bytes()).digest(), \
            f"{f.name} differe du generateur : relancer make_datasets.py"


def test_datasets_are_synthetic_and_free_of_real_contacts() -> None:
    files = sorted(DATA.glob("*.jsonl"))
    assert len(files) == 8
    for f in files:
        text = f.read_text()
        assert not re.search(r"[\w.+-]+@[\w-]+\.[a-z]{2,}", text), f"adresse e-mail dans {f.name}"
        assert not re.search(r"\+224\s?\d{3}", text), f"numero de telephone dans {f.name}"
        for line in text.splitlines():
            assert json.loads(line)["synthetic"] is True


def test_invoice_ground_truth_is_consistent() -> None:
    for inv in be.load("invoices"):
        e = inv["expected"]
        assert e["total_ht"] == sum(x["montant"] for x in inv["lines"])
        assert e["tva"] == round(e["total_ht"] * 0.18) and e["total_ttc"] == e["total_ht"] + e["tva"]
        assert e["numero"] in inv["text"]


def test_rag_questions_reference_existing_documents() -> None:
    ids = {d["id"] for d in be.load("rag_corpus")}
    assert {q["expected_doc"] for q in be.load("rag_questions")} <= ids


def test_offline_tasks_run_without_ollama(tmp_path: Path) -> None:
    out = tmp_path / "b.json"
    assert be.main(["--tasks", "forecast,anomalies,ocr", "--out", str(out)]) == 0
    r = json.loads(out.read_text())["results"]
    assert len(r["forecast"]["series"]) == 3
    assert all(s["robust_z"]["recall"] > 0.5 for s in r["anomalies"]["series"])
    assert "skipped" in r["ocr"]


def test_refuses_8b() -> None:
    with pytest.raises(SystemExit):
        be.main(["--llm", "qwen3:8b", "--tasks", "forecast"])
