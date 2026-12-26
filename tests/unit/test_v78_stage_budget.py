from pathlib import Path
from types import SimpleNamespace

import pytest


def test_strict_stage_has_one_monotonic_cutoff(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts" / "qualification"))
    import v7_multimodel as bench

    clock = [50.0]
    monkeypatch.setattr(bench, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.delenv("V77_STRICT", raising=False)
    assert bench.stage_deadline() is None
    monkeypatch.setenv("V77_STRICT", "1")
    monkeypatch.setenv("V77_STAGE_SECONDS", "45")
    end = bench.stage_deadline()
    assert end == 95.0
    for instant in (51, 65, 94):
        clock[0] = instant
        bench.check_budget(end)
    clock[0] = 95
    with pytest.raises(bench.SafetyStop, match="budget_exhausted"):
        bench.check_budget(end)
    for invalid in ("0", "-1", "7141", "invalid"):
        monkeypatch.setenv("V77_STAGE_SECONDS", invalid)
        with pytest.raises((bench.Refused, ValueError)):
            bench.stage_deadline()
