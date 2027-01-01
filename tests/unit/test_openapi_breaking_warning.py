"""Avertissement de rupture OpenAPI : visible, jamais bloquant, jamais silencieux en cas de panne."""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("avertissement", ROOT / "scripts/openapi_breaking_warning.py")
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)


def report(*rows):
    return json.dumps({"constats": [dict(zip(("gravite", "ou", "motif"), x, strict=True)) for x in rows]})


def test_nothing_to_say():
    lines, summary = module.render(0, report())
    assert lines == [] and "Aucune rupture" in summary


def test_breaks_and_reviews():
    lines, summary = module.render(1, report(("rupture", "POST /a", "x"), ("a_verifier", "GET /b", "y")))
    assert lines == ["::warning::Rupture possible du contrat : POST /a : x"]
    assert "1 rupture(s), 1 point(s)" in summary and "| a_verifier | GET /b | y |" in summary


def test_many_breaks_stay_within_github_limit():
    lines, _ = module.render(1, report(*[("rupture", f"GET /{i}", "x") for i in range(30)]))
    assert len(lines) == 10 and "21 autres" in lines[-1]


def test_hostile_names_form_no_command_and_no_table():
    lines, summary = module.render(1, report(("rupture", "a\n::error::b|<img>", "x")))
    assert lines == ["::warning::Rupture possible du contrat : a%0A::error::b|<img> : x"]
    assert "a ::error::b\\|&lt;img>" in summary


def test_impossible_check_is_visible():
    for code, output in ((2, ""), (1, ""), (0, "{}"), (0, "[]"), (2, report())):
        lines, summary = module.render(code, output)
        assert len(lines) == 1 and "contrôle impossible" in lines[0] and "contrôle impossible" in summary


def test_real_contract_and_exit_code(capsys, monkeypatch, tmp_path):
    target = tmp_path / "resume.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(target))
    assert module.main("HEAD") == 0
    assert module.main("revision-absente") == 0
    assert "contrôle impossible" in capsys.readouterr().out
    assert "contrôle impossible" in target.read_text("utf-8")
