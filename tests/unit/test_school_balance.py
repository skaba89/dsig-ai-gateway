"""Phase 8B: fail-closed, deterministic school tuition qualification.

These tests use synthetic, authorized-backend values. They do not constitute
a real Ollama, PostgreSQL, or school-application integration test.
"""
from __future__ import annotations

from decimal import Decimal

import pytest

from gateway.quality.school_balance import (
    SchoolBalanceError,
    calculate_school_balance,
    check_school_balance,
)


@pytest.mark.parametrize(("total", "paid", "remaining"), [
    ("1500000", "950000", "550000"),  # GSP-001
    ("2000000", "1250000", "750000"),  # GSP-002
    ("750000", "250000", "500000"),
    ("500000", "500000", "0"),  # GSP-004
    ("900000", "0", "900000"),
    ("3000000", "1750000", "1250000"),
    ("1250000", "850000", "400000"),  # GSP-007
    ("480000", "180000", "300000"),
    ("600000", "599999", "1"),
    ("10000000", "7250000", "2750000"),
])
def test_gsp_calculation_reference(total: str, paid: str, remaining: str) -> None:
    result = calculate_school_balance(montant_total=total, montant_paye=paid, devise="GNF")
    assert result.montant_restant == remaining
    assert result.devise == "GNF"
    assert result.trop_percu == "0"


def test_overpayment_is_explicit_credit_not_negative_balance() -> None:
    result = calculate_school_balance(
        montant_total="500000", montant_paye="700000", devise="GNF",
    )
    assert result.montant_restant == "0"
    assert result.trop_percu == "200000"


@pytest.mark.parametrize(("currency", "total", "paid", "remaining"), [
    ("EUR", "25.50", "5.25", "20.25"),
    ("USD", "120.00", "19.99", "100.01"),
    ("XOF", "125000", "120001", "4999"),
    ("GNF", "1500000", "950000", "550000"),
])
def test_currency_specific_precision(currency: str, total: str, paid: str, remaining: str) -> None:
    result = calculate_school_balance(
        montant_total=total, montant_paye=paid, devise=currency,
    )
    assert Decimal(result.montant_restant) == Decimal(remaining)


@pytest.mark.parametrize(("total", "paid", "currency"), [
    ("-100", "0", "GNF"),
    ("100", "-1", "GNF"),
    ("100.50", "0", "GNF"),
    ("1,500", "0", "EUR"),
    ("100 GNF", "5 EUR", "GNF"),
    ("100", "0", "GBP"),
    ("", "0", "GNF"),
    ("10O0", "0", "GNF"),
    ("100", "NaN", "GNF"),
])
def test_invalid_or_ambiguous_values_fail_closed(total: str, paid: str, currency: str) -> None:
    with pytest.raises(SchoolBalanceError):
        calculate_school_balance(montant_total=total, montant_paye=paid, devise=currency)


def test_wrong_llm_balance_is_rejected() -> None:
    check = check_school_balance(
        montant_total="1500000", montant_paye="950000",
        devise="GNF", reported_amount="1500000 GNF",
    )
    assert not check.accepted
    assert check.code == "wrong_amount"
    assert check.expected.montant_restant == "550000"


def test_correct_llm_balance_is_verified() -> None:
    check = check_school_balance(
        montant_total="1500000", montant_paye="950000",
        devise="GNF", reported_amount="550000 GNF",
    )
    assert check.accepted
    assert check.code == "verified"


def test_unparseable_llm_answer_is_not_silently_trusted() -> None:
    check = check_school_balance(
        montant_total="1500000", montant_paye="950000",
        devise="GNF", reported_amount="Je ne sais pas.",
    )
    assert not check.accepted
    assert check.code == "invalid_amount"


def test_conflicting_model_currency_is_rejected() -> None:
    check = check_school_balance(
        montant_total="1500000", montant_paye="950000",
        devise="GNF", reported_amount="550000 EUR",
    )
    assert not check.accepted
    assert check.code == "invalid_amount"
