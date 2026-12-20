from pathlib import Path

import pytest


def test_wall_clock_throughput_includes_wait_and_errors(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts" / "qualification"))
    from v7_multimodel import throughput

    one = dict(status="OK", completion_tokens=12, latency_s=3)
    failed = dict(status="ERROR", completion_tokens=200)
    result = throughput([one, one, failed], 4)
    assert result["successful_requests_per_s"] == 0.5
    assert result["aggregate_completion_tokens_per_s"] == 6
    assert result["successful_completion_tokens"] == 24
    assert throughput([failed], 2)["successful_requests_per_s"] == 0
    assert throughput([], 2)["successful_requests_per_s"] is None
    for invalid in [0, -1, float("nan"), float("inf")]:
        with pytest.raises(ValueError):
            throughput([one], invalid)
