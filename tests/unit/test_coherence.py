"""Une seule valeur par défaut pour le modèle : code, Compose, scripts, registre et README (G03)."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from gateway.config import Settings

ROOT = Path(__file__).resolve().parents[2]
DEFAULT = Settings.model


def read(name: str) -> str:
    return (ROOT / name).read_text("utf-8")


def test_default_model_is_the_same_everywhere():
    registry = json.loads(read("app/gateway/router/models.json"))["models"]
    found = {
        "compose.yaml": re.search(r"AI_MODEL: \$\{AI_MODEL:-([^}]+)\}", read("compose.yaml"))[1],
        "compose.yaml (liste)": re.search(r"AI_ALLOWED_MODELS:-([^}]+)\}", read("compose.yaml"))[1],
        "scripts/lib.sh": re.search(r"AI_MODEL:-([^}]+)\}", read("scripts/lib.sh"))[1],
        "README.md": re.search(r"modèle par défaut est `([^`]+)`", read("README.md"))[1],
        "README.md (profil)": re.search(r"\| Ultra-Lite \|.*ollama \(`([^`]+)`\)", read("README.md"))[1],
        **{f"registre {task}": next(m["name"] for m in registry if task in m["default_for"])
           for task in ("chat", "rag_answer")},
    }
    assert found == dict.fromkeys(found, DEFAULT)
    assert Settings.allowed_models == (DEFAULT,)


def test_engine_prompt_cache_is_bounded_wherever_the_engine_is_qualified():
    """Sans ce réglage, Ollama grossit à chaque requête différente jusqu'à être tué (mesuré en G04)."""
    assert "LLAMA_ARG_CACHE_RAM: '256'" in read("compose.yaml")
    for name in (".github/workflows/rag-eval.yml", ".github/workflows/model-bench.yml",
                 "scripts/pilots/d08-scolaire-http.sh"):
        assert "LLAMA_ARG_CACHE_RAM=256" in read(name), name


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="bash Linux requis")
def test_fresh_bootstrap_does_not_pin_another_model(tmp_path):
    shutil.copytree(ROOT / "scripts", tmp_path / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
    run = subprocess.run(
        ["bash", "-c", "bash scripts/01-bootstrap.sh >/dev/null && . scripts/lib.sh && echo $AI_MODEL"],
        cwd=tmp_path, env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr
    assert run.stdout.strip() == DEFAULT
    assert "qwen3" not in (tmp_path / ".env").read_text("utf-8")
