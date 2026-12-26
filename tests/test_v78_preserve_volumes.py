import subprocess
from pathlib import Path
from unittest.mock import Mock, call

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def test_restore_removes_only_target_container(tmp_path):
    source = (SCRIPTS / "v77_restore.sh").read_text()
    cleanup = source[source.index("cleanup() {"):source.index("trap cleanup EXIT")]
    work = tmp_path / "work"
    work.mkdir()
    harness = """
set -eu
engine() { printf '%s\\n' "$@" >> "$log"; }
work=$1
log=$2
target=$3
""" + cleanup + "\ncleanup\n"
    target = "a" * 64
    log = tmp_path / "calls"
    subprocess.run(["bash", "-c", harness, "test", work, log, target], check=True)
    assert log.read_text().splitlines() == ["rm", "-f", target]
    assert not work.exists()


def test_multimodel_preserves_volumes_and_checks_ownership(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS / "qualification"))
    import v7_multimodel as runner

    cid = "b" * 64
    docker = Mock(return_value="foreign")
    monkeypatch.setattr(runner, "docker", docker)
    with pytest.raises(runner.Refused, match="candidate_ownership_not_verified"):
        runner.cleanup_candidate(cid, "owned")
    assert docker.call_count == 1
    assert docker.call_args.args[0] == "inspect"
    docker.reset_mock()
    docker.return_value = "owned"
    runner.cleanup_candidate(cid, "owned")
    assert docker.call_count == 2
    assert docker.call_args_list[0].args[0] == "inspect"
    assert docker.call_args_list[1] == call("rm", "-f", cid)
