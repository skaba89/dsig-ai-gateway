"""Deterministic tuition balance for authenticated school backends.

This module accepts authoritative values supplied by the *authorized* school
backend. It never interprets a language-model response as a source of funds.
The caller must enforce tenant, student, invoice and payment authorization.
No payment, balance or receipt is persisted by this module.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from .values import MINOR_UNITS, Problem, normalize_currency, parse_amount


class SchoolBalanceError(ValueError):
    """Financial data is missing, ambiguous or inconsistent."""


@dataclass(frozen=True)
class SchoolBalance:
    montant_total: str
    montant_paye: str
    montant_restant: str
    devise: str
    trop_percu: str


@dataclass(frozen=True)
class BalanceCheck:
    accepted: bool
    code: Literal["verified", "invalid_amount", "wrong_amount"]
    expected: SchoolBalance
    reported_amount: str | None


def _amount(raw: str, currency: str) -> Decimal:
    parsed = parse_amount(raw, currency)
    if isinstance(parsed, Problem):
        raise SchoolBalanceError(parsed.code)
    if parsed.value < 0:
        raise SchoolBalanceError("negative_amount")
    return parsed.value


def calculate_school_balance(
    *,
    montant_total: str,
    montant_paye: str,
    devise: str,
) -> SchoolBalance:
    """Compute an outstanding school balance without making up business data.

    Inputs MUST originate from an authenticated and authorized source, not
    the LLM's extracted values. A paid amount larger than tuition is a
    credit and never a negative outstanding balance.
    """
    normalized = normalize_currency(devise)
    if isinstance(normalized, Problem) or normalized not in MINOR_UNITS:
        raise SchoolBalanceError("unsupported_currency")
    total = _amount(montant_total, normalized)
    paid = _amount(montant_paye, normalized)
    scale = Decimal(1).scaleb(-MINOR_UNITS[normalized])
    # parse_amount already rejects excess fractional digits. Quantization
    # here produces a stable, currency-specific external representation.
    total = total.quantize(scale)
    paid = paid.quantize(scale)
    # Keep the canonical minor-unit scale even when a value is floored at zero.
    zero = Decimal(0).quantize(scale)
    outstanding = max(total - paid, zero)
    credit = max(paid - total, zero)
    return SchoolBalance(
        montant_total=format(total, "f"),
        montant_paye=format(paid, "f"),
        montant_restant=format(outstanding, "f"),
        devise=normalized,
        trop_percu=format(credit, "f"),
    )


def check_school_balance(
    *,
    montant_total: str,
    montant_paye: str,
    devise: str,
    reported_amount: str,
) -> BalanceCheck:
    """Reject an LLM-reported value when it differs from trusted arithmetic.

    Unparseable model output is rejected; it is never interpreted as zero.
    The returned expected balance may be displayed by the authorized backend.
    """
    expected = calculate_school_balance(
        montant_total=montant_total,
        montant_paye=montant_paye,
        devise=devise,
    )
    reported = parse_amount(reported_amount, expected.devise)
    if isinstance(reported, Problem):
        return BalanceCheck(False, "invalid_amount", expected, None)
    if reported.value != Decimal(expected.montant_restant):
        return BalanceCheck(False, "wrong_amount", expected, format(reported.value, "f"))
    return BalanceCheck(True, "verified", expected, format(reported.value, "f"))

