#!/usr/bin/env python3
"""Regenere docs/openapi.json depuis le code (la CI verifie qu'il est a jour)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from gateway.config import Settings  # noqa: E402
from gateway.main import create_app  # noqa: E402

spec = create_app(Settings(expose_openapi=True)).openapi()
out = ROOT / "docs" / "openapi.json"
out.write_text(json.dumps(spec, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
print(f"{out.relative_to(ROOT)}: {len(spec['paths'])} chemins")
