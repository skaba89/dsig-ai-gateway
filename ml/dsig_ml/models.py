"""Services ML CPU (V07 prevision/classification/anomalies, V10 optimisation).

Chaque fonction retourne aussi des metriques mesurees sur une partie
retenue des donnees fournies ; ces metriques decrivent CE jeu de donnees,
pas une performance garantie en production.
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

# --- Prevision (statsmodels) ---------------------------------------------------

def _mae(a, b) -> float:
    return float(np.mean(np.abs(np.asarray(a) - np.asarray(b))))


def _seasonal_naive(train: np.ndarray, horizon: int, season: int) -> np.ndarray:
    if season > 1 and len(train) >= season:
        last = train[-season:]
        return np.array([last[i % season] for i in range(horizon)])
    return np.repeat(train[-1], horizon)


def forecast(series: list[float], horizon: int, season_length: int = 1) -> dict[str, Any]:
    """Holt-Winters (statsmodels) compare a une reference saisonniere naive sur
    une validation retenue ; le meilleur des deux est utilise."""
    from statsmodels.tsa.holtwinters import ExponentialSmoothing

    y = np.asarray(series, dtype=float)
    if not 1 <= horizon <= 365 or len(y) < max(2 * horizon, 8) or not np.isfinite(y).all():
        raise ValueError("series too short, horizon out of range or non-finite values")
    train, test = y[:-horizon], y[-horizon:]
    seasonal = "add" if season_length > 1 and len(train) >= 2 * season_length else None

    def fit(data):
        return ExponentialSmoothing(data, trend="add", seasonal=seasonal,
                                    seasonal_periods=season_length if seasonal else None,
                                    initialization_method="estimated").fit()

    hw_mae = _mae(fit(train).forecast(horizon), test)
    naive_mae = _mae(_seasonal_naive(train, horizon, season_length), test)
    use_hw = hw_mae <= naive_mae
    values = fit(y).forecast(horizon) if use_hw else _seasonal_naive(y, horizon, season_length)
    scale = float(np.mean(np.abs(test))) or 1.0
    return {"algorithm": "holt_winters" if use_hw else "seasonal_naive",
            "forecast": [round(float(v), 4) for v in values],
            "metrics": {"holdout_mae": round(min(hw_mae, naive_mae), 4),
                        "baseline_mae": round(naive_mae, 4),
                        "holdout_wape": round(min(hw_mae, naive_mae) / scale, 4)}}


# --- Classification (scikit-learn / LightGBM / XGBoost) --------------------------

def train_classifier(df: pd.DataFrame, target: str, algorithm: str = "logreg",
                     seed: int = 42) -> tuple[Any, dict[str, float]]:
    from sklearn.compose import ColumnTransformer
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import f1_score
    from sklearn.model_selection import StratifiedKFold, cross_val_predict
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import OneHotEncoder, StandardScaler

    if target not in df or df[target].nunique() < 2 or len(df) < 30:
        raise ValueError("need a target with >= 2 classes and >= 30 rows")
    X, y = df.drop(columns=[target]), df[target].astype(str)
    num = X.select_dtypes("number").columns.tolist()
    cat = [c for c in X.columns if c not in num]
    pre = ColumnTransformer([("num", StandardScaler(), num),
                             ("cat", OneHotEncoder(handle_unknown="ignore", min_frequency=5), cat)])
    if algorithm == "logreg":
        est = LogisticRegression(max_iter=1000)
    elif algorithm == "lightgbm":
        from lightgbm import LGBMClassifier

        est = LGBMClassifier(n_estimators=200, learning_rate=0.05, num_leaves=15, random_state=seed,
                             n_jobs=1, verbose=-1)
    elif algorithm == "xgboost":
        from xgboost import XGBClassifier

        est = XGBClassifier(n_estimators=200, max_depth=4, learning_rate=0.1, random_state=seed, n_jobs=1)
        y = y.astype("category").cat.codes
    else:
        raise ValueError("unknown algorithm")
    pipe = Pipeline([("pre", pre), ("model", est)])
    folds = StratifiedKFold(n_splits=min(5, int(pd.Series(y).value_counts().min())), shuffle=True,
                            random_state=seed)
    pred = cross_val_predict(pipe, X, y, cv=folds)
    metrics = {"cv_macro_f1": float(f1_score(y, pred, average="macro")),
               "cv_accuracy": float(np.mean(np.asarray(pred) == np.asarray(y))),
               "majority_baseline_accuracy": float(pd.Series(y).value_counts(normalize=True).iloc[0])}
    pipe.fit(X, y)
    return pipe, metrics


# --- Anomalies --------------------------------------------------------------------

def detect_anomalies(df: pd.DataFrame, contamination: float = 0.02, seed: int = 42) -> dict[str, Any]:
    from sklearn.ensemble import IsolationForest

    num = df.select_dtypes("number")
    if num.shape[1] == 0 or len(num) < 20 or not 0 < contamination < 0.5:
        raise ValueError("need >= 20 rows of numeric data and 0 < contamination < 0.5")
    iso = IsolationForest(contamination=contamination, random_state=seed, n_jobs=1).fit(num)
    scores = -iso.score_samples(num)
    med = num.median()
    mad = (num - med).abs().median().replace(0, np.nan)
    robust_z = ((num - med).abs() / (1.4826 * mad)).max(axis=1).fillna(0)
    flagged = np.where(iso.predict(num) == -1)[0]
    return {"anomalies": [{"row": int(i), "score": round(float(scores[i]), 4),
                           "max_robust_z": round(float(robust_z.iloc[i]), 2)} for i in flagged],
            "rows": len(num), "contamination": contamination}


# --- Optimisation (OR-Tools CP-SAT) -------------------------------------------------

def assign(costs: list[list[int]], capacities: list[int], demands: list[int],
           time_limit_s: float = 10.0) -> dict[str, Any]:
    """Affecte chaque tache (ex. un trajet) a une ressource (ex. un camion) en
    minimisant le cout total, sous contrainte de capacite par ressource."""
    from ortools.sat.python import cp_model

    n_res, n_tasks = len(capacities), len(demands)
    if n_res == 0 or n_tasks == 0 or n_res * n_tasks > 20_000:
        raise ValueError("problem size out of bounds")
    if any(len(row) != n_tasks for row in costs) or len(costs) != n_res:
        raise ValueError("costs must be a resources x tasks matrix")
    m = cp_model.CpModel()
    x = {(r, t): m.new_bool_var(f"x{r}_{t}") for r in range(n_res) for t in range(n_tasks)}
    for t in range(n_tasks):
        m.add_exactly_one(x[r, t] for r in range(n_res))
    for r in range(n_res):
        m.add(sum(demands[t] * x[r, t] for t in range(n_tasks)) <= capacities[r])
    m.minimize(sum(costs[r][t] * x[r, t] for r in range(n_res) for t in range(n_tasks)))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = time_limit_s
    solver.parameters.num_workers = 1  # VPS partage
    status = solver.solve(m)
    name = solver.status_name(status)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return {"status": name, "assignment": None, "cost": None}
    plan = [next(r for r in range(n_res) if solver.value(x[r, t])) for t in range(n_tasks)]
    return {"status": name, "assignment": plan, "cost": int(solver.objective_value),
            "optimal": status == cp_model.OPTIMAL, "gap": 0.0 if status == cp_model.OPTIMAL else math.nan}
