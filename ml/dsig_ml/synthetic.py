"""Jeux de donnees SYNTHETIQUES pour les tests. Ils servent a verifier que le
code fonctionne ; aucune conclusion metier ne peut en etre tiree."""
from __future__ import annotations

import numpy as np
import pandas as pd


def seasonal_sales(n: int = 120, season: int = 12, seed: int = 0) -> list[float]:
    rng = np.random.default_rng(seed)
    t = np.arange(n)
    return list(100 + 0.8 * t + 15 * np.sin(2 * np.pi * t / season) + rng.normal(0, 2, n))


def payment_default(n: int = 400, seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    income = rng.normal(5_000_000, 1_500_000, n).clip(500_000)
    debt_ratio = rng.uniform(0, 1, n)
    sector = rng.choice(["mines", "commerce", "agri", "public"], n)
    risk = 3 * debt_ratio - income / 3_000_000 + (sector == "commerce") * 0.5 + rng.normal(0, 0.4, n)
    return pd.DataFrame({"income": income, "debt_ratio": debt_ratio, "sector": sector,
                         "default": np.where(risk > 0.5, "oui", "non")})


def fuel_readings(n: int = 300, n_outliers: int = 6, seed: int = 0) -> tuple[pd.DataFrame, list[int]]:
    rng = np.random.default_rng(seed)
    km = rng.uniform(50, 400, n)
    litres = km * 0.35 + rng.normal(0, 4, n)
    idx = sorted(rng.choice(n, n_outliers, replace=False).tolist())
    litres[idx] *= 3.0  # siphonnage simule
    return pd.DataFrame({"km": km, "litres": litres}), idx
