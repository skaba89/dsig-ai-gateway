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


def extract_requirements(pages: Sequence[OcrPage]) -> tuple[TenderRequirement, ...]:
    """Relève les libellés explicites et les puces de sections reconnues en français."""
    requirements: list[TenderRequirement] = []
    for page in pages:
        section: RequirementKind | None = None
        for line_num, raw in enumerate(page["text"].splitlines(), start=1):
            line = raw.strip()
            if not line:
                continue
            heading, _, inline = line.partition(":")
            kind = _LABELS.get(_label(heading))
            if kind is not None:
                section = kind
                value = inline.strip()
            elif (item := _ITEM.fullmatch(line)) and section is not None:
                kind, value = section, item[1]
            else:
                section = None
                continue
            if value:
                identity = f"{kind}\0{page['number']}\0{line_num}\0{value}"
                requirements.append(TenderRequirement(
                    hashlib.sha256(identity.encode()).hexdigest()[:24], kind, value,
                    page["number"], line, _deadline(value) if kind == "deadline" else None,
                ))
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
