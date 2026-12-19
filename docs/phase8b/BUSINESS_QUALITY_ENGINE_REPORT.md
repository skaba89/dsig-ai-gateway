# Business Quality Engine — coverage and remaining gates

The existing V31 BQE has `engine.py`, `values.py`, `policy.py`, `decisions.py`, `policies.json`. It validates currencies, amounts, dates, identifiers, arithmetic consistency and provenance using Decimal, with explicit human-review requirements.

On the VPS isolated candidate commit `f0cd541644015e7c3e30a8e9c3f7e728d95957d4`, a targeted BQE suite reported **153 passed, 0 skipped, 0 failed**.

PR #135 introduces a proposed *standalone* school balance boundary using the existing monetary parser. PR #136 introduces a *standalone* conservative school classifier. Neither is yet connected to the GSP application or an authorized payment ledger.

Unmet gates: authenticated GSP tenant/student authorization; authoritative ledger retrieval; fail-closed financial output integration; real PostgreSQL and Valkey isolation; end-to-end testing and complete 50 + 50 hybrid replay. Do not equate 153 unit passes with end-to-end quality.
