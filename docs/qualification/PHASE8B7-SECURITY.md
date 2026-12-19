# Phase 8B.7 — GSP tenant security qualification

**Status: pending execution on disposable PostgreSQL + Valkey and formal review.** This is a new security regression suite, not a production attestation.

## Scope

All data are synthetic. Two independent school tenants use the same `gestion-scolaire-pro` application slug; one tenant also has a separately authorized `kora-finance` application. The suite calls the actual gateway's FastAPI routers, real authorization dependencies and key store, real PostgreSQL/pgvector with the non-superuser/non-BYPASSRLS `dsig_app` role, and real Valkey job queue APIs. It does not replace these with mocks. Only the inference engine is simulated to capture the source context; lexical test embeddings are not BGE-M3. No SaaS deployment, production key, student record, Ollama instance, external RAG store, or GPU is called.

| Gate | Expected outcome |
|---|---|
| Authentication | Missing, disabled, expired credentials return HTTP 401. |
| Scope | Read-only credentials cannot write jobs or delete documents. |
| Tenant identity | Forged tenant/application request headers cannot override the key's principal; explicit extra tenant body is rejected. |
| Jobs | Same idempotency key and payload are independent across schools; GET/DELETE of foreign jobs returns 404; own jobs remain intact. |
| Concurrency | Four cross-tenant submission pairs sharing their keys remain distinct; replay in each tenant resolves to its own job. |
| Retrieval | Vector and hybrid modes, same collection and question: citations and context passed to the model contain only the authorized school's source. |
| Mutation | Foreign document deletion returns 404, leaving the owner's document untouched; owner can delete. |
| Database | A single pooled application-role connection alternates tenant transactions; after each transaction no tenant context remains. |
| Application boundary | A school key cannot select the finance policy or read/decide a finance dossier, including within the same tenant. |

## Run the isolated integration gate

Use only a fresh, **disposable** PostgreSQL service (pgvector image used by CI: `pgvector/pgvector:1.0.0-pg17`) and Valkey (`valkey/valkey:8.1.12-alpine`), bound to loopback on non-default ports. Example below assumes already-created disposable services with the named database, owner, generated password, and ports matching the environment variables. The tests execute Alembic upgrade and change the disposable `dsig_app` role's password. They never run downgrade or flushdb. Remove the entire disposable services after the run. Never point any test URL to production.

```bash
export DSIG_PHASE8B_ISOLATED_SERVICES=1
# Replace with the randomized local ports and disposable owner password.
export TEST_OWNER_DATABASE_URL='postgresql+psycopg://dsig_owner:TEST_ONLY_PASSWORD@127.0.0.1:15432/dsig_phase8b_security'
export TEST_REDIS_URL='redis://127.0.0.1:16379/15'
python -m pytest -m integration -q tests/integration/test_phase8b7_gsp_tenant_isolation.py --junitxml=phase8b7-security.xml
```

Outside GitHub Actions the gate refuses URLs that are not loopback, database names that do not start with `dsig_phase8b_`, default ports, query options, and missing explicit opt-in. The established integration CI uses its own disposable services and recognizes the existing CI test database and DB 15. A green local run requires **10 passed, 0 failed, 0 skipped**; an absent service or skipped suite is not qualifying evidence.

## Limitations and production release decision

- The suite covers existing Gateway API paths with school principals; it does not qualify GSP's own user authentication or authorization, or add a new GSP API route.
- The finance-policy test confirms the policy boundary; no existing GSP BQE policy is claimed.
- Tenant context and isolation are tested over real persistence. Model output quality is not tested and the simulated backend must never be cited as live Ollama evidence.
- The parallel test checks distinct tenants with identical idempotency keys, not simultaneous same-tenant duplicate suppression. Same-tenant concurrency needs an independent queue-atomicity audit.
- This suite is not a full penetration test, key rotation runbook, live supplier integration, or production performance test. Require live service qualification, review and release approval separately.
