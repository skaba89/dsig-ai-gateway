#!/usr/bin/env python3
"""Qualification fonctionnelle du modele local via la passerelle (stdlib).

Mesure la latence reelle et verifie des reponses simples en francais.
Les resultats sont ecrits tels quels : aucun chiffre n'est extrapole.
Necessite une cle v2 de scope "chat" dans QUALIFICATION_KEY, ou la cle
"qualification" d'un fichier V0.1.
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

CASES = [
    ("Reponds uniquement par un nombre : combien font deux plus deux ?", ["4", "quatre"]),
    ("Quelle est la capitale de la Guinee ? Reponds en un mot.", ["conakry"]),
    ("Traduis en anglais : bonjour", ["hello", "good morning", "hi"]),
]


def key() -> str:
    if os.getenv("QUALIFICATION_KEY"):
        return os.environ["QUALIFICATION_KEY"]
    data = json.loads(Path("secrets/keys.json").read_text())
    if "qualification" in data:
        return data["qualification"]
    raise SystemExit("definir QUALIFICATION_KEY (cle de scope chat)")


def call(url: str, k: str, prompt: str) -> tuple[int, dict, float]:
    body = json.dumps({"prompt": prompt, "max_tokens": 48}).encode()
    req = urllib.request.Request(url, data=body, headers={  # noqa: S310 - URL fixe en 127.0.0.1
        "Authorization": "Bearer " + k, "Content-Type": "application/json"})
    t = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=240) as r:  # noqa: S310 - localhost only
            return r.status, json.load(r), time.monotonic() - t
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}"), time.monotonic() - t


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    url = f"http://127.0.0.1:{os.getenv('GATEWAY_PORT', '18080')}/v1/chat"
    k = key()
    results, latencies = [], []
    for _ in range(a.runs):
        for prompt, expected in CASES:
            status, body, secs = call(url, k, prompt)
            if status == 429:  # respecte la limite par cle, puis reessaie une fois
                time.sleep(10)
                status, body, secs = call(url, k, prompt)
            text = (body.get("text") or "").lower()
            ok = status == 200 and any(e in text for e in expected)
            results.append({"prompt": prompt, "status": status, "ok": ok, "model": body.get("model"),
                            "seconds": round(secs, 2), "text": body.get("text"),
                            "usage": body.get("usage")})
            if status == 200:
                latencies.append(secs)
            time.sleep(6)
    passed = sum(r["ok"] for r in results)
    report = {
        "model": next((r["model"] for r in results if r["model"]), None),
        "cases": len(results), "passed": passed,
        "latency_s": {"min": round(min(latencies), 2), "median": round(statistics.median(latencies), 2),
                      "max": round(max(latencies), 2)} if latencies else None,
        "verdict": "PASS" if passed == len(results) else ("PARTIAL" if passed else "FAIL"),
        "results": results,
    }
    Path(a.out).write_text(json.dumps(report, ensure_ascii=False, indent=1))
    print(json.dumps({k2: report[k2] for k2 in ("cases", "passed", "latency_s", "verdict")}))
    raise SystemExit(0 if report["verdict"] == "PASS" else 1)


if __name__ == "__main__":
    main()
