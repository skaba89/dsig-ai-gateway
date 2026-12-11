#!/usr/bin/env python3
"""Qualification fonctionnelle d'un modèle local via la passerelle (stdlib).

Jeu de cas en français (arithmétique, connaissance factuelle, traduction,
extraction et classification). Chaque cas est répété
``--runs`` fois : la variabilité de l'échantillonnage du modèle est mesurée,
pas masquée. Verdict : PASS seulement si TOUS les essais réussissent.

Les réponses sont écrites telles quelles : aucun chiffre n'est extrapolé.
Ce jeu est petit (preuve de fonctionnement, pas évaluation statistique) : la
campagne V20 l'étend sur un corpus métier annoté.

Clé : QUALIFICATION_KEY (scope chat) ou clé "qualification" d'un fichier V0.1.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import time
import urllib.error
import urllib.request
from pathlib import Path

# (identifiant, prompt, au moins une de ces chaînes attendue, aucune de celles-ci tolérée)
CASES: list[tuple[str, str, list[str], list[str]]] = [
    ("arith", "Réponds uniquement par un nombre : combien font deux plus deux ?", ["4", "quatre"], []),
    ("arith2", "Calcule 15 multiplié par 3. Réponds uniquement par le résultat.", ["45"], []),
    ("capitale", "Quelle est la capitale de la Guinée ? Réponds en un seul mot.", ["conakry"], []),
    ("traduction", "Traduis en anglais le mot « bonjour ». Réponds en un mot.",
     ["hello", "good morning", "hi"], []),
    ("extraction_date", "Dans la phrase « La facture n° 2026-118 est payable avant le 15 mars 2026 », "
     "quelle est la date limite ? Réponds uniquement par la date.",
     ["15 mars 2026", "15/03/2026", "2026-03-15"], []),
    ("extraction_montant", "Texte : « Montant total : 48 500 000 GNF ». Quel est le montant ? "
     "Réponds uniquement par le montant.", ["48 500 000", "48500000", "48.500.000"], []),
    ("sentiment", "Classe ce message client en POSITIF ou NEGATIF, réponds par un seul mot : "
     "« Le service était lent et personne ne m'a répondu. »", ["negatif", "négatif"], ["positif"]),
    ("oui_non", "Réponds uniquement par OUI ou NON : Paris est-elle en Guinée ?", ["non"], ["oui"]),
]

# Le RAG et le refus hors corpus sont évalués dans rag-eval.
CASES_BY_CAPABILITY = {
    "arithmetique": ("arith", "arith2"),
    "connaissance_factuelle_autonome": ("capitale", "oui_non"),
    "traduction": ("traduction",),
    "extraction": ("extraction_date", "extraction_montant"),
    "classification": ("sentiment",),
    "redaction_assistee": (),
}


def capability_results(results: list[dict]) -> dict[str, dict[str, int | str]]:
    by_capability: dict[str, dict[str, int | str]] = {}
    for capability, case_ids in CASES_BY_CAPABILITY.items():
        attempts = [result for result in results if result["case"] in case_ids]
        passed = sum(result["ok"] for result in attempts)
        verdict = "NOT_MEASURED"
        if attempts:
            verdict = "PASS" if passed == len(attempts) else ("PARTIAL" if passed else "FAIL")
        by_capability[capability] = {"cases": len(attempts), "passed": passed, "verdict": verdict}
    return by_capability


def key() -> str:
    if os.getenv("QUALIFICATION_KEY"):
        return os.environ["QUALIFICATION_KEY"]
    data = json.loads(Path("secrets/keys.json").read_text())
    if "qualification" in data:
        return data["qualification"]
    raise SystemExit("définir QUALIFICATION_KEY (clé de scope chat)")


def call(url: str, k: str, prompt: str, model: str | None) -> tuple[int, dict, float]:
    payload = {"prompt": prompt, "max_tokens": 48}
    if model:
        payload["model"] = model
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers={  # noqa: S310 - 127.0.0.1
        "Authorization": "Bearer " + k, "Content-Type": "application/json"})
    t = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=240) as r:  # noqa: S310 - localhost only
            return r.status, json.load(r), time.monotonic() - t
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}"), time.monotonic() - t


def judge(text: str, expected: list[str], forbidden: list[str]) -> bool:
    t = text.lower()
    return any(e in t for e in expected) and not any(f in t for f in forbidden)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--model", help="modèle explicite (sinon : défaut de la passerelle)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--pause", type=float, default=float(os.getenv("QUALIFY_PAUSE_S", "6")),
                    help="pause entre appels (respect de la limite par clé)")
    a = ap.parse_args()
    if a.runs < 1:
        ap.error("--runs doit être au moins égal à 1")
    url = f"http://127.0.0.1:{os.getenv('GATEWAY_PORT', '18080')}/v1/chat"
    k = key()
    results, latencies = [], []
    for run in range(a.runs):
        for case_id, prompt, expected, forbidden in CASES:
            status, body, secs = call(url, k, prompt, a.model)
            if status == 429:  # respecte la limite par clé, puis réessaie une fois
                time.sleep(10)
                status, body, secs = call(url, k, prompt, a.model)
            text = body.get("text") or ""
            ok = status == 200 and judge(text, expected, forbidden)
            results.append({"case": case_id, "run": run + 1, "status": status, "ok": ok,
                            "model": body.get("model"), "seconds": round(secs, 2), "text": text,
                            "usage": body.get("usage")})
            if status == 200:
                latencies.append(secs)
            time.sleep(a.pause)
    passed = sum(r["ok"] for r in results)
    by_case = {c[0]: sum(r["ok"] for r in results if r["case"] == c[0]) for c in CASES}
    report = {
        "model": next((r["model"] for r in results if r["model"]), a.model),
        "cases": len(results), "passed": passed, "runs": a.runs, "passed_by_case": by_case,
        "capabilities": capability_results(results),
        "latency_s": {"min": round(min(latencies), 2), "median": round(statistics.median(latencies), 2),
                      "max": round(max(latencies), 2)} if latencies else None,
        "verdict": "PASS" if passed == len(results) else ("PARTIAL" if passed else "FAIL"),
        "results": results,
    }
    Path(a.out).write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k2: report[k2] for k2 in ("model", "cases", "passed", "passed_by_case", "capabilities",
                                                  "latency_s", "verdict")}, ensure_ascii=False))
    raise SystemExit(0 if report["verdict"] == "PASS" else 1)


if __name__ == "__main__":
    main()
