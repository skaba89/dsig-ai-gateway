#!/usr/bin/env python3
"""Porte de mise en production (V19) — exécutée par l'exploitant sur le VPS.

    python3 scripts/release_gate.py release-0.5.0.json --env rec|prd [--out state/release-prd.env]

Entrée : le manifeste produit par le workflow `release` (références d'images
par empreinte, SBOM, état de signature). Contrôles :

| Contrôle | REC | PRD |
|---|---|---|
| Images référencées par empreinte (@sha256:...) depuis ghcr.io | exigé | exigé |
| Analyse Trivy HIGH/CRITICAL corrigeables sans résultat | exigé | exigé |
| SBOM présent pour chaque image | exigé | exigé |
| Signature cosign vérifiée avec deploy/cosign.pub | avertissement | **exigé** |
| Dernière qualification OVH (state/ovh-qualification-*.json) : GO | avertissement | **exigé** |
| Budget mémoire courant (scripts/20-memory-budget.sh) : GO | exigé | exigé |

Sortie 0 = autorisé (fichier d'environnement écrit) ; 1 = refusé ; 2 = erreur.
Aucune action sur les conteneurs : ce script ne fait que décider.
"""
from __future__ import annotations

import argparse
import glob
import json
import re
import subprocess  # noqa: S404 - appels fixes (cosign, budget mémoire), sans shell
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIGEST_REF = re.compile(r"^ghcr\.io/[a-z0-9._/-]+@sha256:[0-9a-f]{64}$")
IMAGES = ("gateway", "ml")
ENV_VARS = {"gateway": "GATEWAY_IMAGE", "ml": "ML_IMAGE"}
Runner = Callable[[list[str]], int]


def _run(cmd: list[str]) -> int:
    return subprocess.run(cmd, cwd=ROOT, capture_output=True, check=False).returncode  # noqa: S603


def latest_qualification(state_dir: Path) -> dict | None:
    files = sorted(glob.glob(str(state_dir / "ovh-qualification-*.json")))
    return json.loads(Path(files[-1]).read_text("utf-8")) if files else None


def evaluate(manifest: dict, env: str, *, state_dir: Path, pubkey: Path, run: Runner | None = None) -> dict:
    run = run or _run  # résolu à l'appel : substituable en test
    blocking: list[str] = []
    warnings: list[str] = []

    def need(cond: bool, msg: str, strict: bool = True) -> None:
        if not cond:
            (blocking if strict else warnings).append(msg)

    prd = env == "prd"
    images = manifest.get("images", {})
    for name in IMAGES:
        img = images.get(name) or {}
        ref = img.get("ref", "")
        need(bool(DIGEST_REF.match(ref)),
             f"{name} : référence non épinglée par empreinte ghcr.io ({ref or 'absente'})")
        need(img.get("trivy") == "PASS", f"{name} : analyse Trivy absente ou en échec")
        need(bool(img.get("sbom_sha256")), f"{name} : SBOM absent")
        signed = bool(img.get("signed")) and pubkey.is_file() and DIGEST_REF.match(ref) is not None
        if signed:
            # Clé publique de l'organisation ; journal de transparence public non utilisé (dépôt privé).
            signed = run(["cosign", "verify", "--key", str(pubkey), "--insecure-ignore-tlog=true", ref]) == 0
        need(signed, f"{name} : signature cosign absente ou invalide", strict=prd)

    q = latest_qualification(state_dir)
    need(q is not None and q.get("verdict") == "GO", "dernière qualification OVH absente ou différente de GO",
         strict=prd)
    # Même calcul que l'installation : limites réelles du compose et services IA déjà démarrés.
    budget = run(["bash", "scripts/20-memory-budget.sh"])
    need(budget == 0, "budget mémoire courant NO-GO (scripts/20-memory-budget.sh)")
    return {"env": env, "version": manifest.get("version"), "verdict": "REFUSED" if blocking else "ALLOWED",
            "blocking": blocking, "warnings": warnings}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("manifest")
    ap.add_argument("--env", choices=("rec", "prd"), required=True)
    ap.add_argument("--out")
    ap.add_argument("--state-dir", default=str(ROOT / "state"))
    ap.add_argument("--pubkey", default=str(ROOT / "deploy" / "cosign.pub"))
    a = ap.parse_args(argv)
    try:
        manifest = json.loads(Path(a.manifest).read_text("utf-8"))
    except (OSError, ValueError) as exc:
        print(json.dumps({"verdict": "ERROR", "error": str(exc)}))
        return 2
    r = evaluate(manifest, a.env, state_dir=Path(a.state_dir), pubkey=Path(a.pubkey))
    print(json.dumps(r, ensure_ascii=False))
    if r["verdict"] != "ALLOWED":
        return 1
    if a.out:
        lines = [f"{ENV_VARS[n]}={manifest['images'][n]['ref']}" for n in IMAGES]
        Path(a.out).write_text("\n".join(lines) + "\n", "utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
