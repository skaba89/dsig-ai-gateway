"""Offline negative checks. No Docker socket or database is used."""

import subprocess
from pathlib import Path

import pytest

SCRIPT = Path("scripts/v77_restore.sh")
GOOD = "77|[1,0,0]\n78|[0,1,0]\nt\n78"


@pytest.mark.parametrize(
    ("response", "rc", "accepted"),
    [
        (GOOD, 0, True),
        (GOOD, 1, False),
        (GOOD.replace("t", "f"), 0, False),
        (GOOD.replace("t\n", ""), 0, False),
        (GOOD.replace("1,0,0", "0,0,1"), 0, False),
        (GOOD[:-2] + "77", 0, False),
        (GOOD + "\n79|[0,0,1]", 0, False),
    ],
)
def test_recovery_probe(response, rc, accepted):
    script = SCRIPT.read_text()
    verify = script[script.index("verify_recovery()") : script.index("finish=$(clock_ms)")]
    stub = """set -eu
target=fixture
engine() { cat >/dev/null; printf '%s\\n' "$REPLY"; return "$STATUS"; }
"""
    run = subprocess.run(["bash", "-c", stub + verify], env={"REPLY": response, "STATUS": str(rc)})
    assert (run.returncode == 0) is accepted
