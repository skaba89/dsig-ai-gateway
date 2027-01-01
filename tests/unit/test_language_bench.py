"""L05a : banc d'essai. Moteurs fictifs uniquement : aucune mesure de modele ici."""
from __future__ import annotations

import array
import json
import math
import os
import signal
import subprocess
import sys
import time
import wave
from pathlib import Path

import pytest

ML = Path(__file__).resolve().parents[2] / "ml"
sys.path.insert(0, str(ML))

from language_ai import bench, metrics  # noqa: E402

REFERENCE = {"text": "a gauche 3", "required": ["gauche"], "forbidden": ["droite"], "approved_by": "essai"}
CASES = [{"id": f"c{i}", "topic": "t", "text": f"Tournez à gauche {i}", "references": {}} for i in range(4)]


def engine(run, evidence="model"):
    return bench.Engine("essai", "1", evidence, run)


ECHO = engine(lambda text, _l, _t: text)


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_error_rates_on_known_values():
    assert metrics.wer("un deux trois quatre", "un deux quatre") == 0.25
    assert metrics.wer("Un, deux !", "un deux") == 0
    assert metrics.cer("abcd", "abxd") == 0.25
    assert metrics.wer("a", "a b c") == 2  # les insertions peuvent depasser 100 %
    assert metrics.chrf("le chat dort", "le chat dort") == 100
    assert metrics.chrf("le chat dort", "zzz") == 0
    assert 0 < metrics.chrf("le chat dort", "le chat mange") < 100
    for metric in (metrics.wer, metrics.cer, metrics.chrf):
        with pytest.raises(ValueError, match="empty_reference"):
            metric(" ", "x")


@pytest.mark.parametrize(("a", "b"), [("ɓ", "b"), ("ɗ", "d"), ("ŋ", "n"), ("ɛ", "e"), ("ɔ", "o"), ("è", "e")])
def test_national_letters_are_never_merged(a, b):
    assert metrics.cer(a, b) == 1


def test_composed_and_decomposed_accents_are_equal():
    assert metrics.cer("\u00e9", "e\u0301") == 0


@pytest.mark.parametrize(("source", "output", "errors"), [
    ("Il y a 25 000 francs", "xx 25000 yy", []),
    ("Il y a 25 000 francs", "xx 2500 yy", ["numbers_changed"]),
    ("3,5 km", "3.5 km", []),
    ("3 et 3", "3", ["numbers_changed"]),
    ("Bonjour {prenom}", "xx", ["placeholders_changed"]),
    ("Bonjour", "  ", ["empty_output"]),
])
def test_numbers_and_placeholders(source, output, errors):
    assert metrics.critical_errors(source, output, [], []) == errors


def test_direction_inversion_is_critical():
    assert metrics.critical_errors("x", "va à droite", ["gauche"], ["droite"]) == [
        "critical_term_missing", "critical_term_forbidden"]
    # Un terme contenu dans un autre mot ne compte pas.
    assert metrics.critical_errors("x", "gaucherie", ["gauche"], []) == ["critical_term_missing"]


def tone(path, *, rate=16_000, seconds=0.5, gain=0.3, channels=1):
    samples = array.array("h", (
        max(-32768, min(32767, int(32767 * gain * math.sin(2 * math.pi * 220 * i / rate))))
        for i in range(int(rate * seconds)) for _ in range(channels)))
    with wave.open(str(path), "wb") as stream:
        stream.setnchannels(channels)
        stream.setsampwidth(2)
        stream.setframerate(rate)
        stream.writeframes(samples.tobytes())
    return path


@pytest.mark.parametrize(("options", "errors"), [
    ({}, []), ({"gain": 3}, ["clipping"]), ({"gain": 0}, ["mostly_silent"]),
    ({"rate": 8000}, ["sample_rate_too_low"]), ({"channels": 2}, ["not_mono"]), ({"seconds": 0}, ["empty_audio"]),
])
def test_audio_defects(tmp_path, options, errors):
    assert metrics.inspect_wav(tone(tmp_path / "a.wav", **options))["errors"] == errors


def test_truncated_corrupt_or_long_audio(tmp_path):
    path = tone(tmp_path / "a.wav")
    assert metrics.inspect_wav(path, max_seconds=0.1)["errors"] == ["invalid_duration"]
    path.write_bytes(path.read_bytes()[:-1000])
    assert metrics.inspect_wav(path)["errors"] == ["truncated_audio"]
    path.write_bytes(b"pas un wav")
    assert metrics.inspect_wav(path)["errors"] == ["undecodable_audio"]
    assert metrics.inspect_wav(tmp_path / "absent.wav")["errors"] == ["undecodable_audio"]


def test_shipped_corpus_has_sixty_original_sentences_and_no_reference():
    cases, _ = bench.load_corpus(bench.CORPUS)
    assert len(cases) == len({c["text"] for c in cases}) == 60
    assert all(not c["references"] for c in cases)


@pytest.mark.parametrize("line", [
    {"id": "a", "topic": "t", "text": " ", "references": {}},
    {"id": "a", "topic": "t", "text": "x"},
    {"id": "a", "topic": "t", "text": "x", "references": {}, "correct_answer": "A"},
    {"id": "a", "topic": "t", "text": "x", "references": {"sus-Latn": REFERENCE | {"approved_by": ""}}},
])
def test_invalid_corpus_is_refused(tmp_path, line):
    path = tmp_path / "c.jsonl"
    path.write_text(json.dumps(line), encoding="utf-8")
    with pytest.raises(ValueError):
        bench.load_corpus(path)


def test_resume_after_interruption_measures_each_case_once(tmp_path):
    out, calls = tmp_path / "r.jsonl", []
    spy = engine(lambda text, _l, _t: calls.append(text) or text)
    assert bench.run(spy, CASES, "s", "sus-Latn", out, repeats=2, stop=lambda: len(calls) >= 3) == "interrupted"
    assert len(rows(out)) == 3
    with out.open("ab") as stream:
        stream.write(b'{"key": "coup')  # coupure de courant pendant l'ecriture
    assert bench.run(spy, CASES, "s", "sus-Latn", out, repeats=2) == "complete"
    assert len(calls) == len(rows(out)) == len({r["key"] for r in rows(out)}) == 8
    assert bench.run(spy, CASES, "s", "sus-Latn", out, repeats=2) == "complete"
    assert len(calls) == 8


def test_budget_timeout_and_engine_errors(tmp_path):
    out = tmp_path / "r.jsonl"
    assert bench.run(ECHO, CASES, "s", "sus-Latn", out, budget_s=0) == "budget_exhausted"

    def broken(text, _locale, _timeout):
        raise RuntimeError("texte confidentiel")

    bench.run(engine(broken), CASES[:1], "s", "sus-Latn", out, repeats=1)
    assert rows(out)[0]["errors"] == ["engine_error:RuntimeError"]
    assert "confidentiel" not in out.read_text(encoding="utf-8")
    slow = bench.measure(engine(lambda t, _l, _d: time.sleep(0.02) or t), CASES[0], "sus-Latn", 0.001)
    assert slow["errors"] == ["timeout"]


def test_results_never_contain_the_text(tmp_path):
    out = tmp_path / "r.jsonl"
    bench.run(ECHO, CASES, "s", "sus-Latn", out)
    assert "Tournez" not in out.read_text(encoding="utf-8")


def verdict(tmp_path, tested, cases=CASES, expected=4):
    out = tmp_path / "r.jsonl"
    bench.run(tested, cases, "s", "sus-Latn", out, repeats=1)
    result = bench.report(out, expected)
    return result["verdict"], result["reasons"]


def test_fixture_never_qualifies_a_model(tmp_path):
    assert verdict(tmp_path, bench.FIXTURE) == ("NOT_RUN", ["fixture_only"])


def test_incomplete_run_is_not_a_result(tmp_path):
    assert verdict(tmp_path, ECHO, expected=5) == ("NOT_RUN", ["incomplete"])


def test_one_critical_error_blocks_despite_a_good_average(tmp_path):
    wrong = engine(lambda text, _l, _t: text.replace("3", "4"))
    assert verdict(tmp_path, wrong) == ("FAIL_TECHNICAL", ["critical_or_technical_errors"])


def test_perfect_scores_still_need_people(tmp_path):
    assert verdict(tmp_path, ECHO) == ("LANGUAGE_REVIEW_REQUIRED", ["reference_missing"])


def test_perfect_scores_with_references_still_need_people(tmp_path):
    cases = [{"id": "c", "topic": "t", "text": "a gauche 3", "references": {"sus-Latn": REFERENCE}}]
    assert verdict(tmp_path, ECHO, cases, 1) == ("LANGUAGE_REVIEW_REQUIRED", [])


def test_mixed_results_are_refused(tmp_path):
    out = tmp_path / "r.jsonl"
    for locale in ("sus-Latn", "fuf-Latn"):
        bench.run(ECHO, CASES, "s", locale, out, repeats=1)
    with pytest.raises(ValueError, match="mixed_results"):
        bench.report(out, 8)


def test_unmeasurable_or_insufficient_resources_block(tmp_path, monkeypatch):
    assert bench.preflight(tmp_path / "absent" / "r.jsonl", 10**9, 1) == ["memory_low"]
    assert "disk_low" in bench.preflight(tmp_path, 1, 10**12)
    monkeypatch.setattr(bench, "available_mib", lambda: None)
    assert bench.preflight(tmp_path, 1, 1) == ["memory_unknown"]


def cli(tmp_path, *args):
    done = subprocess.run([sys.executable, "-m", "language_ai.bench", *args, "--out", str(tmp_path / "r.jsonl")],
                          cwd=ML, capture_output=True, text=True, timeout=60)
    return done.returncode, json.loads(done.stdout)


def test_command_line(tmp_path, monkeypatch):
    assert cli(tmp_path, "report") == (3, {"verdict": "NOT_RUN", "reasons": ["no_result"]})
    assert cli(tmp_path, "run", "--locale", "ful-Latn") == (3, {"status": "UNSUPPORTED_LOCALE"})
    assert cli(tmp_path, "run", "--model", "mms-tts-sus") == (
        3, {"status": "BLOCKED_LICENSE", "reasons": ["status:RESEARCH_RESTRICTED"]})
    assert cli(tmp_path, "run", "--memory-mib", "99999999")[1]["status"] == "BLOCKED_RESOURCE"
    monkeypatch.setattr(bench, "available_mib", lambda: 4096)
    assert bench.main(["run", "--out", str(tmp_path / "r.jsonl"), "--memory-mib", "1", "--disk-mib", "1"]) == 0
    code, result = cli(tmp_path, "report")
    assert (code, result["verdict"], result["measured"]) == (0, "NOT_RUN", 180)


@pytest.mark.skipif(sys.platform == "win32", reason="signal POSIX")
def test_sigint_stops_cleanly_and_keeps_results(tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "available_mib", lambda: 4096)
    monkeypatch.setattr(bench, "FIXTURE", bench.Engine(
        "fixture", "1", "fixture", lambda text, _l, _t: os.kill(os.getpid(), signal.SIGINT) or text))
    out = tmp_path / "r.jsonl"
    assert bench.main(["run", "--out", str(out), "--memory-mib", "1", "--disk-mib", "1"]) == 130
    assert len(rows(out)) == 1
