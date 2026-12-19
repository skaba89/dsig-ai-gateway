# Phase 8B.6 — 100 synthetic GSP scenarios

## Corpus and evidence boundary

This is a **new** fixed corpus of 100 distinct authored prompts, 50 reference and 50
holdout, each with 10 cases in five categories: finance, classification, extraction,
intention, and currency. All IDs, fictional payments and documents are synthetic.
The historical 50 inputs are not present in the repository; the historical 44/50
raw LLM score remains separate, and replay of those exact 50 prompts is not executed.
The new reference set is not a reconstruction of historical prompts.
The holdout is a static public fixture, not a statistically independent production sample.

Both modes use exact expected JSON with the same keys, types and canonical amount format;
no substring or approximate numerical matches. Unexecuted rows and errors count against
100 scenarios. Per-case strategy, expected/actual, latency, splits, dataset hash and
model digest are recorded; no reported data originates from a real school.

* Raw: 100 real Ollama calls.
* Hybrid: 60 synthetic authorized adapter calls (finance, classification, intention);
  20 structured BQE currency normalizations; 20 real Ollama extraction calls
  (explicitly marked unchanged model passthrough). Finance reads a synthetic ledger
  independent of expected answers and never trusts a model result. Category/intent
  cases that route to balance use a fixed neutral synthetic ledger.
  The adapter from Phase 8B.5 is required, not mocked or silently substituted. This is
  an isolated integration qualification, not a live Gestion Scolaire Pro deployment.
* Validate: validates the corpus offline, not model or gateway quality.

## Isolated VPS procedure

Prepare a separate candidate worktree containing both 8B.5 and 8B.6. Use only a
separate Ollama instance bound to an explicit non-default loopback port, with the
existing model already available in its isolated storage. Do not bind a production
port, download models, or share live data. The harness forces sequential inference,
disables HTTP redirects/proxies, keeps a minimum 3 GiB host memory reserve and stops
after three consecutive execution errors. The caller must enforce container resource
limits and ensure this endpoint is the isolated instance; loopback validation alone
cannot attest that. No Docker or deployment operations are performed by the runner.

```bash
PYTHONPATH=app python scripts/qualification/gsp_phase8b_eval.py --mode validate
python -m unittest discover -s tests/qualification -p test_gsp_phase8b_eval.py
# Substitute the verified isolated endpoint and a fresh evidence directory.
PYTHONPATH=app python scripts/qualification/gsp_phase8b_eval.py \
  --mode raw --confirm-isolated --ollama-url http://127.0.0.1:21434 \
  --model gsp-qwen3:1.7b --out /tmp/phase8b-new-raw.json

PYTHONPATH=app python scripts/qualification/gsp_phase8b_eval.py \
  --mode hybrid --confirm-isolated --ollama-url http://127.0.0.1:21434 \
  --model gsp-qwen3:1.7b --out /tmp/phase8b-new-hybrid.json
```

Each live command returns 0 only for 100/100, otherwise non-zero. Preserve both
reports, including failures. A 100-case result is insufficient alone to authorize
deployment: original 50 replay, authenticated GSP real E2E, tenant isolation,
security, production change controls and isolated performance gates remain separate.

Current evidence: local offline corpus validation and eight unit tests; raw/hybrid
live run NOT EXECUTED in this development environment.
