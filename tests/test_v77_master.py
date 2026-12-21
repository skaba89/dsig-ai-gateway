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


def test_attempt_keeps_private_evidence(tmp_path):
    import hashlib
    import json

    live = tmp_path / "current"
    live.mkdir()
    for side in ("before", "after"):
        (live / f"production-{side}.txt").write_text("secret-fixture-862")
    attempt = tmp_path / "run-one"
    attempt.mkdir()
    gates = live / "gates.tsv"
    gates.write_text("gate\tstatus\nstatic\tPASS\nsecret-fixture-862\tPASS\n")
    args = ["python3", "-I", "scripts/v77_report.py", str(attempt), "a" * 40, "0", "0", "static"]
    subprocess.run(args, check=True)
    gates.write_text("gate\tstatus\nstatic\tFAIL\n")
    assert subprocess.run(args, capture_output=True).returncode != 0
    data = json.loads((attempt / "report.json").read_text())
    evidence = (attempt / data["matrix"][0]["evidence"]).read_bytes()
    assert hashlib.sha256(evidence).hexdigest() == data["evidence_sha256"]
    assert b"static\tPASS" in evidence
    assert all(b"secret-fixture-862" not in p.read_bytes() for p in attempt.iterdir())


def test_interrupted_attempt(tmp_path):
    import json
    from pathlib import Path

    # Execute just the supervisor with a disposable child. No host checks or Docker.
    script = Path("scripts/DSIG_FINAL99_V7_7.sh").read_text()
    supervisor = script[script.index("start=$(date") :]
    child = tmp_path / "stub.sh"
    child.write_text('kill -TERM "$PPID"\nexit 143\n')
    setup = "set -Eeuo pipefail\nattempt=$1; v7=$2; sha=abc; stage=all; out=$1\n"
    result = subprocess.run(["bash", "-c", setup + supervisor, "test", tmp_path, child], timeout=10)
    assert result.returncode == 143
    report = json.loads((tmp_path / "report.json").read_text())
    assert report["interrupted"] and report["requested_checks"] == "BLOCKED"
    assert report["production_identity"] == "BLOCKED"
