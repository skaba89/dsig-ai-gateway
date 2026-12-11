#!/usr/bin/env python3
"""Plan de construction d'image. Ne publie rien."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    sys.path.insert(0, str(ROOT / "src"))
    from dsig_industrialisation.supply_chain import plan_image_build

    dockerfile = ROOT / "templates" / "docker" / "Dockerfile.api"
    print(json.dumps(plan_image_build(dockerfile, publish=False), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
