import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "qualification"))
import v7_multimodel as bench  # noqa: E402


def test_load_plan(monkeypatch):
    monkeypatch.delenv("V77_STRICT", raising=False)
    assert bench.levels(2) == (1, 2)
    for n in (4, 8):
        with pytest.raises(bench.Refused):
            bench.levels(n)
    monkeypatch.setenv("V77_STRICT", "1")
    assert bench.levels(4) == (1, 2, 4)
    assert bench.levels(8) == (1, 2, 4, 8)
    with pytest.raises(bench.Refused):
        bench.levels(16)


@pytest.mark.parametrize("risk", ["oom", "peak", "ram", "cpu", "swap", "disk"])
def test_stop(monkeypatch, risk, tmp_path):
    metrics = dict(oom=0, oom_kill=0, peak_memory_bytes=89)
    monkeypatch.setattr(bench, "resource_data", lambda _: metrics)
    monkeypatch.setattr(bench, "mem_available", lambda: 12 * bench.GIB)
    monkeypatch.setattr(bench.os, "getloadavg", lambda: (1, 1, 1))
    monkeypatch.setattr(bench, "counters", lambda _: {"pswpout": 1})
    monkeypatch.setattr(bench.shutil, "disk_usage", lambda _: SimpleNamespace(free=20 * bench.GIB))
    bench.load_guard(tmp_path, 100, 1)
    if risk == "oom":
        metrics["oom"] = 1
    elif risk == "peak":
        metrics["peak_memory_bytes"] = 90
    elif risk == "ram":
        monkeypatch.setattr(bench, "mem_available", lambda: 0)
    elif risk == "cpu":
        monkeypatch.setattr(bench.os, "getloadavg", lambda: (7, 7, 7))
    elif risk == "swap":
        monkeypatch.setattr(bench, "counters", lambda _: {"pswpout": 2})
    else:
        monkeypatch.setattr(bench.shutil, "disk_usage", lambda _: SimpleNamespace(free=0))
    with pytest.raises(bench.SafetyStop):
        bench.load_guard(tmp_path, 100, 1)
