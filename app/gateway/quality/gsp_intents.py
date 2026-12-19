"""Conservative GSP vocabulary routing for document and payment requests.

This is a non-authoritative, rule-based first stage. It never authenticates the
requester, fetches student data, issues documents or takes payment actions.
Unknown, conflicting and negated requests require a clarification or approved
subsequent interpretation by the authenticated school application.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

Category = Literal["PAIEMENT", "ABSENCE", "INSCRIPTION", "RESULTATS", "DOCUMENT"]
Intent = Literal[
    "CONSULTER_SOLDE",
    "DEMANDER_RECU",
    "SIGNALER_ABSENCE",
    "CONSULTER_NOTES",
    "DEMANDER_INSCRIPTION",
]
Decision = Literal["matched", "clarify"]

# Exact phrases rather than unrelated keyword fragments reduce false positives.
_PATTERNS: tuple[tuple[Category, Intent | None, tuple[str, ...]], ...] = (
    ("DOCUMENT", None, (
        r"\\bcertificat(?:s)? scolaire(?:s)?\\b",
        r"\\battestation(?:s)? (?:de )?scolarite\\b",
        r"\\bcertificat(?:s)? (?:de )?scolarite\\b",
    )),
    ("PAIEMENT", "DEMANDER_RECU", (
        r"\\brecu(?:s)? (?:de )?(?:paiement|scolaire|versement)\\b",
        r"\\b(?:mon|un|le|du|des) recu(?:s)?\\b",
        r"\\bpreuve (?:de |du )?(?:mon |mes |ce |un )?(?:versement|paiement)\\b",
        r"\\bjustificatif(?:s)? (?:de |du )?(?:mon |mes )?(?:paiement|versement)\\b",
    )),
    ("PAIEMENT", "CONSULTER_SOLDE", (
        r"\\b(?:consulter|connaitre|voir|verifier) (?:mon |le |les )?(?:solde|reste a payer)\\b",
        r"\\b(?:quel|combien) (?:est )?(?:mon |le )?(?:solde|reste a payer)\\b",
        r"\\bcombien (?:me )?reste(?:-t-il)? a payer\\b",
    )),
    ("ABSENCE", "SIGNALER_ABSENCE", (
        r"\\b(?:signaler|declarer|justifier) (?:une |mon |son |l )?absence\\b",
    )),
    ("RESULTATS", "CONSULTER_NOTES", (
        r"\\b(?:consulter|voir|connaitre|obtenir) (?:mes |les |ses )?(?:notes|resultats scolaires|bulletins)\\b",
    )),
    ("INSCRIPTION", "DEMANDER_INSCRIPTION", (
        r"\\b(?:demander|faire|soumettre) (?:une |l )?inscription\\b",
        r"\\b(?:je veux|je souhaite|comment) (?:m )?inscrire\\b",
    )),
)
_MAX_TEXT = 600


@dataclass(frozen=True)
class SchoolRequestClassification:
    category: Category | None
    intent: Intent | None
    decision: Decision
    reason: str


def _normalize(text: str) -> str:
    value = unicodedata.normalize("NFKD", text)
    value = "".join(c for c in value if not unicodedata.combining(c)).lower()
    value = re.sub(r"[^a-z0-9 ]+", " ", value)
    return " ".join(value.split())


def classify_school_request(text: str) -> SchoolRequestClassification:
    if not isinstance(text, str) or not text.strip() or len(text) > _MAX_TEXT:
        return SchoolRequestClassification(None, None, "clarify", "invalid_text")
    normalized = _normalize(text)
    # Do not interpret an explicit refusal as a request to issue a receipt.
    if re.search(r"\\b(?:ne .{0,30} pas|pas besoin de|sans vouloir)\\b", normalized):
        return SchoolRequestClassification(None, None, "clarify", "negation_or_conflict")
    matches: set[tuple[Category, Intent | None]] = set()
    for category, intent, phrases in _PATTERNS:
        if any(re.search(phrase, normalized) for phrase in phrases):
            matches.add((category, intent))
    if not matches:
        return SchoolRequestClassification(None, None, "clarify", "unrecognized")
    if len(matches) != 1:
        return SchoolRequestClassification(None, None, "clarify", "multiple_requests")
    category, intent = next(iter(matches))
    return SchoolRequestClassification(category, intent, "matched", "explicit_vocabulary")
