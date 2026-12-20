from dataclasses import fields, replace
from itertools import repeat

import pytest
from gateway.queue.semantic import Candidate, Scope, match_candidate

SCOPE = Scope("demo", "example", "reader", "gen-v1", "embed-v1", "snapshot", "v1")
ITEM = Candidate(SCOPE, "opaque", (1.0, 0.0), 11.0)


def lookup(*items, query=ITEM.embedding):
    return match_candidate(SCOPE, query, items, now=10, threshold=0.99, enabled=True)


@pytest.mark.parametrize("name", [field.name for field in fields(Scope)])
def test_scope_partition(name):
    other = replace(SCOPE, **{name: "other"})
    assert lookup(replace(ITEM, scope=other)) is None
    with pytest.raises(ValueError):
        replace(SCOPE, **{name: " "})


@pytest.mark.parametrize("vector", [(0, 0), (), (1,), (1, 0, 0), (False, 1), (float("inf"), 0), (float("nan"), 1), (-1, 0), (1, 1), (1,) * 4097])
def test_bad_or_unrelated_vectors(vector):
    assert lookup(ITEM, query=vector) is None
    assert lookup(replace(ITEM, embedding=vector)) is None


def test_disabled_and_bounded():
    assert match_candidate(SCOPE, ITEM.embedding, [ITEM], now=10, threshold=0.99) is None
    assert match_candidate(SCOPE, ITEM.embedding, repeat(ITEM), now=10, threshold=0.99, enabled=True) is None


def test_expiration_ties_and_selection():
    assert lookup(replace(ITEM, expires_at=10)) is None
    assert lookup(replace(ITEM, expires_at=float("nan"))) is None
    assert lookup(ITEM, replace(ITEM, lookup_id="different")) is None
    assert lookup(replace(ITEM, lookup_id="other", embedding=(1, 0.1)), ITEM) == "opaque"


def test_abstain_when_a_tie_or_better_match_would_be_ignored():
    assert lookup(*([ITEM] * 128)) == "opaque"
    assert lookup(*([ITEM] * 128 + [replace(ITEM, lookup_id="tie")])) is None
    lesser = replace(ITEM, embedding=(1, 0.1), lookup_id="lesser")
    assert lookup(*([lesser] * 128 + [ITEM])) is None


@pytest.mark.parametrize("invalid", [True, False, None, "1", -1, float("inf"), float("nan"), 10**400])
def test_invalid_time_or_threshold(invalid):
    assert match_candidate(SCOPE, ITEM.embedding, [ITEM], now=invalid, threshold=0.99, enabled=True) is None
    assert match_candidate(SCOPE, ITEM.embedding, [ITEM], now=0, threshold=invalid, enabled=True) is None
    candidate = replace(ITEM, expires_at=invalid)
    assert match_candidate(SCOPE, ITEM.embedding, [candidate], now=0, threshold=0.99, enabled=True) is None
