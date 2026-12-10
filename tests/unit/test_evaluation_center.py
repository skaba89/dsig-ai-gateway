from __future__ import annotations

import json

import pytest

from scripts.evaluation_center import main


@pytest.fixture
def capture(tmp_path, capsys):
    store = tmp_path / "store"
    corpus = tmp_path / "corpus.json"
    corpus.write_text('{"seed": 20261209}', encoding="utf-8")

    def run(suite, reports, *, revision="a", environment="runner-cpu", result="success",
            measured="2026-12-09T15:00:00Z", corpus_path=corpus):
        paths = []
        for index, report in enumerate(reports):
            path = tmp_path / f"report-{index}.json"
            path.write_text(json.dumps(report), encoding="utf-8")
            paths.append(str(path))
        status = main([
            "--store", str(store), "record", "--suite", suite, "--commit", revision * 40,
            "--measured-at", measured, "--environment", environment, "--source", "measure-junit",
            "--source-result", result, "--corpus", str(corpus_path), *paths,
        ])
        read = capsys.readouterr()
        return status, json.loads(read.out) if read.out else read.err

    return store, run


def _rag(*, recall=0.95, seconds=0.2, false_refusals=0.0, count=36, threshold=0.85):
    return {
        "corpus": {"documents": 12, "queries": count},
        "retrieval": {
            "bge-m3": {"model": "bge-m3", "recall_at_3": recall, "mrr_at_5": 0.9,
                       "query_latency_median_s": seconds},
            "thresholds": {"recall_at_3": threshold, "mrr_at_5": 0.75},
        },
        "generation": {
            "model": "qwen3:1.7b", "answers_ok": 6, "answers_total": 6, "refusals": 4,
            "out_of_corpus_total": 4, "thresholds": {"answers_ok": 5, "refusals": 3},
            "rates": {"refus_injustifies": {"rate": false_refusals}},
            "detail": {"answers": [{"answer": "raw data should stay in the source report"}]},
        },
    }


def _documents():
    return [
        {"format": fmt, "documents": 42, "champs_attendus": 138, "exactitude_type": 1.0,
         "f1_champs": 0.90 if fmt == "scan" else 1.0,
         "seuils": {"exactitude_type": 0.90, "f1_champs": 0.85 if fmt == "scan" else 0.95}}
        for fmt in ("pdf_texte", "docx", "scan")
    ]


def test_snapshots_idempotent_and_history_ordered_by_measurement(capture, capsys):
    store, record = capture
    status, original = record("documents", _documents())
    assert status == 0
    assert record("documents", list(reversed(_documents()))) == (0, original)
    _, latest = record("documents", _documents(), revision="b", measured="2026-12-10T00:00:00+01:00")
    record("rag", [_rag()])
    assert main(["--store", str(store), "history", "--suite", "documents"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert [row["id"] for row in rows] == [latest["id"], original["id"]]
    assert rows[-1]["source_result"] == "success"
    assert len(list(store.glob("*.json"))) == 3


def test_quality_regression_and_changed_threshold_block_but_latency_is_informative(capture, capsys):
    store, record = capture
    _, reference = record("rag", [_rag()])
    _, latency_only = record("rag", [_rag(seconds=0.3)], revision="b")
    _, regression = record("rag", [_rag(recall=0.8, false_refusals=0.1, threshold=0.79)], revision="c")
    cmd = ["--store", str(store), "compare", reference["id"]]
    assert main([*cmd, latency_only["id"], "--check"]) == 0
    change = json.loads(capsys.readouterr().out)
    assert change["status"] == "clear"
    assert change["metrics"]["retrieval.bge-m3.query_latency_median_s"]["delta"] == 0.1
    assert main([*cmd, regression["id"], "--check"]) == 1
    change = json.loads(capsys.readouterr().out)
    assert {row["reason"] for row in change["blockers"]} == {"quality_regression", "threshold_changed"}
    assert change["metrics"]["generation.rates.refus_injustifies"]["change"] == "regressed"
    assert "raw data should stay in the source report" not in (store / f"{reference['id']}.json").read_text("utf-8")


def test_partial_evidence_is_explicit_and_never_qualifies(capture, capsys):
    store, record = capture
    _, reference = record("documents", _documents())
    _, partial = record("documents", _documents()[:2], revision="b", result="failure")
    assert main(["--store", str(store), "compare", reference["id"], partial["id"], "--check"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["metrics"]["scan.f1_champs"] == {
        "baseline": 0.9, "candidate": None, "delta": None, "change": "not_measured",
        "unit": "ratio", "baseline_threshold": 0.85, "candidate_threshold": None,
    }
    assert {"metric": "scan.f1_champs", "reason": "missing_required_evidence"} in result["blockers"]
    assert {"source": "candidate", "reason": "source_not_successful"} in result["blockers"]


@pytest.mark.parametrize("difference", ["environment", "corpus_sha256", "rag.queries"])
def test_unlike_provenance_cannot_be_compared(capture, capsys, tmp_path, difference):
    store, record = capture
    _, reference = record("rag", [_rag()])
    corpus = tmp_path / "different.json"
    corpus.write_text('{"seed": 0}', encoding="utf-8")
    options = {
        "environment": {"environment": "windows"},
        "corpus_sha256": {"corpus_path": corpus},
        "rag.queries": {},
    }
    _, candidate = record("rag", [_rag(count=18 if difference == "rag.queries" else 36)],
                          revision="b", **options[difference])
    assert main(["--store", str(store), "compare", reference["id"], candidate["id"]]) == 2
    assert difference in capsys.readouterr().err


def test_invalid_or_tampered_measure_is_rejected(capture, capsys):
    store, record = capture
    assert record("rag", [_rag(recall=True)])[0] == 2
    assert record("rag", _documents()[:1])[0] == 2
    assert record("documents", [_documents()[0], _documents()[0]])[0] == 2
    assert record("rag", [_rag()], measured="2026-12-09T15:00:00")[0] == 2
    _, snapshot = record("rag", [_rag()])
    (store / f"{snapshot['id']}.json").write_text("{}", encoding="utf-8")
    assert main(["--store", str(store), "history"]) == 2
    assert "altérée" in capsys.readouterr().err
