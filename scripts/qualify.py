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
import re
import statistics
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ORACLE_VERSION = "exact-answer@1"

# (identifiant, prompt, réponses complètes admises, réponses interdites)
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
     "Réponds uniquement par le montant.", ["48 500 000", "48500000", "48.500.000",
      "48 500 000 GNF", "48500000 GNF", "48.500.000 GNF"], []),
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


def normalise_digest(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    hex_digest = value.lower().removeprefix("sha256:")
    return "sha256:" + hex_digest if re.fullmatch(r"[0-9a-f]{64}", hex_digest) else None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def local_open(request: urllib.request.Request, timeout: int):
    # Hard guard even when called outside CLI; no inherited HTTP proxy or redirects.
    parsed = urllib.parse.urlsplit(request.full_url)
    if (parsed.scheme != "http" or parsed.hostname != "127.0.0.1"
            or parsed.username is not None or parsed.password is not None
            or parsed.port is None or not 1 <= parsed.port <= 65535
            or parsed.path not in {"/v1/chat", "/api/chat"} or parsed.query or parsed.fragment):
        raise ValueError("local loopback URL required")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    return opener.open(request, timeout=timeout)


def call(url: str, k: str, prompt: str, model: str | None) -> tuple[int, dict, float]:
    payload = {"prompt": prompt, "max_tokens": 48}
    if model:
        payload["model"] = model
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers={  # noqa: S310 - 127.0.0.1
        "Authorization": "Bearer " + k, "Content-Type": "application/json"})
    t = time.monotonic()
    try:
        with local_open(req, timeout=240) as r:
            return r.status, _decode(r.read()), time.monotonic() - t
    except urllib.error.HTTPError as e:
        return e.code, _decode(e.read()), time.monotonic() - t
    except (OSError, TimeoutError):
        # Failure is counted, not dropped. Never include request headers or secrets.
        return 0, {}, time.monotonic() - t


def _decode(raw: bytes) -> dict:
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _normalise_answer(text: str) -> str:
    # Normalise equivalent French typography, not answer content or numbers.
    return " ".join(unicodedata.normalize("NFC", text).casefold().split()).rstrip(".!?").strip()


def judge(text: object, expected: list[str], forbidden: list[str]) -> bool:
    if not isinstance(text, str):
        return False
    answer = _normalise_answer(text)
    return bool(answer) and answer in {_normalise_answer(x) for x in expected} and not any(
        _normalise_answer(x) in answer for x in forbidden
    )


def valid_result(status: int, body: object, model: str | None,
                 expected: list[str], forbidden: list[str]) -> bool:
    if status != 200 or not isinstance(body, dict):
        return False
    observed = body.get("model")
    return (isinstance(observed, str) and bool(observed.strip())
            and (model is None or observed == model)
            and judge(body.get("text"), expected, forbidden))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--model", help="modèle explicite (sinon : défaut de la passerelle)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--model-digest", help="digest SHA-256 complet déclaré, à relever dans l’inventaire réel")
    ap.add_argument("--pause", type=float, default=float(os.getenv("QUALIFY_PAUSE_S", "6")),
                    help="pause entre appels (respect de la limite par clé)")
    a = ap.parse_args()
    if a.runs < 1 or a.pause < 0:
        ap.error("--runs doit être au moins égal à 1 et --pause positive ou nulle")
    declared_digest = normalise_digest(a.model_digest)
    if a.model_digest is not None and (declared_digest is None or not a.model):
        ap.error("--model-digest exige --model et un SHA-256 complet")
    try:
        port = int(os.getenv("GATEWAY_PORT", "18080"))
    except ValueError:
        ap.error("GATEWAY_PORT doit être un port local entier")
    if not 1 <= port <= 65535:
        ap.error("GATEWAY_PORT doit être compris entre 1 et 65535")
    url = f"http://127.0.0.1:{port}/v1/chat"
    k = key()
    results, latencies = [], []
    expected_model = a.model
    for run in range(a.runs):
        for case_id, prompt, expected, forbidden in CASES:
            status, body, secs = call(url, k, prompt, a.model)
            was_retried = status == 429
            if was_retried:  # respecte la limite par clé, puis réessaie une fois
                time.sleep(10)
                status, body, secs = call(url, k, prompt, a.model)
            observed = body.get("model")
            if expected_model is None and status == 200 and isinstance(observed, str) and observed.strip():
                expected_model = observed
            ok = valid_result(status, body, expected_model, expected, forbidden)
            results.append({"case": case_id, "run": run + 1, "status": status, "ok": ok,
                            "model": observed, "seconds": round(secs, 2), "text": body.get("text"),
                            "usage": body.get("usage"), "retried_429": was_retried})
            if status == 200:
                latencies.append(secs)
            time.sleep(a.pause)
    passed = sum(r["ok"] for r in results)
    by_case = {c[0]: sum(r["ok"] for r in results if r["case"] == c[0]) for c in CASES}
    report = {
        "model": expected_model, "requested_model": a.model, "oracle_version": ORACLE_VERSION,
        "declared_model_digest": declared_digest, "digest_verified": False,
        "cases": len(results), "passed": passed, "runs": a.runs, "passed_by_case": by_case,
        "capabilities": capability_results(results),
        "latency_s": {"min": round(min(latencies), 2), "median": round(statistics.median(latencies), 2),
                      "max": round(max(latencies), 2)} if latencies else None,
        "verdict": "PASS" if passed == len(results) else ("PARTIAL" if passed else "FAIL"),
        "results": results,
    }
    Path(a.out).write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    fields = ("model", "oracle_version", "cases", "passed", "passed_by_case", "capabilities",
              "latency_s", "verdict")
    print(json.dumps({field: report[field] for field in fields}, ensure_ascii=False))
    raise SystemExit(0 if report["verdict"] == "PASS" else 1)


if __name__ == "__main__":
    main()
