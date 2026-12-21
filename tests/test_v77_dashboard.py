import json
import re
from pathlib import Path

from gateway.metrics import Metrics

DASHBOARD = Path(__file__).parents[1] / "docs/qualification/v77-grafana.json"


def test_candidate_metrics_and_privacy():
    dashboard = json.loads(DASHBOARD.read_text())
    metrics = Metrics()
    for metric in (metrics.inference_latency, metrics.stream_ttft, metrics.stream_load, metrics.stream_speed):
        metric.labels("demo").observe(1)
    metrics.tokens.labels("private", "completion").inc()
    metrics.breaker_open.labels("demo").set(0)
    metrics.queue_depth.labels("pending").set(1)
    metrics.inference.labels("demo", "timeout").inc()
    names = {s.name for family in metrics.registry.collect() for s in family.samples}
    assert len({panel["id"] for panel in dashboard["panels"]}) == 12
    expressions = []
    for panel in dashboard["panels"]:
        assert panel["datasource"] == {"type": "prometheus", "uid": "${DS_PROMETHEUS}"}
        for target in panel["targets"]:
            assert target["datasource"] == panel["datasource"]
            expr = target["expr"]
            expressions.append(expr)
            assert "job=" in expr
            assert not re.search("tenant|principal|secret|prompt|https?://", json.dumps(target), re.I)
            for name in re.findall(r"dsig_\w+", expr):
                assert name in names
            if "dsig_tokens_total" in expr:
                assert expr == 'sum(rate(dsig_tokens_total{job="dsig-gateway",direction="completion"}[5m]))'
    assert len(set(expressions)) == 23
    for q in (50, 95, 99):
        assert sum(f"histogram_quantile(0.{q}," in e for e in expressions) == 5
