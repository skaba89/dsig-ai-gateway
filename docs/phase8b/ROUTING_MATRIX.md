# Intended routing matrix — design target, not a deployed policy

| Request | Proposed path | Authoritative source |
|---|---|---|
| School tuition remaining | Authenticated GSP backend -> deterministic Decimal calculator -> BQE check | Authorized GSP payment ledger |
| School receipt request | Conservative intent classifier -> GSP receipt endpoint after authorization | Authorized payment/receipt record |
| School certificate request | Conservative DOCUMENT classifier -> authorized GSP document service | Authorized school documents |
| Ambiguous / conflicting intent | Clarification / human routing, no action | No inferred answer |
| Generic light Q&A | Qualified light model, with guards | Verified documents if factual |
| Complex questions / RAG | Qualified higher-capacity model + BQE/grounding | Tenant-scoped authorized corpus |
| Financial reporting in other SaaS | Deterministic SQL/Python calculation + verified data | Authenticated backend |

Qwen3 8B and 4B are installed but their Phase 8B routing, performance and quality qualification is **NOT EXECUTED**. No automatic routing configuration change was made.
