"""Opt-in GSP routing and financial boundary for an authenticated school service.

This adapter is a read-only candidate, not an HTTP endpoint. The caller must
construct the principal from verified authentication and implement the
backend's authorization and data access using the same scoped transaction.
It does not persist data, issue documents, take payments or call a model.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import DecimalException
from typing import Literal, Protocol

from .gsp_intents import Category, Intent, classify_school_request
from .school_balance import SchoolBalance, SchoolBalanceError, calculate_school_balance, check_school_balance

Capability = Literal[
    "balance:read", "receipt:route", "document:route",
    "absence:route", "results:route", "registration:route",
]
Status = Literal["balance", "route", "clarify", "denied", "blocked"]
ModelCheck = Literal["not_provided", "verified", "invalid_amount", "wrong_amount"]

_CAPABILITIES: dict[tuple[Category, Intent | None], Capability] = {
    ("PAIEMENT", "CONSULTER_SOLDE"): "balance:read",
    ("PAIEMENT", "DEMANDER_RECU"): "receipt:route",
    ("DOCUMENT", None): "document:route",
    ("ABSENCE", "SIGNALER_ABSENCE"): "absence:route",
    ("RESULTATS", "CONSULTER_NOTES"): "results:route",
    ("INSCRIPTION", "DEMANDER_INSCRIPTION"): "registration:route",
}


@dataclass(frozen=True)
class SchoolPrincipal:
    """Verified application identity; not a request-body schema."""

    tenant_id: str
    subject_id: str


@dataclass(frozen=True)
class SchoolLedger:
    """Tenant and student IDs must accompany amounts loaded from the ledger."""

    tenant_id: str
    student_id: str
    montant_total: str
    montant_paye: str
    devise: str


class SchoolBackend(Protocol):
    """Trusted authorization and authoritative data-access ports."""

    def authorize(
        self, principal: SchoolPrincipal, tenant_id: str, student_id: str, capability: Capability,
    ) -> bool: ...

    def get_balance(self, tenant_id: str, student_id: str) -> SchoolLedger: ...


@dataclass(frozen=True)
class SchoolRouteResult:
    status: Status
    reason: str
    category: Category | None = None
    intent: Intent | None = None
    capability: Capability | None = None
    balance: SchoolBalance | None = None
    model_check: ModelCheck | None = None


def _valid_id(value: object) -> bool:
    return (
        isinstance(value, str) and 0 < len(value) <= 128
        and not any(c.isspace() or not c.isprintable() for c in value)
    )


def route_school_request(
    text: str,
    *,
    principal: SchoolPrincipal,
    tenant_id: str,
    student_id: str,
    backend: SchoolBackend,
    reported_amount: str | None = None,
) -> SchoolRouteResult:
    """Apply authorization before returning a route or reading amounts.

    The text is never a source of tenant IDs, a target student or ledger
    values. Even a route result is only routing metadata, not permission
    to perform any action. Authorization must be rechecked by the
    receiving GSP service for the actual operation.
    """
    if (
        not isinstance(principal, SchoolPrincipal)
        or not all(_valid_id(v) for v in (principal.tenant_id, principal.subject_id, tenant_id, student_id))
        or principal.tenant_id != tenant_id
    ):
        return SchoolRouteResult("denied", "access_denied")
    classification = classify_school_request(text)
    if classification.decision != "matched" or classification.category is None:
        return SchoolRouteResult("clarify", classification.reason)
    key = (classification.category, classification.intent)
    capability = _CAPABILITIES.get(key)
    if capability is None:
        return SchoolRouteResult("clarify", "unsupported_route")
    try:
        # Require a positive boolean decision, not a truthy response object.
        allowed = backend.authorize(principal, tenant_id, student_id, capability)
    except Exception:
        return SchoolRouteResult("denied", "access_denied")
    if allowed is not True:
        return SchoolRouteResult("denied", "access_denied")
    if capability != "balance:read":
        return SchoolRouteResult(
            "route", "authorized_route_only", classification.category, classification.intent, capability,
        )
    try:
        ledger = backend.get_balance(tenant_id, student_id)
    except Exception:
        return SchoolRouteResult("blocked", "ledger_unavailable")
    if (
        not isinstance(ledger, SchoolLedger)
        or ledger.tenant_id != tenant_id or ledger.student_id != student_id
    ):
        return SchoolRouteResult("blocked", "ledger_scope_mismatch")
    if not all(
        isinstance(v, str) and 0 < len(v) <= 128
        for v in (ledger.montant_total, ledger.montant_paye, ledger.devise)
    ):
        return SchoolRouteResult("blocked", "invalid_ledger")
    try:
        balance = calculate_school_balance(
            montant_total=ledger.montant_total, montant_paye=ledger.montant_paye, devise=ledger.devise,
        )
    except (SchoolBalanceError, DecimalException):
        return SchoolRouteResult("blocked", "invalid_ledger")
    check: ModelCheck = "not_provided"
    if reported_amount is not None:
        if not isinstance(reported_amount, str) or len(reported_amount) > 128:
            check = "invalid_amount"
        else:
            checked = check_school_balance(
                montant_total=ledger.montant_total, montant_paye=ledger.montant_paye,
                devise=ledger.devise, reported_amount=reported_amount,
            )
            check = checked.code
    return SchoolRouteResult(
        "balance", "authoritative_ledger", classification.category,
        classification.intent, capability, balance, check,
    )
