"""Q07 - Metriques metier (fonctions pures, testees)."""

from __future__ import annotations

import statistics
from collections.abc import Sequence


def levenshtein(a: Sequence, b: Sequence) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def cer(reference: str, hypothesis: str) -> float:
    """Character Error Rate (espaces normalises)."""
    ref, hyp = " ".join(reference.split()), " ".join(hypothesis.split())
    return levenshtein(ref, hyp) / max(1, len(ref))


def accuracy(y_true: Sequence, y_pred: Sequence) -> float:
    return sum(a == b for a, b in zip(y_true, y_pred, strict=True)) / max(1, len(y_true))


def prf(tp: int, fp: int, fn: int) -> dict[str, float]:
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    f = 2 * p * r / (p + r) if p + r else 0.0
    return {"precision": round(p, 4), "recall": round(r, 4), "f1": round(f, 4)}


def macro_f1(y_true: Sequence[str], y_pred: Sequence[str]) -> float:
    labels = sorted(set(y_true))
    scores = []
    for lab in labels:
        tp = sum(t == lab and p == lab for t, p in zip(y_true, y_pred, strict=True))
        fp = sum(t != lab and p == lab for t, p in zip(y_true, y_pred, strict=True))
        fn = sum(t == lab and p != lab for t, p in zip(y_true, y_pred, strict=True))
        scores.append(prf(tp, fp, fn)["f1"])
    return round(statistics.fmean(scores), 4) if scores else 0.0


def recall_at_k(ranked: Sequence[Sequence[str]], expected: Sequence[str], k: int) -> float:
    return sum(e in r[:k] for r, e in zip(ranked, expected, strict=True)) / max(1, len(expected))


def mrr(ranked: Sequence[Sequence[str]], expected: Sequence[str]) -> float:
    tot = 0.0
    for r, e in zip(ranked, expected, strict=True):
        if e in r:
            tot += 1 / (list(r).index(e) + 1)
    return tot / max(1, len(expected))


def mae(a: Sequence[float], b: Sequence[float]) -> float:
    return statistics.fmean(abs(x - y) for x, y in zip(a, b, strict=True))


def mape(actual: Sequence[float], pred: Sequence[float]) -> float:
    return statistics.fmean(abs(x - y) / abs(x) for x, y in zip(actual, pred, strict=True) if x)


def seasonal_naive(train: Sequence[float], horizon: int, season: int) -> list[float]:
    return [train[len(train) - season + (h % season)] for h in range(horizon)]


def robust_z_anomalies(values: Sequence[float], threshold: float = 3.5) -> list[int]:
    """Indices dont le z-score robuste (mediane/MAD) depasse le seuil.

    Si la MAD est nulle (plus de la moitie des valeurs identiques), repli sur
    l'ecart absolu moyen (facteur 1,2533) pour ne pas tout signaler.
    """
    med = statistics.median(values)
    mad = statistics.median(abs(v - med) for v in values)
    if mad > 0:
        return [i for i, v in enumerate(values) if abs(0.6745 * (v - med) / mad) > threshold]
    mean_ad = statistics.fmean(abs(v - med) for v in values)
    if mean_ad == 0:
        return []
    return [i for i, v in enumerate(values) if abs(v - med) / (1.2533 * mean_ad) > threshold]


def detection_scores(expected: Sequence[int], found: Sequence[int], tolerance: int = 0) -> dict[str, float]:
    exp, fnd = set(expected), set(found)
    tp = sum(any(abs(f - e) <= tolerance for f in fnd) for e in exp)
    fp = sum(not any(abs(f - e) <= tolerance for e in exp) for f in fnd)
    return prf(tp, fp, len(exp) - tp)
