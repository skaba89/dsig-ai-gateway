import json

import pytest

from scripts.qualification.v76_languages import LANGUAGES, _unique_object, evaluate

CASES = {lang: ["a"] for lang in LANGUAGES}
ROW = dict(language="fr", id="a", reviewer="reviewer-01", passed=True)
MODEL = "qwen3:4b"


@pytest.mark.parametrize("reviewer", [
    "REVIEWER-01", " reviewer-01 ", "reviewer-01\u200b", "reviewer-０１",
    "revіewer-01", "a" * 65, "a b", "", None, 1, [], {},
])
def test_reviewer_id_ambiguity(reviewer):
    with pytest.raises(ValueError):
        evaluate(MODEL, CASES, [ROW, dict(ROW, reviewer=reviewer)])


@pytest.mark.parametrize("reviews", [
    None, {}, "", [None], [{}], [dict(ROW, id=[])], [dict(ROW, language={})],
    [dict(ROW, passed=1)], [dict(ROW, reviewer_id="other")],
    [{"id": "a", "language": "fr", "passed": True}],
])
def test_malformed_votes(reviews):
    with pytest.raises(ValueError):
        evaluate(MODEL, CASES, reviews)


@pytest.mark.parametrize("cases", [None, list(LANGUAGES), dict(CASES, fr=["a "]), dict(CASES, fr=["\u200b"])])
def test_malformed_cases(cases):
    with pytest.raises(ValueError):
        evaluate(MODEL, cases, [])


def test_duplicate_json_fields():
    with pytest.raises(ValueError):
        json.loads('{"row":{"passed":false,"passed":true}}', object_pairs_hook=_unique_object)


def test_distinct_reviewer_ids_and_private_output():
    result = evaluate(MODEL, CASES, [ROW, dict(ROW, reviewer="rev_02.b")])
    assert result["languages"]["fr"]["accepted"] == 1
    assert "reviewer-01" not in json.dumps(result)
    assert "rev_02.b" not in json.dumps(result)
