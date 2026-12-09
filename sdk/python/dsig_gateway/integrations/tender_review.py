"""Extraction déterministe et validation des brouillons d'appel d'offres."""
from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal

from ..types import OcrPage

RequirementKind = Literal["eligibility", "technical", "administrative", "deadline"]
ProposalKind = Literal["administrative", "technical"]

_LABELS: dict[str, RequirementKind] = {
    "conditions d'eligibilite": "eligibility",
    "criteres d'eligibilite": "eligibility",
    "critere d'eligibilite": "eligibility",
    "eligibilite": "eligibility",
    "exigences techniques": "technical",
    "exigence technique": "technical",
    "specifications techniques": "technical",
    "pieces administratives": "administrative",
    "piece administrative": "administrative",
    "documents administratifs": "administrative",
    "date limite": "deadline",
    "date limite de depot": "deadline",
    "date limite de soumission": "deadline",
}
_ITEM = re.compile(r"^(?:[-–•]|[0-9]{1,3}[.)])\s+(.+)$")
_DATE = re.compile(r"(?<!\d)([0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{2}/[0-9]{2}/[0-9]{4})(?!\d)")


@dataclass(frozen=True)
class TenderRequirement:
    id: str
    kind: RequirementKind
    text: str
    page: int
    excerpt: str
    deadline: date | None = None


@dataclass(frozen=True)
class PreparedTender:
    tender_id: str
    document_id: str
    document_sha256: str
    requirements: tuple[TenderRequirement, ...]
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class TenderEvidence:
    document_id: str
    page: int
    excerpt: str

    def __post_init__(self) -> None:
        if not self.document_id.strip() or self.page < 1 or not self.excerpt.strip():
            raise ValueError("preuve documentaire incomplète")


@dataclass(frozen=True)
class ComplianceRow:
    requirement: TenderRequirement
    evidence: tuple[TenderEvidence, ...]

    @property
    def status(self) -> Literal["missing_evidence", "pending_validation"]:
        return "pending_validation" if self.evidence else "missing_evidence"


@dataclass(frozen=True)
class ComplianceMatrix:
    dao: PreparedTender
    rows: tuple[ComplianceRow, ...]


@dataclass(frozen=True)
class ProposalDraft:
    kind: ProposalKind
    matrix: ComplianceMatrix
    text: str
    citations: tuple[TenderEvidence, ...]


@dataclass(frozen=True)
class ApprovedProposal:
    draft: ProposalDraft
    reviewer_id: str


def _label(value: str) -> str:
    value = value.strip().casefold().replace("’", "'")
    return "".join(ch for ch in unicodedata.normalize("NFD", value) if not unicodedata.combining(ch))


def _deadline(value: str) -> date | None:
    matches = _DATE.findall(value)
    if len(matches) != 1:
        return None
    raw = matches[0]
    if "/" in raw:
        day, month, year = raw.split("/")
        raw = f"{year}-{month}-{day}"
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


def _kind_of(heading: str) -> RequirementKind | None:
    label = _label(heading)
    if label in _LABELS:
        return _LABELS[label]
    # « Date limite de dépôt des offres », « Date limite de remise des offres »… :
    # toute variante commençant par « date limite » désigne l'échéance.
    if label.startswith("date limite"):
        return "deadline"
    return None


def _requirement(
    kind: RequirementKind, page: int, line_num: int, value: str, excerpt: str,
) -> TenderRequirement:
    identity = f"{kind}\0{page}\0{line_num}\0{value}"
    return TenderRequirement(
        hashlib.sha256(identity.encode()).hexdigest()[:24], kind, value, page, excerpt,
        _deadline(value) if kind == "deadline" else None,
    )


def extract_requirements(pages: Sequence[OcrPage]) -> tuple[TenderRequirement, ...]:
    """Relève les libellés explicites et les puces de sections reconnues en français.

    Une ligne sans puce qui suit directement une exigence de la section (sans ligne
    vide) en est la suite, coupée par la mise en page ou l'OCR : elle est rattachée
    à cette exigence et la section reste ouverte pour les puces suivantes. Une ligne
    vide suivie de texte, ou un titre non reconnu terminé par « : », ferme la section.
    """
    requirements: list[TenderRequirement] = []
    for page in pages:
        section: RequirementKind | None = None
        # Exigence courante (index, numéro de sa première ligne), prolongeable.
        current: tuple[int, int] | None = None
        # « Date limite de dépôt des offres : » seul sur sa ligne, la date suit.
        pending_deadline = False
        for line_num, raw in enumerate(page["text"].splitlines(), start=1):
            line = raw.strip()
            if not line:
                current = None
                continue
            if pending_deadline and _kind_of(line.partition(":")[0]) is None and not _ITEM.fullmatch(line):
                pending_deadline = False
                requirements.append(_requirement("deadline", page["number"], line_num, line, line))
                current = (len(requirements) - 1, line_num)
                continue
            pending_deadline = False
            heading, _, inline = line.partition(":")
            kind = _kind_of(heading)
            if kind == "deadline" and any(ch.isdigit() for ch in heading):
                # « Date limite le 15/01/2027 à 10:00 » : le « : » est celui de l'heure.
                inline = line[len("date limite"):].strip()
            if kind is not None:
                section, value = kind, inline.strip()
            elif (item := _ITEM.fullmatch(line)) and section is not None:
                kind, value = section, item[1]
            elif section is not None and current is not None and not line.endswith(":"):
                index, first = current
                prior = requirements[index]
                requirements[index] = _requirement(
                    prior.kind, prior.page, first, f"{prior.text} {line}".strip(), f"{prior.excerpt} {line}")
                continue
            else:
                section, current = None, None
                continue
            if value:
                requirements.append(_requirement(kind, page["number"], line_num, value, line))
                current = (len(requirements) - 1, line_num)
            else:
                current = None
                pending_deadline = kind == "deadline"
    return tuple(requirements)


def compliance_matrix(
    dao: PreparedTender, evidence: Mapping[str, Sequence[TenderEvidence]],
) -> ComplianceMatrix:
    """Associe des preuves autorisées par l'application aux exigences relevées."""
    requirements = tuple(req for req in dao.requirements if req.kind != "deadline")
    if evidence.keys() - {req.id for req in requirements}:
        raise ValueError("preuve associée à une exigence absente de ce DAO")
    return ComplianceMatrix(dao, tuple(
        ComplianceRow(req, tuple(evidence.get(req.id, ()))) for req in requirements
    ))


def approve_proposal(draft: ProposalDraft, reviewer_id: str) -> ApprovedProposal:
    """Enregistre la décision explicite de la personne habilitée par l'application."""
    reviewer = reviewer_id.strip()
    if not reviewer:
        raise ValueError("identifiant du validateur obligatoire")
    matrix = draft.matrix
    if matrix != compliance_matrix(matrix.dao, {row.requirement.id: row.evidence for row in matrix.rows}):
        raise ValueError("matrice de conformité incomplète")
    if not matrix.rows or any(not row.evidence for row in matrix.rows):
        raise ValueError("des exigences attendent des pièces justificatives")
    if not draft.text.strip() or not draft.citations or any(
        source.document_id != matrix.dao.document_id for source in draft.citations
    ):
        raise ValueError("le brouillon doit citer le DAO du dossier")
    return ApprovedProposal(draft, reviewer)
