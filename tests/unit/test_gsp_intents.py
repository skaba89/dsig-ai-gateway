"""Phase 8B GSP vocabulary routing unit tests (synthetic text only)."""
from __future__ import annotations

import pytest

from gateway.quality.gsp_intents import classify_school_request


@pytest.mark.parametrize(("text", "category", "intent"), [
    ("Je veux un certificat scolaire.", "DOCUMENT", None),  # GSP-015
    ("Je demande une attestation de scolarité.", "DOCUMENT", None),
    ("Je souhaite un reçu de paiement.", "PAIEMENT", "DEMANDER_RECU"),
    ("Je veux la preuve de mon versement.", "PAIEMENT", "DEMANDER_RECU"),  # GSP-037
    ("Je cherche un justificatif de paiement.", "PAIEMENT", "DEMANDER_RECU"),
    ("Je voudrais consulter mon solde.", "PAIEMENT", "CONSULTER_SOLDE"),
    ("Je souhaite signaler une absence.", "ABSENCE", "SIGNALER_ABSENCE"),
    ("Je veux consulter mes notes.", "RESULTATS", "CONSULTER_NOTES"),
    ("Je veux demander une inscription.", "INSCRIPTION", "DEMANDER_INSCRIPTION"),
    ("Je veux voir les résultats scolaires.", "RESULTATS", "CONSULTER_NOTES"),
])
def test_explicit_intents(text: str, category: str, intent: str | None) -> None:
    result = classify_school_request(text)
    assert (result.decision, result.category, result.intent) == ("matched", category, intent)


@pytest.mark.parametrize("text", [
    "",
    "Pouvez-vous me renseigner ?",
    "Je veux un certificat scolaire et un reçu de paiement.",
    "Je ne veux pas de reçu de paiement.",
    "Je n'ai pas besoin de reçu de paiement.",
    "Je souhaite une mise à jour des résultats, peut-être.",
    "x" * 601,
])
def test_ambiguous_or_unknown_requests_require_clarification(text: str) -> None:
    result = classify_school_request(text)
    assert result.decision == "clarify"
    assert result.category is None
    assert result.intent is None


def test_false_positive_keyword_inside_word_is_rejected() -> None:
    assert classify_school_request("Ce recul est important.").decision == "clarify"


def test_classifier_does_not_execute_business_actions() -> None:
    result = classify_school_request("Je veux la preuve de mon versement.")
    assert result.intent == "DEMANDER_RECU"
    assert "recu" not in result.__dict__
