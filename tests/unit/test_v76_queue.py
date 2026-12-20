from types import SimpleNamespace

import pytest
from gateway.limiter import InferenceLimiter, Rejected


@pytest.mark.asyncio
async def test_rotation_retains_only_live_rate_windows(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr("gateway.limiter.time", SimpleNamespace(monotonic=lambda: clock[0]))
    limiter = InferenceLimiter(2, 1, 1)
    for i in range(100):
        clock[0] = float(i)
        async with limiter.slot(str(i)):
            pass
    assert list(limiter._last) == ["98", "99"]
    with pytest.raises(Rejected, match="rate_limited"):
        async with limiter.slot("98"):
            pytest.fail()
    clock[0] += 1
    async with limiter.slot("98"):
        assert list(limiter._last) == ["99", "98"]
    disabled = InferenceLimiter(0, 1, 1)
    async with disabled.slot("x"):
        assert not disabled._last
