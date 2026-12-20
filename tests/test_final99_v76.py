import subprocess
from pathlib import Path


def test_v76_model_validation_offline(tmp_path):
    script = Path(__file__).resolve().parents[1] / "scripts" / "DSIG_FINAL99_V7_6.sh"
    subprocess.run(["bash", str(script), "--self-test"], check=True, cwd=tmp_path, timeout=15)
    assert not list(tmp_path.iterdir())
