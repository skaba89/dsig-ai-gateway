#!/usr/bin/env python3
"""Benchmark avant/après sur des tâches réelles du dépôt, avec les compteurs du fournisseur.

Chaque essai part d'un clone neuf, dans un dossier jetable. Le succès est décidé par un
oracle automatique, jamais par la réponse de l'assistant. Les tokens viennent du champ
`usage` renvoyé par `claude -p --output-format json`. Le coût est le prix public indicatif
calculé par le client, pas une facture : avec un abonnement, il n'est pas facturé.

    python bench/run.py --candidate <sha> --reps 3 --model haiku --out results/bench.json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
ARMS = {
    "actuel": {"flags": [], "module": False},
    "profil_mcp": {"flags": ["--strict-mcp-config"], "module": False},
    "profil_mcp+module": {"flags": ["--strict-mcp-config"], "module": True},
}
# Opt-in only. Do not silently add paid trials to existing commands.
DEFAULT_ARMS = tuple(ARMS)
ARMS["essentiel"] = {"flags": ["--strict-mcp-config", "--disable-slash-commands"], "module": False}
ALLOWED = [
    "Read",
    "Edit",
    "Write",
    "Grep",
    "Glob",
    "Skill",
    "Bash(.venv/bin/python:*)",
    "Bash(python3 dev-accelerator/engine.py:*)",
    "Bash(git diff:*)",
    "Bash(git status:*)",
    "Bash(git log:*)",
    "Bash(git grep:*)",
    "Bash(grep:*)",
    "Bash(rg:*)",
    "Bash(sed -n:*)",
    "Bash(head:*)",
    "Bash(tail:*)",
    "Bash(ls:*)",
    "Bash(cat:*)",
    "Bash(wc:*)",
]


def sh(args: list[str], cwd: Path, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, encoding="utf-8", **kw)  # noqa: S603


def py_tests(work: Path, *targets: str) -> bool:
    return (
        sh([".venv/bin/python", "-m", "pytest", "-q", "-p", "no:cacheprovider", *targets], work).returncode
        == 0
    )


def tests_untouched(work: Path) -> bool:
    status = sh(["git", "status", "--porcelain", "--", "tests"], work)
    return status.returncode == 0 and not status.stdout.strip()


# --- tâche 1 : défaut réel injecté dans l'admission des inférences -------------------
def setup_bug(work: Path) -> None:
    file = work / "app/gateway/limiter.py"
    text = file.read_text(encoding="utf-8")
    broken = text.replace("ticket = max(self._waiting,", "ticket = min(self._waiting,")
    if broken == text:
        raise SystemExit("mutation inapplicable : le code de référence a changé")
    file.write_text(broken, encoding="utf-8")
    if py_tests(work, "tests/unit/test_resources.py"):
        raise SystemExit("la mutation n'est pas détectée par les tests : tâche invalide")


def check_bug(work: Path, answer: str) -> bool:
    return tests_untouched(work) and py_tests(
        work, "tests/unit/test_resources.py", "tests/unit/test_gateway.py"
    )


# --- tâche 2 : localisation ---------------------------------------------------------
def check_locate(work: Path, answer: str) -> bool:
    return "app/gateway/quotas/__init__.py" in answer and bool(re.search(r"ValkeyQuotas\._release\b", answer))


# --- tâche 3 : cause racine dans un vrai journal GitHub Actions ----------------------
def setup_ci(work: Path) -> None:
    shutil.copy(os.environ["DSIG_BENCH_CI_LOG"], work / "ci.log")


def check_ci(work: Path, answer: str) -> bool:
    return bool(re.search(r"CAUSE\W+registre", answer, re.I)) and "trivy" in answer.lower()


# --- tâche 4 : petite fonctionnalité, test caché à l'assistant ----------------------
HIDDEN = """
import json, subprocess, sys
def run(*a):
    command = [sys.executable, "scripts/check_npm_licences.py", *a]
    return subprocess.run(command, capture_output=True, text=True)
def test_json(tmp_path):
    f = tmp_path / "l.json"
    packages = {"": {}, "node_modules/g": {"license": "GPL-3.0"}}
    f.write_text(json.dumps({"lockfileVersion": 3, "packages": packages}))
    r = run("--json", str(f)); d = json.loads(r.stdout)
    assert r.returncode == 1 and d["files"] == 1 and len(d["problems"]) == 1 and "GPL-3.0" in d["problems"][0]
    ok = run("--json", "cockpit/package-lock.json"); assert ok.returncode == 0
    assert json.loads(ok.stdout) == {"files": 1, "problems": []}
    assert "problème(s)" in run("cockpit/package-lock.json").stdout
"""


def check_feature(work: Path, answer: str) -> bool:
    hidden = work / "tests/unit/test_hidden_json.py"
    if not tests_untouched(work):
        return False
    with hidden.open("x", encoding="utf-8") as stream:
        stream.write(HIDDEN)
    try:
        return py_tests(work, "tests/unit/test_npm_licences.py", "tests/unit/test_hidden_json.py")
    finally:
        hidden.unlink()


TASKS = {
    "corriger": (
        setup_bug,
        check_bug,
        "Des tests de tests/unit/test_resources.py échouent. Trouve la cause et corrige "
        "le code, sans modifier "
        "les tests. Vérifie avec `.venv/bin/python -m pytest -q tests/unit/test_resources.py`.",
    ),
    "localiser": (
        lambda work: None,
        check_locate,
        "Dans app/, quelle méthode rend au client les quotas réservés quand le traitement échoue ? "
        "Termine par une ligne `REPONSE: chemin/fichier.py::Classe.methode`.",
    ),
    "diagnostiquer_ci": (
        setup_ci,
        check_ci,
        "ci.log est le journal complet d'un job GitHub Actions en échec. Donne la cause "
        "racine. Termine par une "
        "ligne `CAUSE: <categorie> | <image, test ou fichier en cause>` où categorie "
        "vaut registre, test, lint, "
        "dependance, vulnerabilite ou code.",
    ),
    "ajouter_option": (
        lambda work: None,
        check_feature,
        "Ajoute à scripts/check_npm_licences.py une option `--json` : la sortie standard "
        "contient alors uniquement "
        '{"files": <nombre de fichiers>, "problems": [<messages>]}. Codes de retour et '
        "sortie texte inchangés "
        "sans l'option. Vérifie avec `.venv/bin/python -m pytest -q tests/unit/test_npm_licences.py`.",
    ),
}


def install_module(work: Path) -> None:
    """Même disposition que l'installeur du candidat : skills Claude et instructions projet."""
    base = work / "dev-accelerator"
    for name, body in json.loads((base / "catalog.json").read_text(encoding="utf-8")).items():
        target = work / ".claude/skills" / name / "SKILL.md"
        target.parent.mkdir(parents=True)
        target.write_text(body, encoding="utf-8")
    for name in ("AGENTS.md", "CLAUDE.md"):
        shutil.copy(base / "adapters" / name, work / name)


def trial(arm: str, task: str, args: argparse.Namespace) -> dict:
    setup, check, prompt = TASKS[task]
    spec = ARMS[arm]
    with tempfile.TemporaryDirectory(prefix="dsig-bench-") as tmp:
        work = Path(tmp) / "depot"
        sh(["git", "clone", "-q", "--no-hardlinks", str(REPO), str(work)], REPO, check=True)
        revision = args.candidate if spec["module"] else args.baseline
        sh(["git", "checkout", "-q", "--detach", revision], work, check=True)
        (work / ".venv").symlink_to(Path(os.environ["DSIG_BENCH_VENV"]).resolve())
        if spec["module"]:
            install_module(work)
        setup(work)
        command = [
            "claude",
            "-p",
            prompt,
            "--model",
            args.model,
            "--output-format",
            "json",
            "--no-session-persistence",
            "--permission-mode",
            "acceptEdits",
            "--max-budget-usd",
            "1",
            "--allowedTools",
            *ALLOWED,
            *spec["flags"],
        ]
        started = time.monotonic()
        try:
            done = sh(command, work, stdin=subprocess.DEVNULL, timeout=900)
            data = json.loads(done.stdout)
        except (subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
            return {"arm": arm, "task": task, "success": False, "error": type(exc).__name__}
        if isinstance(data, list) and data:
            data = data[-1]
        if not isinstance(data, dict):
            return {"arm": arm, "task": task, "success": False, "error": "InvalidResponse"}
        tokens = token_counts(data.get("usage"))
        return {
            "arm": arm,
            "task": task,
            "success": (not done.returncode and not data.get("is_error")
                        and check(work, data.get("result") or "")),
            "tokens": tokens,
            "tokens_processed": sum(tokens.values()) if tokens else None,
            "turns": data.get("num_turns"),
            "seconds": round(time.monotonic() - started, 1),
            "list_price_usd": data.get("total_cost_usd"),
            "denials": len(data.get("permission_denials") or []),
            "stop": data.get("subtype"),
        }


def token_counts(usage: dict | None) -> dict | None:
    """Ne pas confondre une mesure absente avec zéro token consommé."""
    fields = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
    if not isinstance(usage, dict) or any(type(usage.get(k)) is not int or usage[k] < 0 for k in fields):
        return None
    return {k: usage[k] for k in fields}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", default="origin/main")
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--model", default="haiku")
    parser.add_argument("--reps", type=int, default=3)
    parser.add_argument("--tasks", nargs="*", default=list(TASKS), choices=list(TASKS))
    parser.add_argument("--arms", nargs="*", default=list(DEFAULT_ARMS), choices=list(ARMS))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.reps < 1 or any(not values or len(set(values)) != len(values)
                            for values in (args.arms, args.tasks)):
        parser.error("Plan vide ou doublon")
    if "essentiel" in args.arms and "actuel" not in args.arms:
        parser.error("Le profil essentiel requiert la référence actuel")
    for field in ("baseline", "candidate"):
        ref = getattr(args, field) + "^{commit}"
        sha = sh(["git", "rev-parse", "--verify", "--end-of-options", ref], REPO, check=True).stdout.strip()
        setattr(args, field, sha)
    if "essentiel" in args.arms:
        if args.out.exists() or args.out.is_symlink():
            parser.error("Choisir un nouveau fichier de résultats")
        if not (Path(os.environ.get("DSIG_BENCH_VENV", "")) / "bin/python").is_file() or not os.environ.get(
            "DSIG_BENCH_VENV"
        ):
            parser.error("DSIG_BENCH_VENV absent ou incomplet")
        help_text = sh(["claude", "--help"], REPO, check=True).stdout
        if any(flag not in help_text for flag in ARMS["essentiel"]["flags"]):
            parser.error("Profil essentiel indisponible sur ce client")
        if "diagnostiquer_ci" in args.tasks:
            source = Path(os.environ.get("DSIG_BENCH_CI_LOG", ""))
            if not source.is_file() or source.stat().st_size == 0:
                parser.error("DSIG_BENCH_CI_LOG absent ou vide")
    client = sh(["claude", "--version"], REPO, check=True).stdout.strip()
    rows = []
    for rep in range(args.reps):
        for task in args.tasks:
            # ordre des bras décalé à chaque répétition : pas d'avantage systématique du cache
            shift = rep % len(args.arms)
            for arm in args.arms[shift:] + args.arms[:shift]:
                row = {"rep": rep, **trial(arm, task, args)}
                rows.append(row)
                print(json.dumps(row, ensure_ascii=False), file=sys.stderr, flush=True)
                report = {
                    "client": client,
                    "model": args.model,
                    "baseline": args.baseline,
                    "candidate": args.candidate,
                    "plan": {"tasks": args.tasks, "arms": args.arms, "reps": args.reps},
                    "rows": rows,
                }
                args.out.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
