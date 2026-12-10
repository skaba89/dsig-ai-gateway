"""Tests de la qualification independante (scripts/qualification).

Aucun de ces tests ne touche Docker, Ollama ou le VPS : les mesures reelles
sont produites par les scripts sur le serveur, jamais simulees ici.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
QDIR = ROOT / "scripts" / "qualification"
sys.path.insert(0, str(QDIR))
