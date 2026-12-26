"""Garde des exceptions SCA (docs/EXCEPTIONS_SCA.md) : une exception ne survit ni à son
échéance, ni à un changement de version, ni à l'usage du code vulnérable."""

import datetime as dt
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[2]
ECHEANCE = dt.date(2027, 1, 22)
CI = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")


def _sources(*dirs: str) -> list[pathlib.Path]:
    return [p for d in dirs for p in (ROOT / d).rglob("*.py")]


def test_exceptions_non_echues() -> None:
    assert dt.datetime.now(dt.UTC).date() <= ECHEANCE, "Exceptions SCA échues : réexaminer"


def test_versions_couvertes_inchangees() -> None:
    app = (ROOT / "app/requirements.txt").read_text(encoding="utf-8")
    ml = (ROOT / "ml/requirements.txt").read_text(encoding="utf-8")
    assert re.search(r"^pillow==13\.0\.0$", app, re.M)
    assert re.search(r"^lightgbm==4\.7\.0$", ml, re.M)


def test_exceptions_nominatives_seulement() -> None:
    ignores = re.findall(r"--ignore-vuln\s+(GHSA-[0-9a-z-]+)", CI)
    assert sorted(set(ignores)) == ["GHSA-fhjh-xqqj-cjf5", "GHSA-rr9w-vmjp-9cg9"]
    (app_audit,) = [line for line in CI.splitlines() if "for f in app/requirements" in line]
    assert "GHSA-fhjh-xqqj-cjf5" not in app_audit  # lightgbm n'est pas dans l'image app


def test_imagemath_jamais_utilise() -> None:
    fautifs = [
        str(p.relative_to(ROOT))
        for p in _sources("app", "ml")
        if re.search(r"\bImageMath\b", p.read_text(encoding="utf-8"))
    ]
    assert fautifs == []


def test_aucun_modele_lightgbm_externe_ni_shap() -> None:
    motif = re.compile(r"pred_contrib|model_from_string|Booster\(\s*model_file|model_str=")
    fautifs = [
        str(p.relative_to(ROOT)) for p in _sources("app", "ml") if motif.search(p.read_text(encoding="utf-8"))
    ]
    assert fautifs == []
