"""Barrieres statiques : syntaxe, shellcheck, interdits d'exploitation."""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

QDIR = Path(__file__).resolve().parents[2] / "scripts" / "qualification"
SHELL = sorted(QDIR.glob("*.sh"))
ENTRY = [p for p in SHELL if p.name != "qlib.sh"]

# Commandes interdites par le cahier des charges (nettoyage global, suppression
# de volume, arret d'autres projets, contournement).
FORBIDDEN = [
    r"docker\s+(system|volume|image|container|network|builder)\s+prune",
    r"docker\s+volume\s+rm",
    r"compose[^\n]*\bdown\b",
    r"\s-v\b[^\n]*\bdown\b",
    r"docker\s+rm\s+(?!-f \"\$pgname\")",  # seul le conteneur jetable de restauration
    r"--remove-orphans",
    r"git\s+push\s+(-f|--force)",
    r"--no-verify",
    r"api\.openai|anthropic\.com|generativelanguage|api\.mistral",
]


def test_scripts_exist() -> None:
    names = {p.name for p in SHELL}
    for n in ("q01-audit.sh", "q02-models.sh", "q03-guard.sh", "q04-migrate.sh", "q04-rollback.sh",
              "q05-backup.sh", "q05-restore-test.sh", "q06-nonregression.sh", "q07-business.sh",
              "q08-report.sh"):
        assert n in names


@pytest.mark.parametrize("path", SHELL, ids=lambda p: p.name)
def test_bash_syntax(path: Path) -> None:
    subprocess.run(["bash", "-n", str(path)], check=True)


@pytest.mark.parametrize("path", ENTRY, ids=lambda p: p.name)
def test_entry_scripts_use_strict_lib(path: Path) -> None:
    text = path.read_text()
    assert text.startswith("#!/usr/bin/env bash")
    assert '. "$(dirname "$0")/qlib.sh"' in text, "qlib.sh impose set -euo pipefail"


def test_lib_is_strict() -> None:
    assert "set -euo pipefail" in (QDIR / "qlib.sh").read_text()


@pytest.mark.skipif(not shutil.which("shellcheck"), reason="shellcheck absent")
def test_shellcheck() -> None:
    subprocess.run(["shellcheck", "-x", "-S", "warning", *map(str, SHELL)], check=True, cwd=QDIR)


@pytest.mark.parametrize("path", sorted(QDIR.glob("*.sh")) + sorted(QDIR.glob("*.py")), ids=lambda p: p.name)
def test_no_forbidden_operation(path: Path) -> None:
    code = "\n".join(line for line in path.read_text().splitlines() if not line.lstrip().startswith("#"))
    for pat in FORBIDDEN:
        assert not re.search(pat, code), f"{path.name} : motif interdit {pat}"


def test_docker_actions_scoped_to_ai_project() -> None:
    """Tout `docker stop` vise des conteneurs filtres sur le label du projet IA."""
    lib = (QDIR / "qlib.sh").read_text()
    assert "label=com.docker.compose.project=$AI_PROJECT" in lib
    assert "n'appartient pas a $AI_PROJECT" in lib  # double verrou
    for p in ENTRY:
        for line in p.read_text().splitlines():
            if re.search(r"docker\s+stop", line):
                pytest.fail(f"{p.name} : docker stop direct, utiliser stop_ai_services")


def test_migration_is_read_only_by_default() -> None:
    text = (QDIR / "q04-migrate.sh").read_text()
    assert 'cmd="${1:-plan}"' in text
    assert 'confirm "Migrer' in text
    assert "mv \"$LIVE_DIR/docker-compose.yml\"" in text and "rm \"$LIVE_DIR/docker-compose.yml\"" not in text


def test_backup_refuses_plaintext() -> None:
    text = (QDIR / "q05-backup.sh").read_text()
    assert "sauvegarde refusee" in text
    assert "umask 077" in text


def test_qwen3_8b_refused_everywhere() -> None:
    assert 'qdie "qwen3:8b est desactive' in (QDIR / "q02-models.sh").read_text()
    import bench_models

    assert "qwen3:8b" in bench_models.REFUSED
