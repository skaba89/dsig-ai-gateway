import subprocess
import time

from scripts.v77_report import STAGES, summarize


def test_master():
    for args, ok in [
        (["--self-test"], True),
        (["--audit"], True),
        (["--run", "bad"], False),
        (["--run", "a" * 40, "deploy"], False),
    ]:
        assert (subprocess.run(["bash", "scripts/DSIG_FINAL99_V7_7.sh", *args]).returncode == 0) == ok


def test_fresh(tmp_path):
    for side in ("before", "after"):
        (tmp_path / f"production-{side}.txt").write_text("same")
    gates = tmp_path / "gates.tsv"
    gates.write_text("gate\tstatus\n" + "".join(f"{n}\tPASS\n" for n in STAGES))

    def check(start=0, rc=0):
        result = summarize(tmp_path, start, rc, "all")
        assert result["cap85"] == "NO-GO"
        return result["requested_checks"]

    assert check() == "PASS"
    assert check(time.time_ns() + 1000000) == "BLOCKED"
    assert check(rc=1) == "BLOCKED"
    gates.write_text(gates.read_text().replace("PASS", "REUSED_PASS"))
    assert check() == "BLOCKED"
    (tmp_path / "production-after.txt").write_text("different")
    assert summarize(tmp_path, 0, 0, "all")["production_identity"] == "BLOCKED"


def test_restore_refuses_unrelated_project():
    result = subprocess.run(
        ["bash", "scripts/v77_restore.sh", "a" * 64, "dsig-ai-gateway", "sha256:" + "b" * 64]
    )
    assert result.returncode != 0
