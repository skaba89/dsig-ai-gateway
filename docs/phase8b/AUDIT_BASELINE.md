# Phase 8B baseline audit — 2026-12-19

Repository: skaba89/dsig-ai-gateway; candidate commit `f0cd541644015e7c3e30a8e9c3f7e728d95957d4`; observed VPS production commit `79c05ff63a5992e4af270dcae8190fe3f0d5e497`.

The isolated candidate worktree was `/opt/dsig-ai-gateway-phase8b`. User-supplied VPS report: `/opt/dsig-perf-demo/reports/phase8b-tests-20261219T220646Z`.

Observed local test gate: 10/10 passed (Ruff, Bandit, Pytest, OpenAPI generate/diff, SDK generate/diff, SDK Python, BQE and routing/streaming). Main unit command: 852 passed, 11 skipped, 25 deselected, 8 subtests passed; distinct targeted runs overlap and must not be added as unique tests. BQE 153 passed, SDK Python 86 passed, routing 31 passed plus 8 subtests. Production containers remained healthy and did not restart, as shown by before/after snapshots.

The current candidate branch PRs #135 and #136 were opened **after** this baseline. The baseline does NOT qualify their modifications.

Existing `app/gateway/quality` provides Decimal/date/currency/identifier checks, provenance and human-review decisions. Existing authenticated quality dossiers are PostgreSQL-backed. No authenticated GSP tuition adapter or final GSP integration was established in this audit.
