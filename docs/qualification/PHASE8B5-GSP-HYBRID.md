# Phase 8B.5 — GSP candidate integration

This read-only in-process adapter composes the existing school intent and balance
quality controls. It is intentionally opt-in and not installed on a live route.

## GSP caller contract

Import `gateway.quality.gsp_hybrid.route_school_request`. Construct a
`SchoolPrincipal(tenant_id, subject_id)` from your verified session, never from
request text or an unverified payload. Pass independently scoped tenant and pupil
identifiers. The trusted backend implements:

- `authorize(principal, tenant_id, student_id, capability) -> bool`: explicit
  authorization for this subject, target pupil and capability. For production
  the decision and data read must share a consistent, tenant-scoped transaction.
- `get_balance(tenant_id, student_id) -> SchoolLedger`: authoritative ledger
  values and their tenant/pupil identifiers. A different scope or invalid monetary
  values is blocked. No model or request text supplies those amounts.

The caller consumes statuses:

| Status | Behaviour |
|---|---|
| balance | Return the authorized deterministic balance, never the model amount. |
| route | Pass routing metadata to the appropriate authenticated service. Recheck authorization there before actions. |
| clarify | Ask for clarification; no backend data read and no LLM authorization fallback. |
| denied | Return generic denial, with no business data. |
| blocked | Return a generic service/data failure, with no business data. |

If a model-reported amount is provided, only its verification code is returned;
the model cannot change the result. A "route" result cannot issue a receipt,
generate a document, record an absence, register a pupil or authorize a refund.

## Candidate checks

```bash
ruff check app/gateway/quality/gsp_hybrid.py app/gateway/quality/school_balance.py tests/unit/test_gsp_hybrid.py
python -m pytest -q tests/unit/test_gsp_hybrid.py tests/unit/test_school_balance.py tests/unit/test_gsp_intents.py
```

The test backend is synthetic and deliberately simulates authorization failures,
cross-tenant and cross-pupil data, invalid ledgers and model mistakes. These
tests do not establish the real GSP application's authorization or transaction
semantics. The 18 adapter unit tests passed in a local minimal Python 3.12
workspace with the quality helpers from main at
`0350e9bd1e260430d89d51dbedc332c5b01f4136` and the canonical minor-unit fix;
this did not execute project-wide
Pytest/Ruff or the real service. Full repository CI must still establish those
results. No endpoint, production configuration, data, credentials, Docker
service or model is changed here. A real GSP backend bridge, authenticated E2E,
real Ollama replay and load qualification remain explicit release gates.

The Phase 8B.6 deterministic replay found EUR/USD zero values were formatted
as `0` rather than the documented currency-specific `0.00` whenever the
balance or credit was floored at zero. The shared helper now floors using a
zero quantized to the currency scale. New regression subtests cover partial,
full and excess payments in both currencies. Arithmetic is unchanged;
zero formatting now consistently implements the documented representation.
