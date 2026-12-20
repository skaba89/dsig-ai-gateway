from pathlib import Path


def test_sample_denominators(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts" / "qualification"))
    from v7_multimodel import summarize_group

    assert summarize_group("warm", 2, 4, [])["error_rate_attempted"] is None
    good = dict(status="OK", latency_s=2, ttft_s=1, tokens_per_s=4, load_s=0)
    result = summarize_group("warm", 2, 4, [good, {"status": "ERROR"}])
    assert result["errors"] == 1
    assert result["not_executed"] == 2
    assert result["error_rate_attempted"] == 0.5
    assert result["ttft_s"]["p99"] == 1
