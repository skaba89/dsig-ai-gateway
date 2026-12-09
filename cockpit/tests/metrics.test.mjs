import assert from "node:assert/strict";
import test from "node:test";
import { summarizeMetrics } from "../dist-server/server/metrics.js";

test("les quantiles agrègent les routes et signalent les valeurs hors borne", () => {
  const result = summarizeMetrics(`
dsig_http_request_seconds_bucket{le="0.05",route="/v1/chat"} 36
dsig_http_request_seconds_bucket{le="1.0",route="/v1/chat"} 56
dsig_http_request_seconds_bucket{le="+Inf",route="/v1/chat"} 60
dsig_http_request_seconds_bucket{le="0.05",route="/readyz"} 40
dsig_http_request_seconds_bucket{le="1.0",route="/readyz"} 40
dsig_http_request_seconds_bucket{le="+Inf",route="/readyz"} 40
dsig_tokens_total{direction="completion",tenant="test"} 100
dsig_tokens_total{direction="completion",tenant="second"} 18
`);
  assert.deepEqual(result.http_latency, {
    count: 100,
    p50: { side: "atMost", seconds: 0.05 },
    p95: { side: "atMost", seconds: 1 },
    p99: { side: "over", seconds: 1 },
  });
  assert.equal(result.inference_latency, null);
  assert.equal(result.tokens_by_direction.completion, 118);
});

test("un histogramme vide, incomplet ou incohérent ne fournit pas de quantile", () => {
  for (const [first, second, total] of [[0, 0, 0], [1, 0, 0], [3, 2, 3], [3, 4, 3]]) {
    const result = summarizeMetrics(`
dsig_inference_seconds_bucket{le="0.05",model="test"} ${first}
dsig_inference_seconds_bucket{le="1.0",model="test"} ${second}
dsig_inference_seconds_bucket{le="+Inf",model="test"} ${total}
`);
    assert.equal(result.inference_latency, null);
  }
  assert.equal(summarizeMetrics('dsig_inference_seconds_bucket{le="0.05",model="test"} 3').inference_latency, null);
});
