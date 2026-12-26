import os
import subprocess

import pytest


@pytest.mark.parametrize("stage,setup", [
    ("all", {"V7_GSP_PROJECT": "secret-fixture"}),
    ("all", {"V7_GSP_FIXTURE": "secret-fixture"}),
    ("gsp", {}),
])
def test_gsp_incomplete_stops_before_host_or_docker_checks(stage, setup):
    env = {k: v for k, v in os.environ.items() if not k.startswith("V7_GSP_")}
    result = subprocess.run(
        ["bash", "scripts/DSIG_FINAL99_V7_7.sh", "--run", "a" * 40, stage],
        env=env | setup, capture_output=True, text=True, timeout=5,
    )
    assert result.returncode == 2
    assert "Missing isolated GSP settings" in result.stderr
    assert "V7_GSP_MODEL" in result.stderr
    assert "secret-fixture" not in result.stderr + result.stdout
