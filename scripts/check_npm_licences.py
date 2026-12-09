#!/usr/bin/env python3
"""Contrôle des licences npm depuis les package-lock.json (v2/v3), sans dépendance.

    python scripts/check_npm_licences.py cockpit/package-lock.json sdk/typescript/package-lock.json

Politique (docs/LICENSES.md) :
- livré au navigateur ou au client (dépendance non ``dev``) : licences permissives uniquement ;
- outil de construction (``dev``) : permissives + MPL-2.0 (copyleft par fichier, non livré, non modifié) ;
- partout : licence absente, GPL/AGPL/LGPL, SSPL, non commerciale, BUSL → refus.
Une expression SPDX « A OR B » est acceptée si l'une des branches l'est ;
« A AND B » exige les deux.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

PERMISSIVE = {"MIT", "MIT-0", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "0BSD", "BlueOak-1.0.0",
              "CC0-1.0", "Unlicense", "Python-2.0", "Zlib"}
DEV_ONLY = {"MPL-2.0"}


def accepted(expr: str, allowed: set[str]) -> bool:
    expr = expr.strip()
    while expr.startswith("(") and expr.endswith(")"):
        expr = expr[1:-1].strip()
    if re.search(r"\bOR\b", expr):
        return any(accepted(p, allowed) for p in re.split(r"\s+OR\s+", expr))
    if re.search(r"\bAND\b", expr):
        return all(accepted(p, allowed) for p in re.split(r"\s+AND\s+", expr))
    return expr in allowed


def check(lockfile: Path) -> list[str]:
    data = json.loads(lockfile.read_text("utf-8"))
    if data.get("lockfileVersion", 1) < 2:
        return [f"{lockfile}: lockfileVersion < 2 (licences absentes du fichier)"]
    problems = []
    for path, pkg in data.get("packages", {}).items():
        if not path or pkg.get("link"):
            continue  # paquet racine ou lien local
        lic = pkg.get("license")
        name = path.rsplit("node_modules/", 1)[-1]
        if not isinstance(lic, str) or not lic.strip():
            problems.append(f"{lockfile}: {name} : licence absente")
            continue
        allowed = PERMISSIVE | DEV_ONLY if pkg.get("dev") else PERMISSIVE
        if not accepted(lic, allowed):
            where = "outil de construction" if pkg.get("dev") else "LIVRÉ"
            problems.append(f"{lockfile}: {name} : {lic} refusée ({where})")
    return problems


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    problems = [p for f in argv for p in check(Path(f))]
    for p in problems:
        print(p)
    print(f"licences npm : {len(problems)} problème(s) sur {len(argv)} fichier(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
