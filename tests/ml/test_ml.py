"""V07/V10 sur donnees SYNTHETIQUES : verifie le code, pas une performance metier."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "ml"), str(ROOT / "app")]

from dsig_ml import models, synthetic  # noqa: E402
from dsig_ml.registry import ModelRegistry  # noqa: E402

KEY = b"k" * 32


def test_forecast_beats_or_matches_naive_baseline():
    out = models.forecast(synthetic.seasonal_sales(), horizon=12, season_length=12)
    assert len(out["forecast"]) == 12
    assert out["metrics"]["holdout_mae"] <= out["metrics"]["baseline_mae"]
    assert out["algorithm"] in {"holt_winters", "seasonal_naive"}


@pytest.mark.parametrize("series,h", [([1.0] * 5, 3), ([1.0, float("nan")] * 10, 2), ([1.0] * 50, 400)])
def test_forecast_rejects_bad_input(series, h):
    with pytest.raises(ValueError):
        models.forecast(series, h)


@pytest.mark.parametrize("algo", ["logreg", "lightgbm", "xgboost"])
def test_classifier_beats_majority_baseline(algo):
    df = synthetic.payment_default()
    model, m = models.train_classifier(df, "default", algo)
    assert m["cv_accuracy"] > m["majority_baseline_accuracy"] + 0.05, m
    assert len(model.predict(df.drop(columns=["default"]).head(3))) == 3


def test_anomalies_find_injected_outliers():
    df, injected = synthetic.fuel_readings()
    out = models.detect_anomalies(df, contamination=0.02)
    found = {a["row"] for a in out["anomalies"]}
    assert len(found & set(injected)) >= 5, (found, injected)


def test_assignment_respects_capacity_and_is_optimal():
    costs = [[4, 1, 3, 9], [2, 0, 5, 1], [3, 2, 2, 4]]
    out = models.assign(costs, capacities=[2, 2, 2], demands=[1, 1, 1, 1])
    # Sans capacite : t0->r1 (2), t1->r1 (0), t2->r2 (2), t3->r1 (1) = 5, mais r1 aurait 3 taches.
    # Optimum sous capacite 2 : deplacer t0 ou t1 (+1) -> 6.
    assert out["status"] == "OPTIMAL" and out["cost"] == 6
    loads = [out["assignment"].count(r) for r in range(3)]
    assert max(loads) <= 2


def test_assignment_infeasible_is_reported():
    out = models.assign([[1, 1]], capacities=[1], demands=[1, 1])
    assert out["status"] == "INFEASIBLE" and out["assignment"] is None


def test_registry_versions_and_marks_synthetic(tmp_path):
    df = synthetic.payment_default(120)
    model, metrics = models.train_classifier(df, "default")
    reg = ModelRegistry(tmp_path, KEY)
    m = reg.save("kora-finance", "classifier", model, df, algorithm="logreg", data_origin="synthetic",
                 params={}, metrics=metrics)
    assert not m.qualified_for_business and m.dataset_rows == 120 and "scikit-learn" in m.libraries
    loaded, m2 = reg.load("kora-finance", "classifier")
    assert m2.version == m.version and len(loaded.predict(df.drop(columns=["default"]).head(2))) == 2
    manifest = json.loads((tmp_path / "kora-finance" / "classifier" / m.version / "manifest.json").read_text())
    assert manifest["qualified_for_business"] is False and manifest["data_origin"] == "synthetic"


def test_registry_refuses_tampered_artifact_or_manifest(tmp_path):
    df = synthetic.payment_default(60)
    model, metrics = models.train_classifier(df, "default")
    reg = ModelRegistry(tmp_path, KEY)
    m = reg.save("t-a", "classifier", model, df, algorithm="logreg", data_origin="synthetic", params={},
                 metrics=metrics)
    d = tmp_path / "t-a" / "classifier" / m.version
    (d / "model.joblib").write_bytes(b"malicious pickle")
    with pytest.raises(PermissionError):
        reg.load("t-a", "classifier")
    # Reecrire aussi le manifeste ne suffit pas sans la cle.
    body = json.loads((d / "manifest.json").read_text())
    import hashlib

    body["artifact_sha256"] = hashlib.sha256(b"malicious pickle").hexdigest()
    (d / "manifest.json").write_text(json.dumps(body, indent=1, sort_keys=True))
    with pytest.raises(PermissionError, match="signature"):
        reg.load("t-a", "classifier")
    with pytest.raises(PermissionError):
        ModelRegistry(tmp_path, b"x" * 32).load("t-a", "classifier")


def test_registry_rejects_path_traversal(tmp_path):
    reg = ModelRegistry(tmp_path, KEY)
    with pytest.raises(ValueError):
        reg.versions("../etc", "classifier")


def test_handlers_validate_and_use_trusted_tenant(tmp_path, monkeypatch):
    from dsig_ml import handlers
    from gateway.worker import PermanentError

    keyf = tmp_path / "key"
    keyf.write_bytes(KEY)
    monkeypatch.setenv("ML_REGISTRY_DIR", str(tmp_path / "reg"))
    monkeypatch.setenv("ML_REGISTRY_KEY_FILE", str(keyf))
    with pytest.raises(PermanentError):
        handlers.handle_forecast({"_tenant": "t-a", "series": [1, 2], "horizon": 1}, lambda: True)
    with pytest.raises(PermanentError):
        handlers.handle_forecast({"_tenant": "t-a", "series": [1.0] * 20, "horizon": 2, "evil": 1}, lambda: True)
    rows = synthetic.payment_default(60).to_dict("records")
    out = handlers.handle_classify({"_tenant": "kora-finance", "rows": rows, "target": "default",
                                    "data_origin": "synthetic"}, lambda: True)
    assert out["qualified_for_business"] is False
    assert (tmp_path / "reg" / "kora-finance" / "classifier" / out["version"]).exists()
