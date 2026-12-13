#!/usr/bin/env python3
"""Valide un manifeste ou un lot de manifestes. N'exécute aucun déploiement."""

from __future__ import annotations

import json
import sys
from pathlib import Path


def main() -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from dsig_industrialisation.admission import validate_stack

    if len(sys.argv) != 2:
        print("usage: dsig_admit.py manifeste.json", file=sys.stderr)
        return 2
    payload = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    manifests = payload if isinstance(payload, list) else [payload]
    report = validate_stack(manifests)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["status"] != "refused" else 1


if __name__ == "__main__":
    raise SystemExit(main())
