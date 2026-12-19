# GSP model benchmark — historical raw LLM baseline

Source: VPS `/opt/dsig-perf-demo/reports/gsp-qualification-20261219T215253Z/summary.json` (user-supplied 2026-12-19 result).

| Category | Passed / executed |
|---|---:|
| Financial calculation | 6 / 10 |
| Classification | 9 / 10 |
| Extraction | 10 / 10 |
| Intention | 9 / 10 |
| Currency | 10 / 10 |
| **Total** | **44 / 50 (88%)** |

Median 3.4435 s, P95 4.757 s, max 13.263 s, 0 timeouts. Model `gsp-qwen3:1.7b`, isolated demo 2 CPU for the run.

Failures observed: GSP-001 remaining 550000 vs output 1500000; GSP-002 750000 vs 2000000; GSP-004 0 vs 500000; GSP-007 400000 vs 1250000; GSP-015 DOCUMENT vs RESULTATS; GSP-037 DEMANDER_RECU vs CONSULTER_SOLDE.

Original expected answers are immutable. New helper implementations in PR #135/#136 are NOT proof of a new 50/50 score. Original 50 replay and 50 independent holdout: **NOT EXECUTED** for the Phase 8B candidate.
