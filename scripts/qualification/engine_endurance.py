#!/usr/bin/env python3
"""G21 - Endurance du moteur reel : memoire d'Ollama stable sous des requetes toutes differentes.

Memes appels que la passerelle (/api/chat, contexte 2048, sans reflexion). La memoire lue est la memoire
anonyme du cgroup du conteneur : le cache de fichiers, recuperable, n'est pas compte.

  python scripts/qualification/engine_endurance.py --llm qwen3:4b-q4_K_M --container ollama --out f.json
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import qlib  # noqa: E402


def memory(container: str) -> dict[str, int] | None:
    """Mio de memoire anonyme et processus tues par manque de memoire ; None si le conteneur est mort."""
    run = subprocess.run(["docker", "exec", container, "cat", "/sys/fs/cgroup/memory.stat",  # noqa: S603, S607
                          "/sys/fs/cgroup/memory.events"], capture_output=True, text=True)
    if run.returncode:
        return None
    values = dict(line.split() for line in run.stdout.splitlines())
    return {"anon_mib": int(values["anon"]) // 2**20, "oom_kill": int(values["oom_kill"])}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--llm", required=True)
    ap.add_argument("--container", required=True)
    ap.add_argument("--requests", type=int, default=40)
    ap.add_argument("--max-growth-mib", type=int, default=0, help="echec au-dela (0 : mesure seule)")
    ap.add_argument("--ollama-url")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    ollama = qlib.Ollama(qlib.discover_ollama_url(a.ollama_url))
    samples, errors = [], []
    for i in range(a.requests):
        # Texte different a chaque fois, environ 900 tokens : un extrait documentaire ordinaire.
        rows = "\n".join(f"Ligne {i}-{k} : article {i * 31 + k}, montant {(i + 3) * (k + 7) * 1000} GNF"
                         for k in range(30))
        prompt = f"Dossier {i}\n{rows}\nCombien de lignes ? Un nombre."
        try:
            ollama.post("/api/chat", {
                "model": a.llm, "stream": False, "think": False,
                "options": {"num_ctx": 2048, "num_predict": 12},
                "messages": [{"role": "user", "content": prompt}]})
        except (qlib.OllamaError, OSError) as exc:
            errors.append({"requete": i, "erreur": str(exc)[:200]})
        sample = memory(a.container)
        if sample is None:
            errors.append({"requete": i, "erreur": "conteneur arrete"})
            break
        samples.append(sample)
        if i % 10 == 0:
            print(i, samples[-1], flush=True)
    if not samples:
        print(errors)
        return 1
    warm = samples[min(4, len(samples) - 1)]["anon_mib"]
    result = {"llm": a.llm, "requests": a.requests, "errors": errors, "warm_mib": warm,
              "max_mib": max(s["anon_mib"] for s in samples), "last_mib": samples[-1]["anon_mib"],
              "oom_kill": samples[-1]["oom_kill"], "samples_mib": [s["anon_mib"] for s in samples]}
    qlib.write_evidence(a.out, "engine-endurance", result)
    growth = result["max_mib"] - warm
    print({k: v for k, v in result.items() if k != "samples_mib"}, "hausse", growth, "Mio")
    return int(bool(errors or result["oom_kill"] or (a.max_growth_mib and growth > a.max_growth_mib)))


if __name__ == "__main__":
    raise SystemExit(main())
