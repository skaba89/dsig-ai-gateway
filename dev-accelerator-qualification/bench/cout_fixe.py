"""Comparer le coût fixe observé sans le confondre avec une tâche de développement."""

import argparse
import json
from pathlib import Path


def compare(lines):
    pairs = {}
    for line in lines:
        row = json.loads(line)
        model, config = row["modele"], row["configuration"]
        if config not in ("actuelle", "sans MCP ni skills"):
            continue
        values = pairs.setdefault(model, {})
        value = row["tokens_entree"]
        if config in values or type(value) is not int or value <= 0:
            raise ValueError("Mesure absente, invalide ou dupliquée")
        values[config] = value
    if not pairs or any(len(values) != 2 for values in pairs.values()):
        raise ValueError("Paire incomplète")
    for model, values in pairs.items():
        before, after = values["actuelle"], values["sans MCP ni skills"]
        yield model, before, after, 1 - after / before


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    with args.archive.open(encoding="utf-8") as records:
        print("Appel minimal uniquement. Une observation par configuration et par modèle.")
        for model, before, after, reduction in compare(records):
            print(f"{model} | {before} → {after} tokens d'entrée | −{reduction:.2%}" if reduction >= 0
                  else f"{model} | {before} → {after} tokens d'entrée | +{-reduction:.2%}")
