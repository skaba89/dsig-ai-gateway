import pytest

from scripts.qualification.v76_languages import LANGUAGES, evaluate


def test_paired_reviews():
    cases = {language: ["a", "b"] for language in LANGUAGES}
    first = dict(language="fr", id="a", reviewer="Alice", passed=True)
    other = dict(first, reviewer="Bob")
    report = evaluate("qwen3:4b", cases, [first, other])["languages"]
    assert report["fr"]["acceptance_all_cases"] == 0.5
    assert report["pular"]["acceptance_all_cases"] is None
    other["passed"] = False
    assert evaluate("qwen3:4b", cases, [first, other])["languages"]["fr"]["disputed"] == 1
    with pytest.raises(ValueError):
        evaluate("bge-m3", cases, [])
    for bad in (dict(first, reviewer=" alice "), dict(other, passed="true"), dict(other, id="c")):
        with pytest.raises(ValueError):
            evaluate("qwen3:4b", cases, [first, bad])
