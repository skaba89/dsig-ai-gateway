"""Revue locale des commits. 0 GO, 1 NO-GO (revue comprise), 2 analyse impossible.

Depuis la racine, python dev-accelerator/review_gate.py --base origin/main --head HEAD
Ne lance ni les tests ni les scripts du candidat. La CI reste obligatoire.
"""
import argparse
import json
import re
import shutil
import subprocess
import warnings
from pathlib import PurePosixPath

import guard
from lanes import git

MANIFEST = re.compile(
    r"requirements[^/]*\.txt|pyproject\.toml|Pipfile(\.lock)?|poetry\.lock|uv\.lock|"
    r"package(-lock)?\.json|yarn\.lock|pnpm-lock\.yaml"
)


def resolve(ref):
    if ref.startswith("-") or not ref.strip():
        raise ValueError
    return git("rev-parse", "--verify", "--quiet", "--end-of-options", ref + "^{commit}")


def review(base, head):
    base, head = resolve(base), resolve(head)
    report = guard.inspect(base, head)
    blockers = report["bloquant"]
    manual = report["a_justifier"]
    changes = git(*guard.PLAIN, "diff", "--no-renames", "--name-status", f"{base}...{head}")
    for change in changes.splitlines():
        status, path = change.split("\t", 1)
        name = PurePosixPath(path).name
        if MANIFEST.fullmatch(name):
            manual.append({"motif": "dépendances à vérifier", "ou": path})
        if name in {"mcp.json", ".mcp.json", "mcp.yaml", "mcp.yml"}:
            manual.append({"motif": "configuration MCP à vérifier", "ou": path})
        if guard.WORKFLOW.match(path):
            manual.append({"motif": "permissions et déclencheurs CI à vérifier", "ou": path})
        if status != "D" and name.endswith(".py"):
            blob = f"{head}:{path}"
            if int(git("cat-file", "-s", blob)) > guard.MAX_BYTES:
                continue  # déjà bloqué par guard
            try:
                # Ne pas utiliser le fichier du worktree ni retirer son indentation.
                source = subprocess.check_output(  # noqa: S603 - Git, SHA vérifié, sans shell
                    [shutil.which("git"), "cat-file", "blob", blob], stderr=subprocess.DEVNULL
                )
                with warnings.catch_warnings():
                    warnings.simplefilter("error", SyntaxWarning)
                    compile(source, path, "exec", dont_inherit=True)
            except (SyntaxError, SyntaxWarning) as exc:
                line = getattr(exc, "lineno", 0)
                blockers.append({"motif": "syntaxe Python", "ou": f"{path}:{line}"})
    report["decision"] = "NO-GO" if blockers or manual else "GO"
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="origin/main")
    parser.add_argument("--head", default="HEAD")
    args = parser.parse_args()
    try:
        report = review(args.base, args.head)
    except (OSError, ValueError, subprocess.SubprocessError, RecursionError):
        print(json.dumps({"decision": "NO-GO", "erreur": "analyse impossible"}))
        return 2
    print(json.dumps(report, sort_keys=True))
    return int(report["decision"] != "GO")


if __name__ == "__main__":
    raise SystemExit(main())
