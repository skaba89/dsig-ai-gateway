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
| Qualification complète du commit et de l'image sur l'hôte cible | avertissement | **exigé** |
| Budget mémoire courant (scripts/20-memory-budget.sh) : GO | exigé | exigé |

Sortie 0 = autorisé (fichier d'environnement écrit) ; 1 = refusé ; 2 = erreur.
Aucune action sur les conteneurs : ce script ne fait que décider.
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import re
import subprocess  # noqa: S404 - appels fixes (cosign, budget mémoire), sans shell
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIGEST_REF = re.compile(r"ghcr\.io/[a-z0-9._/-]+@sha256:[0-9a-f]{64}")
GIT_COMMIT = re.compile(r"[0-9a-f]{40}")
IMAGES = ("gateway", "ml")
ENV_VARS = {"gateway": "GATEWAY_IMAGE", "ml": "ML_IMAGE"}
REQUIRED_OVH_STEPS = dict.fromkeys(
    ("audit", "saas_before", "backup", "install", "watchdog", "inference",
     "http_security", "saas_regression"),
    "PASS",
) | {"memory_budget": "GO", "release_image": "PASS"}
Runner = Callable[[list[str]], int]


def _run(cmd: list[str]) -> int:
    try:
        return subprocess.run(cmd, cwd=ROOT, capture_output=True, check=False).returncode  # noqa: S603
    except OSError:
        return 1


def host_fingerprint() -> str | None:
    try:
        identifier = Path("/etc/machine-id").read_bytes().strip()
    except OSError:
        return None
    if not re.fullmatch(rb"[0-9a-f]{32}", identifier):
        return None
    return hashlib.sha256(identifier).hexdigest()


def latest_qualification(state_dir: Path) -> dict | None:
    files = sorted(glob.glob(str(state_dir / "ovh-qualification-*.json")))
    if not files:
        return None
    try:
        report = json.loads(Path(files[-1]).read_text("utf-8"))
    except (OSError, ValueError):
        return None
    return report if isinstance(report, dict) else None


def _qualification_problem(report: dict | None, commit: str, gateway_ref: str, profile: str) -> str | None:
    if report is None or report.get("verdict") != "GO":
        return "dernière qualification OVH absente ou différente de GO"
    if report.get("mode") != "release" or report.get("execution") != "target":
        return "qualification OVH : une recette complète de l'image publiée sur la cible est requise"
    steps = report.get("steps")
    if not isinstance(steps, dict) or any(steps.get(k) != v for k, v in REQUIRED_OVH_STEPS.items()):
        return "qualification OVH : étapes obligatoires incomplètes ou en échec"
    host = host_fingerprint()
    if not host or report.get("host") != host or report.get("profile") != profile:
        return "qualification OVH : hôte ou profil différent de la cible"
    if report.get("commit") != commit or report.get("gateway_image") != gateway_ref:
        return "qualification OVH : commit ou image différent du candidat"
    return None


def evaluate(
    manifest: dict, env: str, *, state_dir: Path, pubkey: Path,
    run: Runner | None = None, profile: str = "ultra-lite",
) -> dict:
    run = run or _run  # résolu à l'appel : substituable en test
    blocking: list[str] = []
    warnings: list[str] = []

    def need(cond: bool, msg: str, strict: bool = True) -> None:
        if not cond:
            (blocking if strict else warnings).append(msg)

    prd = env == "prd"
    commit = manifest.get("commit", "")
    valid_commit = isinstance(commit, str) and GIT_COMMIT.fullmatch(commit) is not None
    if prd:
        need(valid_commit, "commit complet absent ou invalide dans le manifeste")
    images = manifest.get("images", {})
    for name in IMAGES:
        img = images.get(name) or {}
        ref = img.get("ref", "")
        pinned = isinstance(ref, str) and DIGEST_REF.fullmatch(ref) is not None
        need(pinned,
             f"{name} : référence non épinglée par empreinte ghcr.io ({ref or 'absente'})")
        need(img.get("trivy") == "PASS", f"{name} : analyse Trivy absente ou en échec")
        need(bool(img.get("sbom_sha256")), f"{name} : SBOM absent")
        signed = img.get("signed") is True and pubkey.is_file() and pinned and (not prd or valid_commit)
        if signed:
            # Clé publique de l'organisation ; journal de transparence public non utilisé (dépôt privé).
            cosign = ["cosign", "verify", "--key", str(pubkey), "--insecure-ignore-tlog=true"]
            if prd:
                cosign.extend(["-a", f"git_sha={commit}"])
            signed = run([*cosign, ref]) == 0
        need(signed, f"{name} : signature cosign absente ou invalide", strict=prd)

    gateway_ref = (images.get("gateway") or {}).get("ref", "")
    problem = _qualification_problem(latest_qualification(state_dir), commit, gateway_ref, profile)
    if problem:
        (blocking if prd else warnings).append(problem)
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
    if not isinstance(manifest, dict):
        print(json.dumps({"verdict": "ERROR", "error": "manifeste de version invalide"}))
        return 2
    r = evaluate(manifest, a.env, state_dir=Path(a.state_dir), pubkey=Path(a.pubkey),
                 profile=os.environ.get("PROFILE", "ultra-lite"))
    print(json.dumps(r, ensure_ascii=False))
    if r["verdict"] != "ALLOWED":
        return 1
    if a.out:
        lines = [f"{ENV_VARS[n]}={manifest['images'][n]['ref']}" for n in IMAGES]
        Path(a.out).write_text("\n".join(lines) + "\n", "utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
