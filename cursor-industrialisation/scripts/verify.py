#!/usr/bin/env python3
"""Point d'entrée des contrôles locaux de la campagne C01–C20."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent


def main() -> int:
    sys.path.insert(0, str(ROOT / "src"))
    from dsig_industrialisation.score import evaluate

    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    summary = {
        "passed": result.wasSuccessful(),
        "ran": result.testsRun,
        "failed": len(result.failures) + len(result.errors),
    }
    report = evaluate(REPO, summary)
    evidence = ROOT / "evidence"
    evidence.mkdir(exist_ok=True)
    payload = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    (evidence / "score.json").write_text(payload, encoding="utf-8")
    print(f"SCORE {report['score']}/{report['maximum']}")
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
