#!/usr/bin/env python3
"""Résumé d'un ou plusieurs résultats de bench/run.py.

Critères fixés avant lecture des totaux : un gain est retenu si la réduction médiane appariée
(même tâche, même répétition) atteint 30 %, si l'intervalle bootstrap à 95 % exclut zéro et si
aucun succès n'est perdu par rapport au bras de référence.
"""

from __future__ import annotations

import json
import random
import statistics
import sys
from pathlib import Path


def pairs(rows: list[dict], before: str, after: str, key: str) -> list[float]:
    index = {(r["arm"], r["task"], r["rep"]): r for r in rows if key in r}
    return [
        1 - index[(after, task, rep)][key] / row[key]
        for (arm, task, rep), row in index.items()
        if arm == before and (after, task, rep) in index
    ]


def interval(values: list[float]) -> tuple[float, float]:
    rng = random.Random(7)  # noqa: S311 - rééchantillonnage statistique
    medians = sorted(statistics.median(rng.choices(values, k=len(values))) for _ in range(5000))
    return medians[125], medians[4874]


def main() -> int:
    for name in sys.argv[1:]:
        data = json.loads(Path(name).read_text(encoding="utf-8"))
        rows = data["rows"]
        print(f"\n## {data['model']} ({data['client']}), {len(rows)} essais\n")
        print(
            "| Bras | Succès | Tokens traités (médiane) | Tours | Durée (s) | Prix public indicatif, total |"
        )
        print("|---|---|---|---|---|---|")
        arms = list(dict.fromkeys(r["arm"] for r in rows))
        for arm in arms:
            mine = [r for r in rows if r["arm"] == arm]
            ok = [r for r in mine if "tokens_processed" in r]
            cells = [statistics.median(r[k] for r in ok) for k in ("tokens_processed", "turns", "seconds")]
            cost = sum(r["list_price_usd"] or 0 for r in ok)
            print(
                f"| {arm} | {sum(r['success'] for r in mine)}/{len(mine)} | {cells[0]:,.0f} | {cells[1]:g} "
                f"| {cells[2]:g} | {cost:.2f} $ |".replace(",", " ")
            )
        print(
            "\n| Comparaison | Mesure | Réduction médiane appariée | IC 95 % | Paires |"
            "\n|---|---|---|---|---|"
        )
        for before, after in (("actuel", "profil_mcp"), ("profil_mcp", "profil_mcp+module")):
            if before not in arms:
                continue
            for key, label in (
                ("tokens_processed", "tokens"),
                ("list_price_usd", "prix"),
                ("seconds", "durée"),
            ):
                values = pairs(rows, before, after, key)
                low, high = interval(values)
                print(
                    f"| {before} → {after} | {label} | {statistics.median(values):+.1%} "
                    f"| [{low:+.1%} ; {high:+.1%}] | {len(values)} |"
                )
        print("\n| Tâche | " + " | ".join(arms) + " |\n|---|" + "---|" * len(arms))
        for task in dict.fromkeys(r["task"] for r in rows):
            cells = [
                statistics.median(
                    r["tokens_processed"]
                    for r in rows
                    if r["arm"] == a and r["task"] == task and "tokens_processed" in r
                )
                for a in arms
            ]
            print(f"| {task} | " + " | ".join(f"{c:,.0f}".replace(",", " ") for c in cells) + " |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
