# Phase 8B / P01–P04 — School balance safety boundary

**Status:** implementation proposed; repository CI and live VPS tests not yet verified.

## Baseline (19 December 2026)

- Main baseline commit: `f0cd541644015e7c3e30a8e9c3f7e728d95957d4`
- VPS production commit: `79c05ff63a5992e4af270dcae8190fe3f0d5e497`
- Isolated VPS test report: `/opt/dsig-perf-demo/reports/phase8b-tests-20261219T220646Z` (10/10 local gates passed).
- GSP raw LLM benchmark: 44/50, calculation 6/10, classification 9/10, intent 9/10.
- All six raw LLM failures remain historical evidence and **must not** be relabeled as corrected merely by introducing a separate deterministic module.

## Existing reusable quality system

`app/gateway/quality/{engine,values,policy,decisions}.py` already contains Decimal monetary parsing, human-review decisions, date/currency/sum checks and provenance. The existing `/v1/quality/dossiers` route is opt-in and PostgreSQL-backed. This change does not replace those components, create new endpoints, touch the database, or change any existing contract.

## New financial safety boundary

`app/gateway/quality/school_balance.py` is a standalone function layer:

1. The authenticated and authorized GSP backend supplies verified `montant_total`, `montant_paye` and `devise` values. **Do not pass LLM-extracted values as authority.**
2. `calculate_school_balance` uses existing strict currency and Decimal parsers. It returns explicit `montant_restant` and `trop_percu` as decimal strings; the latter does not authorize an automatic refund.
3. `check_school_balance` compares a model-reported amount with the deterministic value and rejects wrong, ambiguous or different-currency results. Its `accepted` flag is **not** an authorization token or business approval.
4. Production callers must separately enforce authenticated tenant, student, invoice and payment visibility, fetch authoritative transactions, and audit decisions. No generic user-provided data should be trusted to assert payment or issue receipts.
5. The module does not change the default chat route; it must be integrated and E2E-qualified in GSP before considering financial use production-ready.

## Test evidence and limitations

`tests/unit/test_school_balance.py` covers the ten original financial benchmark totals, zero balance, excess payment, GNF/XOF/EUR/USD, invalid precision, ambiguous amounts, wrong model results and mismatched currencies.

- **New unit tests:** not executed in this conversation. GitHub CI must prove their result.
- **Real Ollama 50 reference + 50 holdout:** not executed on this branch.
- **PostgreSQL / Valkey real integration:** not executed on this branch.
- **GSP backend authorization / tenancy / offline:** not integrated or tested.
- **No VPS deployments or model quota modifications** performed.

## Follow-up gates

- Run repository CI and VPS candidate tests, and fix discovered failures without bypassing checks.
- Define a verified GSP backend adapter and tenant-scoped financial data contract.
- Implement GSP document and intent routing with uncertainty handling in a separate PR.
- Replay original 50/50 and new holdout 50 in hybrid mode; track raw model versus deterministic-system results separately.
- Production and Enterprise verdict: **NO-GO** pending integration and operational qualification.
