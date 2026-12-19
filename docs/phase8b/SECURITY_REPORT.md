# Security and tenancy evidence

**Observed:** Bandit static analysis passed on candidate `f0cd541644015e7c3e30a8e9c3f7e728d95957d4`; two principal production containers remained running and healthy with restart count zero during VPS-local tests. The baseline did not run real PostgreSQL/Valkey integration (missing TEST_OWNER_DATABASE_URL / TEST_REDIS_URL), and shellcheck was not installed for its optional local qualification.

**Existing design:** V31 dossiers require quality scopes and an app-specific access file, and use PostgreSQL tenant-scoped transactions. This is repository inspection evidence, not proof of hostile-tenant end-to-end isolation.

**Not verified:** GSP student/invoice permission checks, tenant cross-boundary attempts, prompt-injection red-teaming against real model integrations, encryption/secrets audits on the VPS, real DB/RLS validation. No security signoff or production deployment is authorized.
