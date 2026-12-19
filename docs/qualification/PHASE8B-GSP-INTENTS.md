# Phase 8B / P05–P07 — GSP classification and intent safety

**Status:** proposed code. GitHub CI not verified at authoring time.

## Historical benchmark failures addressed by explicit vocabulary

- GSP-015 `Je veux un certificat scolaire.`: category `DOCUMENT`, not `RESULTATS`.
- GSP-037 `Je veux la preuve de mon versement.`: category `PAIEMENT`, intent `DEMANDER_RECU`, not `CONSULTER_SOLDE`.

This is a deterministic, conservative **candidate routing helper**, not an update to the original Qwen3 model. Baseline model scores stay 44/50 until rerun.

`app/gateway/quality/gsp_intents.py` normalizes accented text, matches bounded explicit phrases, returns `clarify` for conflicting, negated or unknown requests, and does not issue receipts, read student data, authenticate users, or perform actions.

The result must be consumed by an **authenticated** school application which enforces student/invoice/tenant authorization. Do not treat intent classification as proof of entitlement, confidence in an LLM or automatic approval. Multi-intent requests must be explicitly resolved; a language-model fallback requires separate authorization and output validation.

Run:

```bash
python -m pytest -q tests/unit/test_gsp_intents.py
ruff check app/gateway/quality/gsp_intents.py tests/unit/test_gsp_intents.py
```

These unit tests are synthetic and do not test real Ollama or the GSP application. Final GO requires integrated tests, 50 original + 50 independent holdout cases, tenant isolation, and load tests.
