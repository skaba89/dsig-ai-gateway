#!/usr/bin/env python3
"""Classement de vrais échecs GitHub Actions : candidat, règles de référence, modèles locaux.

    python ci_eval.py --engine ../dev-accelerator/engine.py            # candidat + règles
    python ci_eval.py --ollama qwen3:1.7b --out results/ollama.json    # modèle local (boucle locale)

Les règles ont été écrites en lisant les 40 cas « conception » : leur score y est optimiste.
Les 24 cas « controle » ont été tirés ensuite (un sur deux, sans lecture) et les règles n'ont
pas été retouchées. Les modèles n'ont vu aucun exemple étiqueté.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import statistics
import sys
import time
import urllib.request
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
CORPUS = HERE / "corpus" / "ci_failures.jsonl"
CATEGORIES = ["reseau", "test", "lint", "securite", "seuil", "autre"]
RULES = [
    ("reseau", r"registry-1\.docker\.io|auth\.docker\.io|Failed to fetch https?://|toomanyrequests"),
    ("securite", r"leaks found: [1-9]|\bCVE-\d{4}-\d+"),
    ("lint", r"\bSC\d{4}\b|^Found \d+ errors?\.$|Total issues \(by (?:severity|confidence)\)"),
    ("test", r"^=+ .*\b[1-9]\d* failed\b|^# fail [1-9]|^\s+[1-9]\d* failed$|^[1-9]\d* failed, "),
    ("seuil", r"\bPARTIAL\b|\"failures\": \[|\bNO-GO\b"),
]
# Le candidat ne propose pas ces catégories : on lui accorde la correspondance la plus favorable.
CANDIDATE_MAP = {
    "assertion": "test",
    "timeout": "reseau",
    "dependency": "autre",
    "permission": "autre",
    "syntax": "autre",
    "failure": "autre",
}
PROMPT = """Tu classes un échec de CI. Réponds par UN SEUL mot de cette liste :
reseau = téléchargement d'image ou de paquet impossible, service externe indisponible
test = un test automatisé a échoué
lint = analyse statique ou style
securite = vulnérabilité ou secret détecté
seuil = mesure de qualité ou de capacité sous le minimum exigé
autre = erreur de script, de configuration ou d'exécution

Journal :
{log}

Catégorie :"""


def load() -> list[dict]:
    return [json.loads(line) for line in CORPUS.read_text(encoding="utf-8").splitlines() if line]


def rules(text: str) -> str:
    return next((cat for cat, pattern in RULES if re.search(pattern, text, re.M)), "autre")


def candidate(engine_path: Path):
    spec = importlib.util.spec_from_file_location("candidate_engine", engine_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def classify(text: str) -> str:
        result = module.diagnose(text.splitlines())
        # Le moteur actuel expose une cause canonique ; conserver la lecture
        # historique des signaux pour les candidats antérieurs.
        if "cause" in result:
            cause = result["cause"]
            if cause not in CATEGORIES:
                raise ValueError("cause non reconnue dans le résultat candidat")
            return cause
        signals = result["signals"]
        specific = {k: v for k, v in signals.items() if k != "failure"}
        best = max(specific or signals or {"failure": 0}, key=(specific or signals or {"failure": 0}).get)
        return CANDIDATE_MAP.get(best, "autre")

    return classify


def ollama(model: str, base: str):
    if not re.match(r"http://(127\.0\.0\.1|localhost)(:\d+)?$", base):
        raise SystemExit("Ollama : boucle locale uniquement")

    def classify(text: str) -> str:
        # Mêmes bornes que POST /v1/chat de la passerelle : 6 000 caractères, 256 tokens.
        prompt = PROMPT.format(log=text[-4500:])
        body = {
            "model": model,
            "stream": False,
            "think": False,
            "messages": [{"role": "user", "content": prompt}],
            "options": {"temperature": 0, "seed": 7, "num_predict": 64, "num_ctx": 4096},
        }
        request = urllib.request.Request(  # noqa: S310 - hôte contrôlé ci-dessus
            f"{base}/api/chat", json.dumps(body).encode(), {"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(request, timeout=300) as response:  # noqa: S310
            answer = json.load(response)["message"]["content"].lower()
        found = [c for c in CATEGORIES if re.search(rf"\b{c}\b", answer.replace("é", "e"))]
        return found[0] if len(found) == 1 else "invalide"

    return classify


def evaluate(classify, rows: list[dict]) -> dict:
    results, seconds = [], []
    for row in rows:
        started = time.monotonic()
        got = classify(row["excerpt"])
        seconds.append(time.monotonic() - started)
        results.append({"job": row["job"], "expected": row["category"], "got": got})
    per = {c: [r["got"] == c for r in results if r["expected"] == c] for c in CATEGORIES}
    return {
        "correct": sum(r["expected"] == r["got"] for r in results),
        "total": len(results),
        "recall": {c: f"{sum(v)}/{len(v)}" for c, v in per.items()},
        # une fausse « panne réseau » pousse à relancer sans corriger : erreur la plus coûteuse
        "false_network": sum(r["got"] == "reseau" != r["expected"] for r in results),
        "median_seconds": round(statistics.median(seconds), 3),
        "rows": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--engine", type=Path)
    parser.add_argument("--ollama", nargs="*", default=[])
    parser.add_argument("--base", default="http://127.0.0.1:11434")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    everything = load()
    methods = {"regles": rules}
    if args.engine:
        methods["candidat"] = candidate(args.engine)
    methods.update({model: ollama(model, args.base) for model in args.ollama})
    report = {}
    for split in ("conception", "controle"):
        rows = [r for r in everything if r["split"] == split]
        majority = Counter(r["category"] for r in rows).most_common(1)[0][0]
        for name, method in {"majoritaire": lambda _, m=majority: m, **methods}.items():
            data = report.setdefault(split, {})[name] = evaluate(method, rows)
            score = f"{data['correct']}/{data['total']}"
            print(
                f"{split:<11}{name:<14} {score}  faux réseau {data['false_network']}  "
                f"médiane {data['median_seconds']} s  {data['recall']}",
                flush=True,
            )
    if args.out:
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
