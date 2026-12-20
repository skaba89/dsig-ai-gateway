"""Synthetic V77 probe tests. No Ollama or network."""
import io
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "qualification"))
import v77_language_probe as probe  # noqa: E402

MODEL = "qwen3:1.7b"
VALID = {"model": MODEL, "done": True, "done_reason": "stop", "response": "nine"}
CASE = probe.CASES[0]


class Fake:
    def __init__(self, data):
        self.data = data
        self.calls = []

    def request(self, path, body):
        self.calls.append((path, body))
        if self.data is None:
            raise TimeoutError("private")
        return io.BytesIO(self.data)


@pytest.mark.parametrize("case", probe.CASES)
def test_blind_capture(case):
    api = Fake(json.dumps(VALID).encode())
    result = probe.probe(api, MODEL, case)
    assert result["latency_s"] >= 0
    assert result["status"] == "REVIEW_REQUIRED"
    assert result["answer"] == "nine"
    assert result["language"] == case["language"]
    assert len(api.calls) == 1
    assert api.calls[0][0] == "/api/generate"
    assert api.calls[0][1]["prompt"] == case["prompt"]


@pytest.mark.parametrize("raw", [
    None, b"{", b"[]", b"null", b"x" * (probe.LIMIT + 1), b"\xff", b'{"a":1,"a":2}',
    *(json.dumps(VALID | patch).encode() for patch in [
        {"done_reason": "length"}, {"done": 1}, {"error": "private"}, {"model": "other"},
        {"response": " "}, {"response": 8}, {"response": "a" * 1025}, {"eval_count": float("nan")},
    ]),
])
def test_failure_never_exports_partial_data(raw):
    result = probe.probe(Fake(raw), MODEL, CASE)
    assert result["status"] == "FAILED"
    assert result["answer"] == ""
    assert "private" not in str(result)


def test_manifest_projection():
    row = {"case_id": "sus-03", "language": "sus", "split": "heldout", "source_text": "synthetic",
           "reference_answer": "private"}
    cases = probe.synthetic_cases([row, row | {"split": "calibration"}])
    assert cases == ({"id": "sus-03", "language": "sus", "prompt": "synthetic"},)
    for rows in ([row, row], [row | {"source_text": ""}], []):
        with pytest.raises(ValueError):
            probe.synthetic_cases(rows)


def test_reject_before_request():
    api = Fake(None)
    with pytest.raises(ValueError):
        probe.probe(api, "bge-m3", CASE)
    with pytest.raises(ValueError):
        probe.probe(api, MODEL, CASE | {"prompt": "untrusted"})
    assert not api.calls


@pytest.mark.parametrize(("source", "target"), [("fr", "sus"), ("emk", "fr"), ("fr", "fuf")])
def test_translation_profile(source, target):
    pair = {"source": source, "cible": target, "texte": "synthetic"}
    api = Fake(json.dumps(VALID | {"model": probe.PROFILE}).encode())
    case = {"id": "pair", "language": target, "prompt": json.dumps(pair)}
    assert probe.probe(api, probe.PROFILE, case, manifest=(case,))["status"] == "REVIEW_REQUIRED"
    bad = case | {"prompt": json.dumps(pair | {"source": "en"})}
    with pytest.raises(ValueError):
        probe.probe(api, probe.PROFILE, bad, manifest=(bad,))
    assert len(api.calls) == 1


@pytest.mark.parametrize("language", ["sus", "emk", "fuf"])
def test_translation_manifest_uses_only_french_scenarios(language):
    row = {"case_id": "sample", "language": language, "split": "heldout", "scenario_fr": "École.",
           "source_text": "private", "reference_answer": "private", "required_facts_fr": "private"}
    cases = probe.translation_cases([row, row | {"split": "calibration"}, row | {"language": "en"},
                                     row | {"language": "fr"}])
    assert len(cases) == 1
    assert json.loads(cases[0]["prompt"]) == {"source": "fr", "cible": language, "texte": "École."}
    assert "private" not in str(cases)
    api = Fake(json.dumps(VALID | {"model": probe.PROFILE}).encode())
    assert probe.probe(api, probe.PROFILE, cases[0], manifest=cases)["status"] == "REVIEW_REQUIRED"
    for bad in ([row, row], [row | {"scenario_fr": ""}], [row | {"language": "xx"}], []):
        with pytest.raises(ValueError):
            probe.translation_cases(bad)
