#!/usr/bin/env python3
"""Mesures appariées du banc. Une réduction positive indique une économie."""

from __future__ import annotations

import argparse
import json
import math
import random
import re
import statistics
import sys
from pathlib import Path

TARGET = ("actuel", "essentiel")
COMPARISONS = (("actuel", "profil_mcp"), ("profil_mcp", "profil_mcp+module"), TARGET)
TASKS = {"corriger", "localiser", "diagnostiquer_ci", "ajouter_option"}


def interval(values: list[float]) -> tuple[float, float]:
    rng = random.Random(7)  # noqa: S311 - rééchantillonnage statistique
    medians = sorted(statistics.median(rng.choices(values, k=len(values))) for _ in range(5000))
    return medians[125], medians[4874]


def index_trials(data):
    rows = data["rows"]
    if not rows:
        raise ValueError("Aucun essai")
    arms = {}
    tasks = set()
    reps = set()
    for row in rows:
        task, rep, arm = row["task"], row["rep"], row["arm"]
        if not isinstance(task, str) or not task or arm not in {a for pair in COMPARISONS for a in pair}:
            raise ValueError("Tâche ou bras invalide")
        if type(rep) is not int or rep < 0 or type(row["success"]) is not bool:
            raise ValueError("Répétition ou succès invalide")
        trials = arms.setdefault(arm, {})
        if (task, rep) in trials:
            raise ValueError("Essai en double")
        trials[task, rep] = row
        tasks.add(task)
        reps.add(rep)
    if max(reps) + 1 != len(reps) or len(tasks) * len(reps) * len(arms) != len(rows):
        raise ValueError("Paires incomplètes")
    if "plan" in data:
        plan = data["plan"]
        if (set(plan["tasks"]) != tasks or set(plan["arms"]) != set(arms)
                or len(plan["tasks"]) != len(tasks) or len(plan["arms"]) != len(arms)
                or type(plan["reps"]) is not int or plan["reps"] != len(reps)):
            raise ValueError("Plan inachevé")
    if "essentiel" in arms and "actuel" not in arms:
        raise ValueError("Référence manquante")
    return arms


def metric(row, key):
    value = row.get(key)
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        return None
    if key == "tokens_processed":
        if type(value) is not int or not value:
            return None
        if "tokens" in row:
            counts = row["tokens"]
            required = {
                "input_tokens",
                "output_tokens",
                "cache_read_input_tokens",
                "cache_creation_input_tokens",
            }
            if not isinstance(counts, dict) or set(counts) != required:
                return None
            if any(type(n) is not int or n < 0 for n in counts.values()):
                return None
            if sum(counts.values()) != value:
                raise ValueError("Total des tokens incohérent")
    return value


def aggregate(rows, key, fmt, operation=statistics.median):
    values = [metric(row, key) for row in rows]
    if not values or None in values:
        return "ND"
    return format(operation(values), fmt).replace(",", " ")


def comparison(before, after, key):
    if not before or before.keys() != after.keys():
        raise ValueError("Paires incomplètes")
    values = []
    lost = 0
    for pair, row in before.items():
        other = after[pair]
        lost += int(row["success"] and not other["success"])
        a, b = metric(row, key), metric(other, key)
        if a and b is not None:
            values.append(1 - b / a)
    if len(values) != len(before):
        return "ND", "ND", len(values), lost, "INCOMPLET"
    median = statistics.median(values)
    low, high = interval(values)
    qualified = round(median, 12) >= 0.30 and low > 0 and not lost and len(values) >= 2
    decision = "GO" if qualified and any(row["success"] for row in before.values()) else "NO-GO"
    return f"{median:+.1%}", f"[{low:+.1%} ; {high:+.1%}]", len(values), lost, decision


def target_verdict(data):
    """Gate for the new objective, separate from the historical 30% rule."""
    arms = index_trials(data)
    if not all(name in arms for name in TARGET) or "plan" not in data:
        return "INCOMPLET"
    if not re.fullmatch(r"[a-fA-F0-9]{40}|[a-fA-F0-9]{64}", data.get("baseline", "")):
        return "INCOMPLET"
    plan = data["plan"]
    if set(plan["tasks"]) != TASKS or plan["reps"] < 3:
        return "INCOMPLET"
    before, after = (arms[name] for name in TARGET)
    savings = []
    passed = True
    for pair, row in before.items():
        other = after[pair]
        a, b = (metric(item, "tokens_processed") for item in (row, other))
        if not a or not b or not row.get("tokens") or not other.get("tokens"):
            return "INCOMPLET"
        passed &= all(item["success"] and item.get("stop") == "success" for item in (row, other))
        savings.append(1 - b / a)
    low, _ = interval(savings)
    if not passed or statistics.median(savings) <= 0.50 or low <= 0.50:
        return "NO-GO"
    return "GO"


def report(data):
    arms = index_trials(data)
    print(f"\n## {data['model']} ({data['client']}), {len(data['rows'])} essais\n")
    print(f"Référence `{data.get('baseline', 'ND')}` · Candidat `{data.get('candidate', 'ND')}`\n")
    print("| Bras | Succès | Tokens traités (médiane) | Tours | Durée (s) | Prix indicatif (USD) |")
    print("|---|---|---|---|---|---|")
    for arm, trials in arms.items():
        rows = list(trials.values())
        cells = [
            aggregate(rows, k, fmt)
            for k, fmt in (("tokens_processed", ",.0f"), ("turns", "g"), ("seconds", "g"))
        ]
        cells.append(aggregate(rows, "list_price_usd", ".2f", sum))
        print(f"| {arm} | {sum(r['success'] for r in rows)}/{len(rows)} | " + " | ".join(cells) + " |")
    print("\n| Comparaison | Mesure | Réduction médiane | IC 95 % | Paires | Succès perdus | Gain ≥ 30 % |")
    print("|---|---|---|---|---|---|---|")
    decisions = []
    for before, after in COMPARISONS:
        if before not in arms or after not in arms:
            continue
        for key, label in (("tokens_processed", "tokens"), ("list_price_usd", "prix"), ("seconds", "durée")):
            median, bounds, count, lost, decision = comparison(arms[before], arms[after], key)
            if label == "tokens":
                decisions.append(decision)
            else:
                decision = "—"
            print(
                f"| {before} → {after} | {label} | {median} | {bounds} | "
                f"{count}/{len(arms[before])} | {lost} | {decision} |"
            )
    print("\n| Tâche | " + " | ".join(arms) + " |\n|---|" + "---|" * len(arms))
    for task in dict.fromkeys(r["task"] for r in data["rows"]):
        cells = [
            aggregate([r for (t, _), r in trials.items() if t == task], "tokens_processed", ",.0f")
            for trials in arms.values()
        ]
        print(f"| {task} | " + " | ".join(cells) + " |")
    return decisions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--exceed-50", action="store_true", help="exiger le gain strict du profil essentiel")
    mode.add_argument("--require-gain", action="store_true", help="exiger le gain sur chaque comparaison")
    args = parser.parse_args()
    failed = incomplete = False
    for path in args.files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            decisions = report(data)
            if args.exceed_50 or any(row["arm"] == "essentiel" for row in data["rows"]):
                strict = target_verdict(data)
                print(f"\n{path.name} — objectif strict > 50 % sur tâches complètes — {strict}")
                if args.exceed_50:
                    decisions = [strict]
        except (ValueError, KeyError, TypeError, OSError, OverflowError) as error:
            print(f"{path.name} — rapport invalide ({error})", file=sys.stderr)
            return 2
        if not decisions or "INCOMPLET" in decisions:
            print(f"{path.name} — comparaison de tokens indisponible", file=sys.stderr)
            incomplete = True
        failed |= "NO-GO" in decisions
    return 2 if incomplete else int((args.require_gain or args.exceed_50) and failed)


if __name__ == "__main__":
    sys.exit(main())
