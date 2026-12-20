import pytest
from gateway.resources import EngineMemoryProbe
from gateway.router.qualified import LinuxResourceProbe


@pytest.mark.parametrize("mask,expected", [("3", 1000), ("0-1,4", 2000), ("1-0", None),
                                           ("0-1,1", None), ("", None), ("bad", None)])
def test_effective_engine_cpus(tmp_path, monkeypatch, mask, expected):
    group = tmp_path / "ollama"
    group.mkdir()
    for folder in (tmp_path, group):
        (folder / "cpu.max").write_text("200000 100000")
        (folder / "memory.max").write_text(str(4 * 1024**3))
        (folder / "memory.current").write_text(str(512 * 1024**2))
    (group / "cpuset.cpus.effective").write_text(mask)
    monkeypatch.setattr("gateway.router.qualified.host_headroom_mib", lambda: 10_000)
    probe = LinuxResourceProbe(EngineMemoryProbe(tmp_path, group.relative_to(tmp_path)), "a" * 64)
    snapshot = probe()
    if expected is None:
        assert snapshot is None
    else:
        assert snapshot is not None and snapshot.engine_cpu_limit_mcores == expected
