# HTTP admission — qualification candidate

The Uvicorn HTTP connection/task limit is increased from 8 to 64. This is
not an inference concurrency increase: existing per-tenant quotas, bounded
inference admission, circuit breaker and timeouts remain unchanged.

Evidence reported by the VPS operator (V6, not a CI result for this SHA):
G21 passed three independent 60-second steady-state runs, with no unexpected
503 in steady state; the simulated engine peaked at one simultaneous inference.
The test exercised TCP, a simulated engine and real Valkey. The V6 HTTP
benchmark ran 19/19 samples with the actual GSP model. These results are
supporting evidence, not proof on a new commit or larger capacity.

Acceptance for this revision: existing full integration gate including G21,
image scan, non-root/read-only smoke, and isolated VPS performance with
resource limits, CPU and memory reserve. No change to production or rollout.
