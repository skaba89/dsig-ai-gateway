"""Synthetic backend integration; not evidence of live GSP authentication."""
from __future__ import annotations

import unittest
from dataclasses import replace

from gateway.quality.gsp_hybrid import (
    Capability,
    SchoolLedger,
    SchoolPrincipal,
    route_school_request,
)

_PRINCIPAL = SchoolPrincipal("school-a", "parent-1")
_LEDGER = SchoolLedger("school-a", "student-1", "1500000", "950000", "GNF")


class Backend:
    def __init__(self) -> None:
        self.ledger = _LEDGER
        self.allowed = True
        self.fail_auth = False
        self.fail_read = False
        self.auth_calls: list[tuple[SchoolPrincipal, str, str, Capability]] = []
        self.read_calls: list[tuple[str, str]] = []

    def authorize(
        self, principal: SchoolPrincipal, tenant_id: str, student_id: str, capability: Capability,
    ) -> bool:
        self.auth_calls.append((principal, tenant_id, student_id, capability))
        if self.fail_auth:
            raise TimeoutError("private authentication data")
        return self.allowed and principal == _PRINCIPAL and student_id == "student-1"

    def get_balance(self, tenant_id: str, student_id: str) -> SchoolLedger:
        self.read_calls.append((tenant_id, student_id))
        if self.fail_read:
            raise TimeoutError("private ledger data")
        return self.ledger


class TestGspHybrid(unittest.TestCase):
    def setUp(self) -> None:
        self.backend = Backend()

    def route(
        self, text: str = "Quel est mon solde ?", *,
        principal: SchoolPrincipal = _PRINCIPAL, tenant_id: str = "school-a",
        student_id: str = "student-1", reported_amount: str | None = None,
    ):
        return route_school_request(
            text, principal=principal, tenant_id=tenant_id, student_id=student_id,
            backend=self.backend, reported_amount=reported_amount,
        )

    def test_authorized_ledger_is_only_source(self) -> None:
        result = self.route("Quel est mon solde ? J'ai payé 9999999 GNF.", reported_amount="9999999 GNF")
        self.assertEqual(result.status, "balance")
        self.assertEqual(result.balance.montant_restant, "550000")
        self.assertEqual(result.model_check, "wrong_amount")
        self.assertEqual(self.backend.auth_calls, [(_PRINCIPAL, "school-a", "student-1", "balance:read")])
        self.assertEqual(self.backend.read_calls, [("school-a", "student-1")])

    def test_model_correct_amount_verified(self) -> None:
        result = self.route(reported_amount="550000 GNF")
        self.assertEqual(result.model_check, "verified")

    def test_bad_model_amounts_rejected(self) -> None:
        for report in ("550000 EUR", "Je ne sais pas", "2,50 GNF", "", "9" * 129):
            with self.subTest(report=report):
                result = self.route(reported_amount=report)
                self.assertEqual(result.model_check, "invalid_amount")
                self.assertEqual(result.balance.montant_restant, "550000")

    def test_no_model_output_needed(self) -> None:
        result = self.route()
        self.assertEqual(result.model_check, "not_provided")

    def test_cross_tenant_no_backend_calls(self) -> None:
        result = self.route(tenant_id="school-b")
        self.assertEqual(result.status, "denied")
        self.assertIsNone(result.balance)
        self.assertEqual(self.backend.auth_calls, [])
        self.assertEqual(self.backend.read_calls, [])

    def test_missing_principal_subject(self) -> None:
        result = self.route(principal=SchoolPrincipal("school-a", ""))
        self.assertEqual(result.status, "denied")
        self.assertEqual(self.backend.auth_calls, [])

    def test_unauthorized_student_no_read(self) -> None:
        result = self.route(student_id="student-2")
        self.assertEqual(result.status, "denied")
        self.assertIsNone(result.balance)
        self.assertIsNone(result.category)
        self.assertEqual(self.backend.read_calls, [])

    def test_auth_failure_no_read_and_no_exception_detail(self) -> None:
        self.backend.fail_auth = True
        result = self.route()
        self.assertEqual((result.status, result.reason), ("denied", "access_denied"))
        self.assertEqual(self.backend.read_calls, [])

    def test_truthy_non_boolean_authorization_is_denied(self) -> None:
        self.backend.authorize = lambda *args: 1
        result = self.route()
        self.assertEqual(result.status, "denied")
        self.assertEqual(self.backend.read_calls, [])

    def test_cross_tenant_ledger_is_blocked(self) -> None:
        self.backend.ledger = replace(_LEDGER, tenant_id="school-b")
        result = self.route()
        self.assertEqual(result.status, "blocked")
        self.assertIsNone(result.balance)

    def test_cross_student_ledger_is_blocked(self) -> None:
        self.backend.ledger = replace(_LEDGER, student_id="student-2")
        result = self.route()
        self.assertEqual(result.status, "blocked")
        self.assertIsNone(result.balance)

    def test_ledger_failure_is_blocked_without_private_details(self) -> None:
        self.backend.fail_read = True
        result = self.route()
        self.assertEqual((result.status, result.reason), ("blocked", "ledger_unavailable"))

    def test_invalid_ledger_examples(self) -> None:
        for amount in ("10 EUR", "-10", "10.5", "9" * 50):
            with self.subTest(amount=amount):
                self.backend.ledger = replace(_LEDGER, montant_total=amount)
                result = self.route()
                self.assertEqual((result.status, result.reason), ("blocked", "invalid_ledger"))
                self.assertIsNone(result.balance)

    def test_other_routes_are_authorized_but_read_nothing(self) -> None:
        cases = [
            ("Je veux un certificat scolaire.", "DOCUMENT", "document:route"),
            ("Je veux la preuve de mon versement.", "PAIEMENT", "receipt:route"),
            ("Je souhaite signaler une absence.", "ABSENCE", "absence:route"),
            ("Je veux consulter mes notes.", "RESULTATS", "results:route"),
            ("Je veux demander une inscription.", "INSCRIPTION", "registration:route"),
        ]
        for message, category, capability in cases:
            with self.subTest(message=message):
                result = self.route(message)
                self.assertEqual((result.status, result.category, result.capability), ("route", category, capability))
                self.assertEqual(self.backend.auth_calls[-1][-1], capability)
                self.assertIsNone(result.balance)
        self.assertEqual(self.backend.read_calls, [])

    def test_routes_also_require_authorization(self) -> None:
        self.backend.allowed = False
        result = self.route("Je veux la preuve de mon versement.")
        self.assertEqual(result.status, "denied")
        self.assertIsNone(result.capability)

    def test_unknown_conflicting_negated_requests_clarify_without_lookup(self) -> None:
        cases = [
            "Bonjour", "Je ne veux pas de reçu de paiement.",
            "Je veux un certificat scolaire et un reçu de paiement.",
        ]
        for message in cases:
            with self.subTest(message=message):
                self.assertEqual(self.route(message).status, "clarify")
        self.assertEqual(self.backend.auth_calls, [])
        self.assertEqual(self.backend.read_calls, [])

    def test_overpayment_no_refund_action(self) -> None:
        self.backend.ledger = replace(_LEDGER, montant_paye="1600000")
        result = self.route()
        self.assertEqual(result.balance.montant_restant, "0")
        self.assertEqual(result.balance.trop_percu, "100000")

    def test_fractional_currency_zero_keeps_canonical_minor_units(self) -> None:
        for currency in ("EUR", "USD"):
            for paid, outstanding, credit in (
                ("75.50", "24.50", "0.00"),
                ("100.00", "0.00", "0.00"),
                ("120.50", "0.00", "20.50"),
            ):
                with self.subTest(currency=currency, paid=paid):
                    self.backend.ledger = replace(
                        _LEDGER, montant_total="100.00", montant_paye=paid, devise=currency,
                    )
                    result = self.route()
                    self.assertEqual(result.status, "balance")
                    self.assertEqual(result.balance.montant_restant, outstanding)
                    self.assertEqual(result.balance.trop_percu, credit)
