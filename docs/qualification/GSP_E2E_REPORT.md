# FINAL99 V7.2 — GSP real-contract qualification

**Reference date:** 20 December 2026
**GSP inspected:** `skaba89/gestion-scolaire-pro`, `5fa02ef4099f0b627b865a76916783288cdf0c71` (PR #851).
**Gateway baseline:** `d7ce7d632895318cc12bcb05504a18c8217d8645`.
**Status:** implementation of a guarded synthetic HTTP qualification client and a receipt-routing bridge; **GSP production BQE integration and external E2E NOT QUALIFIED**. No real student data accessed, no service restarted, no production configuration changed, and no deployment.

## Verified repository audit

| Contract | Actual GSP implementation | Qualification boundary |
|---|---|---|
| Identity | `GET /api/v1/users/me/` returns server-derived user, roles, tenant | Separate tenant-admin JWTs, no SUPER_ADMIN and no client-decoded identity claims. |
| Student | `GET /api/v1/students/{id}/` requires students:read and resolves tenant/scope | Verify exact own student ID/tenant, deny foreign student both normally and with a forged tenant header. |
| Invoice | `GET /api/v1/payments/invoices/?student_id=...` requires payments:read and enforces tenant, family and cycle filters before pagination | Verify fixture invoice and student ownership, full bounded pagination; no foreign rows. |
| Payment | `GET /api/v1/payments/payments/?student_id=...` is payments:read and scoped | Verify payment linked to fixture invoice and registration. Verify no foreign rows. |
| Receipt | `GET /api/v1/payments/{id}/receipt/` requires payments:read plus scope checks | Verify the existing reference against the receipt response. Never issue or register a payment. |
| Assistant | `POST /api/v1/ai/chat`: JWT staff role allowlist, active standard plan, synthetic local finance simulation or DSIG provider | Send only constant synthetic prompts. Verify unauthorized/nonstaff refusals, arithmetic and refusal of unverifiable finance, synthetic injection refusal, actual general chat model and nonzero tokens, explicit outage with no external fallback. |
| Provider | `backend/app/services/groq_service.py` / `backend/app/core/config.py` | `AI_PROVIDER_MODE=dsig_only` + `DSIG_AI_SYNTHETIC_DATA=1` required. |
| Hybrid adapter | Gateway `app/gateway/quality/gsp_hybrid.py` | Qualification-only receipt authorization adapter calls the GSP read APIs; no balance ledger and no mutation API. |
| Offline-first | GSP existing deterministic rule remains local; separate test backend points at unavailable DSIG endpoint | Verify ordinary reads and synthetic local calculations without the gateway; **not** a browser offline/PWA sync test. |

The current list routes serialize database monetary amounts as `float` and do not return explicit currency. The payment list does not expose a top-level student ID; it exposes nested registration, invoice ID and payment fields. The qualification harness checks IDs/association/unchanged projections, parses numbers as Decimal from the wire, and refuses to treat these responses as exact authoritative balance claims. Parsing a float-derived API field as Decimal does **not** recover lost precision. Furthermore, HTTP GETs are separate requests, not a shared transaction. An authoritative ledger bridge requires a server-side consistent tenant-scoped transaction.

GSP's current owner-approved policy only enables DSIG for synthetic data, pending DPIA (see GSP `docs/final99/phase6/12_DSIG_AI_GATEWAY.md`). Its `AGENTS.md` and `CLAUDE.md` mandate an explicit owner-validated plan before changing authentication, tenant, finance or API contracts. No GSP code was changed in this lot.

## Executing the actual HTTP contract gate

Provide an already provisioned, disposable **synthetic** GSP qualification project, not the existing production stack. This script does not provision infrastructure, create accounts, mutate finance tables or execute migrations. Authorised staging operators must supply two independent synthetic school tenants, tenant admin accounts, each with a pupil, invoice and posted payment, and a nonstaff account. Both backends must read the same isolated fixture data; one configured to the actual candidate Gateway and one configured with unavailable DSIG. JWTs must be valid in both backends. Enable standard-or-higher active plan and AI module in both fixtures.

The isolation gate is deliberately restrictive:

- Compose project name `dsig-v7-gsp-<id>-demo`, three distinct candidate container names with that prefix, no host/shared networks, only internal bridge networks and project-labelled volumes; no host bind mount, privileged container or external peer; all project containers have RAM and CPU limits. At most 12 Gio combined memory, CPU ceilings leave two logical cores available when possible.
- Exact loopback port mappings on ports 10000–65535; no public binding, no redirects, no environment proxy. Gateway alias `gateway` on shared internal network; live backend uses `http://gateway:8000`, offline backend uses intentionally unavailable `http://127.0.0.1:9` (verify the port has no listener during fixture setup). Both use synthetic, dsig_only settings.
- Both GSP and Gateway candidate image revision labels `org.opencontainers.image.revision` match the full commits in the frozen fixture. Labels record provenance, not cryptographic source attestations; record independently verified build/image digests in the operator's release manifest.
- Snapshot project identities/image IDs/start times/restart counters before and after. On `dsig-ai-node-01`, inspect only production health/state metadata before and after and before every HTTP request; abort if changed/unhealthy. A separate supervisor should stop work immediately on global OOM, CPU reserve violation or other production issue; the harness checks available memory between requests, not a continuous CPU/OOM watcher.
- No secrets in command arguments or report. No financial endpoints that write: only allowlisted GET routes and fixed synthetic assistant prompts; the test compares hashes of invoice/payment read projections before and after.

Create a private local, synthetic fixture JSON with exactly these five top-level fields:

```json
{
  "gsp_commit": "<40 lowercase hex>",
  "gateway_commit": "<40 lowercase hex>",
  "tenant_a": {
    "tenant_id": "<uuid>",
    "user_id": "<uuid>",
    "student_id": "<uuid>",
    "invoice_id": "<uuid>",
    "payment_id": "<uuid>"
  },
  "tenant_b": {
    "tenant_id": "<different uuid>",
    "user_id": "<different uuid>",
    "student_id": "<different uuid>",
    "invoice_id": "<different uuid>",
    "payment_id": "<different uuid>"
  },
  "denied_user_id": "<different uuid>"
}
```

All UUIDs must be canonical, distinct and actually refer to fixtures in the isolated database. Do not copy production data or tokens. Enter the three already-issued synthetic JWTs locally, without echo (no shell history):

```bash
read -rsp 'Synthetic tenant A JWT: ' V7_GSP_A_TOKEN; echo
read -rsp 'Synthetic tenant B JWT: ' V7_GSP_B_TOKEN; echo
read -rsp 'Synthetic nonstaff JWT: ' V7_GSP_DENIED_TOKEN; echo
export V7_GSP_A_TOKEN V7_GSP_B_TOKEN V7_GSP_DENIED_TOKEN

PYTHONPATH="$PWD/app" python scripts/qualification/v7_gsp_e2e.py \
  --project "$V7_GSP_PROJECT" \
  --school-container "$V7_GSP_SCHOOL_CONTAINER" \
  --offline-container "$V7_GSP_OFFLINE_CONTAINER" \
  --gateway-container "$V7_GSP_GATEWAY_CONTAINER" \
  --school-url "$V7_GSP_SCHOOL_URL" \
  --offline-url "$V7_GSP_OFFLINE_URL" \
  --fixture "$V7_GSP_FIXTURE" \
  --expected-model "$V7_GSP_MODEL" \
  --output "$REPORT/GSP_E2E_REPORT.json" \
  --confirm-isolated-synthetic
unset V7_GSP_A_TOKEN V7_GSP_B_TOKEN V7_GSP_DENIED_TOKEN
```

The report is created exclusively with permissions 0600; refusal before HTTP is `NOT_EXECUTED`, failure during a run is `FAIL`, and `PASS` means the listed synthetic **HTTP contract checks only** passed. `enterprise_verdict` remains `NO-GO` even with contract PASS; the script cannot qualify production integration. Missing staging prerequisites must remain NOT_EXECUTED and must not be substituted by a successful mock suite. The operator must supply the actual approved synthetic image/fixture evidence; this lot does not claim it exists on the VPS.

## Real local checks performed

- Existing GSP deterministic business assistant suite on the inspected GSP checkout:
  `PYTHONPATH=. python -m pytest --noconftest -q tests/test_ai_business_assistant.py` (in backend): **36 passed**.
  These test existing Python business rules, not PostgreSQL/RLS, JWT, real networking or external E2E.
- Gateway qualifier tests and original hybrid adapter:
  `python -m pytest -q tests/qualification/test_v7_gsp_e2e.py tests/unit/test_gsp_hybrid.py`: **45 passed, 23 subtests**.
  Docker and HTTP transports are simulated to exercise fail-closed paths, injection, foreign scope, mutation detection, provider outage, credential/URL handling and isolation guards.
- Ruff on the two added Python files: PASS. Standalone Bandit on the new script: two LOW findings (subprocess import and invocation, fixed executable, no shell and locally validated Docker arguments); no MEDIUM/HIGH. Repository SAST/CI suite still needs to run.
- Actual isolated GSP HTTP service and PostgreSQL test, real external GSP E2E, joined tenant transaction and browser offline/PWA: **not executed** (no synthetic stack available locally).

## Next integration plan — explicit GSP owner approval required

Scope actual GSP changes only after a written plan and owner approval per the GSP repository rules:

1. Extend `backend/app/services/ai_business_assistant.py` with a read-only domain orchestration path, and create a server-side port for exact authoritative lookup (new module). Keep the existing API stable where possible. If a distinct structured API/provenance schema is needed, obtain approval for API contract and cycle classification first. No model is given any SQL ability or tenant selector.
2. Build the verified principal from authenticated server identity and tenant resolution, require `students:read` and `payments:read` for the finance path; enforce existing cycle/family constraints and explicit student/invoice/payment ownership in a common tenant-scoped transaction. Never accept IDs or tenant selectors extracted by the model as permissions.
3. Return only permitted exact `Decimal` amounts serialized in canonical minor-unit strings, explicit ISO currency, ISO date, record identifiers and server-derived provenance. Reject missing/ambiguous currency, mismatched student/payment/invoice, missing data or unauthorized scope. Model extraction is untrusted until BQE validation. Never modify a payment based on a model/extraction, even when VERIFIED.
4. Retain the local deterministic path and explicit outage status; preserve offline-first and avoid persistence of student identifiers/medical or payment data in assistant logs, browser storage or external prompt. Run DPIA and obtain owner approval before any non-synthetic processing.
5. Tests before/after: 401, role refusal, forged tenant header, cross-tenant student/invoice/payment, parent/cycle constraints, rollback in the event of provider failure, exact minor units, ambiguity/abstention, prompt injection, concurrent ledger read, no payment writes, real restricted PostgreSQL RLS and browser offline. Gateway synthetic qualifier is the first real HTTP gate, not a substitute for these tests.
6. Rollback: candidate change only in a dedicated GSP feature branch; disable integration behind existing approved configuration/fail closed. Existing local assistant, routes and finance registration remain unchanged. No deployment, data migration, dependency change or production configuration change in this proposal.

## Provisional interfaces for other DSIG apps

For Kora Finance, MakitiPlus and MineFleet, reuse the same **read-only, tenant-scoped** evidence contract: verified server principal, application capability, entity reference, source record/version/field and exact value types; REVIEW_REQUIRED/CLARIFY/REJECTED if any ambiguity or failed authorization. Kora scopes invoice, transaction and payment; MakitiPlus scopes sales receipts/item and payment; MineFleet scopes fleet/work order/expense. Any state mutation requires its own existing application authorization, validation and explicit business workflow. No integration with any of these repositories is claimed, and their production remains untouched.
