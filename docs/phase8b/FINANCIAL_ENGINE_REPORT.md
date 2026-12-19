# Deterministic school financial engine — proposed PR #135

GitHub PR: https://github.com/skaba89/dsig-ai-gateway/pull/135 (draft).

Proposed API: `calculate_school_balance(montant_total, montant_paye, devise)` produces `montant_total`, `montant_paye`, `montant_restant`, `devise`, `trop_percu` as Decimal-derived strings. No automatic refunds. Invalid or ambiguous amounts, excessive minor units and incompatible currency inputs fail closed.

`check_school_balance` detects a wrong or unparseable LLM-reported amount and rejects it; it does NOT make the LLM an authoritative source. Access to student, invoice and payment records must be enforced by an authenticated GSP backend before invoking these functions.

Unit cases were added to PR #135. Branch CI **pending verification**. Full GSP backend integration, real database transactions and tenant security **NOT EXECUTED**.

Financial ENTERPRISE GO: **NO-GO**.
