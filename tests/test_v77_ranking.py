"""Synthetic rankings only. No Ollama calls."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "qualification"))
import v75_embedding_eval as bench  # noqa: E402


@pytest.mark.parametrize("position", [1, 2, 3, 4, 5])
def test_gold_rank_and_warm_throughput(monkeypatch, position):
    docs = [[float(i == j) for j in range(1024)] for i in range(5)]
    queries = []
    for i in range(5):
        row = [1.0, 2.0, 3.0, 4.0, 5.0]
        row[i], row[-position] = row[-position], row[i]
        queries.append(row + [0.0] * 1019)
    ticks = iter([0, 100, 100, 101, 101, 104])
    monkeypatch.setattr(bench, "time", SimpleNamespace(monotonic=lambda: next(ticks)))
    api = SimpleNamespace(embedding=lambda *_: {"embeddings": docs + queries})
    report = bench.evaluate(api, 2)
    assert report["mrr"] == pytest.approx(1 / position)
    assert report["tied_queries"] == 0
    assert report["warm_embeddings_per_s"] == 5
    for k in (1, 3, 5):
        assert report[f"recall_at_{k}"] == float(position <= k)


def test_ties_count_last_without_changing_legacy_winner():
    api = SimpleNamespace(embedding=lambda *_: {"embeddings": [[1.0] * 1024] * 10})
    report = bench.evaluate(api, 0)
    assert report["tied_queries"] == 5
    assert report["mrr"] == pytest.approx(0.2)
    assert report["recall_at_3"] == 0
    assert report["accuracy"]["passed"] == 1
    assert report["warm_embeddings_per_s"] is None
