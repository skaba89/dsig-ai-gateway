import sys
from dataclasses import replace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sdk" / "python"))
from dsig_gateway.integrations import CATALOG  # noqa: E402

from scripts.v77_business import Source, demo_balance, evaluate  # noqa: E402


@pytest.mark.parametrize("app", sorted(CATALOG))
def test_retrieval_scope(app):
    hits = [Source(app, "A", str(i), "1") for i in range(5)]
    gold = {hits[1], hits[4]}
    args = (app, "A", set(hits), gold)
    assert evaluate(*args, hits, hits[:2], refused=False) == {
        "recall_at_3": 0.5, "recall_at_5": 1, "reciprocal_rank_at_5": 0.5, "citation_precision": 0.5,
    }
    for field in ("tenant", "app", "revision"):
        foreign = replace(hits[0], **{field: "other"})
        with pytest.raises(ValueError):
            evaluate(*args, [*hits, foreign], [], refused=True)
        with pytest.raises(ValueError):
            evaluate(*args, hits, [foreign], refused=False)
    assert evaluate(app, "A", set(hits), set(), hits, [], refused=True) == {"correct_refusal": 1}
    assert evaluate(app, "A", set(hits), set(), hits, [], refused=False) == {"correct_refusal": 0}


def test_school_balance_scope():
    a = Source("gestion-scolaire-pro", "A", "invoice", "2")
    b = replace(a, tenant="B")
    assert demo_balance("A", a, {a}) == "650000"
    assert demo_balance("B", b, {b}) == "100000"
    for invoice in (b, replace(a, revision="1"), replace(a, app="guineacare")):
        with pytest.raises(PermissionError):
            demo_balance("A", invoice, {invoice})
    with pytest.raises(PermissionError):
        demo_balance("A", a, set())
