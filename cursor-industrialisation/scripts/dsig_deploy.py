#!/usr/bin/env python3
"""Dry-run local. Toute cible distante est refusée."""

from __future__ import annotations

import json
import sys
from pathlib import Path


def main() -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from dsig_industrialisation.deploy import prepare

    if len(sys.argv) != 2:
        print("usage: dsig_deploy.py manifeste.json", file=sys.stderr)
        return 2
    payload = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    manifests = payload if isinstance(payload, list) else [payload]
    report = prepare(manifests, mode="dry-run", target="local")
    status = report["admission"]["status"]
    print(json.dumps({"executed": report["executed"], "status": status}))
    return 0 if status != "refused" else 1


if __name__ == "__main__":
    raise SystemExit(main())
