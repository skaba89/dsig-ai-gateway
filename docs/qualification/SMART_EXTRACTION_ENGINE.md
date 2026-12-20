# FINAL99 V7.2 — Smart Extraction Engine

## Scope and trust boundary

The deterministic V7 extractor is an opt-in Python component in
`app/gateway/quality/smart_extraction.py`. It reuses BQE amount and calendar
parsers, keeps amount calculations in Decimal, and does not change the
existing API schema, SDK, production configuration or legacy currency
normalizer. No LLM is used to accept an extraction. No ledger is mutated.
The caller must supply any tenant, authorized-student inventory, currency-zone
and date-order context **from trusted records**, not from prompt text.

`extract_text(text, required=..., cfa_currency=..., date_order=...,
authorized_student_ids=..., tenant_id=...)` returns:

- `VERIFIED`: each requested field was found uniquely, normalized according
  to the configured locale and bound to source text. This is **text
  verification only**, never payment approval or authorization.
- `CLARIFY`: missing, unsupported or ambiguous value/context; no guessing.
- `REVIEW_REQUIRED`: malformed/OCR, invalid calendar or unsupported negative
  amount; no guessed correction.
- `REJECTED`: invalid document, known instruction-injection marker, tenant
  claim mismatch, or explicit student ID outside an available authorized
  inventory. No values/evidence returned.

Partial values on non-VERIFIED reports are not accepted payment records.
Every returned value has one or more verbatim evidence spans with Python
character offsets (end exclusive) and extraction-rule metadata. The historical
qualification also records SHA-256 of source text. Human validation remains
mandatory on every report. The API does not expose a caller-controlled action.

Supported requests include payment, due, remaining, total, refund and
overpayment amounts; payment, issue, due and enrollment dates; labeled
student/client/invoice/transaction identifiers. Currency values are explicit
ISO codes: GNF, XOF, XAF, EUR and USD. FG/FGN/franc guinéen are GNF, and
CFA/FCFA can only resolve to XOF or XAF with trusted context. CFN is not
automatically repaired. Currency scale is validated; mixed currencies,
multiple candidate values or unresolved roles cause abstention. Dates use
ISO, French numeric or textual forms; ambiguous numeric day/month order
requires a trusted locale. Identifiers use bounded alphanumeric reference
tokens (including hyphen, underscore and slash) and explicit labels. An
unlabeled opaque student code is supported **only** if the caller opts into
a trusted student-receipt document profile.

## Historical requalification (synthetic only)

The six known historical errors were analyzed from the source corpus:
currency aliases, wrong identifier, effective payment date vs deadline,
paid vs total amounts. V7 implements reusable lexical and grammatical
rules rather than scenario IDs or expected outputs. No historical gold
or original corpus is edited.

```bash
PYTHONPATH=app python scripts/qualification/gsp_phase8b_eval.py \
  --mode deterministic --out reports/gsp-historical-v7.json
```

This replay requires no Ollama endpoint and runs all 100 synthetic cases.
It uses the original fixture's explicit trusted CFA=XOF, DMY and
student-receipt context for extraction; these are **not** global defaults.
The existing raw-model mode remains unchanged for baseline comparison;
hybrid mode uses V7 deterministic extraction instead of an unverified
raw-model passthrough. The original holdout was inspected during diagnosis;
it is now regression material, not a new independent corpus.

## Limitations and required evidence

The engine is conservative and bounded to 4000 characters and a recognized
French-language document grammar. It does not claim general NLP accuracy,
OCR transcription, arbitrary document formats, authorization of identifiers,
or complete prompt-injection detection. In particular its injection-marker
checks are supplemental, not an authorization boundary. Unknown labels,
multiple receipts, nonstandard identifiers or dates can require manual
review. The integration must independently authenticate the principal,
authorize access and verify authoritative identities and tenant scope.
The existing legacy contracts retain their old currency handling; new
untrusted-text ingestion should use the strict V7 path. Qualification of
the real GSP SaaS connector, new independent corpus, live Valkey/PG,
multimodel runtime, and production resource safety is separate and must not
be inferred from this replay. No production deployment is authorized.
