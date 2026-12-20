"""Adaptateur Guinea Tender IA (prioritaire, V16).

Cas d'usage : indexer les pièces d'un appel d'offres (DAO) puis poser des
questions **avec citations**. Une réponse sans citation, ou marquée
« information insuffisante » par la passerelle, est renvoyée comme non
exploitable (`ok=False`, raison `insufficient_information`) : l'application
affiche alors les pièces d'origine, jamais une réponse non sourcée.
"""
from __future__ import annotations

import hashlib
import re

from ..types import IngestResult, RagAnswer
from . import GatewayFeature, Outcome
from .tender_review import (
    ComplianceMatrix,
    PreparedTender,
    ProposalDraft,
    ProposalKind,
    TenderEvidence,
    extract_requirements,
)

_SAFE = re.compile(r"[^a-z0-9_-]+")
_PROPOSAL_QUESTIONS: dict[ProposalKind, str] = {
    "administrative": (
        "Relève les pièces administratives exigées et propose un plan de réponse administrative."
    ),
    "technical": "Relève les exigences techniques et propose un plan de réponse technique.",
}


def collection_for(tender_id: str) -> str:
    """Une collection RAG par appel d'offres (motif imposé par la passerelle)."""
    slug = _SAFE.sub("-", tender_id.lower()).strip("-_")[:55]
    if not slug:
        raise ValueError("identifiant d'appel d'offres vide")
    return f"dao-{slug}"


def isolated_collection_for(tender_id: str) -> str:
    """Collection V25 issue de l'identifiant exact du dossier, sans collision de slugs."""
    if not tender_id.strip() or len(tender_id) > 256:
        raise ValueError("identifiant d'appel d'offres invalide")
    return "dao2-" + hashlib.sha256(tender_id.encode()).hexdigest()[:58]


class GuineaTenderAI:
    def __init__(self, feature: GatewayFeature) -> None:
        if feature.app != "guinea-tender-ia":
            raise ValueError("GatewayFeature attendu pour guinea-tender-ia")
        self.feature = feature

    def index_document(self, tender_id: str, filename: str, data: bytes) -> Outcome[IngestResult]:
        col = collection_for(tender_id)
        return self.feature.run("indexation_dao", lambda gw: gw.rag_ingest(filename, data, collection=col))

    def ask(self, tender_id: str, question: str, top_k: int = 4) -> Outcome[RagAnswer]:
        col = collection_for(tender_id)
        out = self.feature.run("questions_dao",
                               lambda gw: gw.rag_query(question, collection=col, top_k=top_k))
        answer = out.value
        if out.ok and answer is not None and (answer["insufficient_information"] or not answer["citations"]):
            return Outcome(False, answer, "insufficient_information", answer.get("request_id"))
        # V24 : réponse avec une référence absente ou un nombre absent des sources citées.
        if out.ok and answer is not None and (
            answer.get("grounded") is not True or answer.get("grounding_issues")
        ):
            return Outcome(False, answer, "unverified_answer", answer.get("request_id"))
        return out

    def prepare_dao(
        self, tender_id: str, filename: str, data: bytes, *, previous: PreparedTender | None = None,
    ) -> Outcome[PreparedTender]:
        """Extrait puis indexe un DAO. Le serveur SaaS fournit un lien antérieur de confiance au rejeu."""
        collection = isolated_collection_for(tender_id)
        digest = hashlib.sha256(data).hexdigest()
        extracted = self.feature.run("extraction_dao", lambda gw: gw.extract(filename, data))
        if not extracted.ok or extracted.value is None:
            return Outcome(False, None, extracted.reason, extracted.request_id)
        pages = extracted.value["pages"]
        if not any(page["text"].strip() for page in pages):
            return Outcome(False, None, "empty_document")
        requirements = extract_requirements(pages)
        warnings = list(extracted.value.get("warnings", []))
        if not requirements:
            warnings.append("no_recognized_requirements")
        if requirements and not any(req.kind == "deadline" for req in requirements):
            warnings.append("no_deadline_found")  # échéance à relever à la main, jamais supposée
        if any(req.kind == "deadline" and req.deadline is None for req in requirements):
            warnings.append("deadline_requires_transcription")

        indexed = self.feature.run("indexation_dao", lambda gw: gw.rag_ingest(filename, data, collection))
        if not indexed.ok or indexed.value is None:
            return Outcome(False, None, indexed.reason, indexed.request_id)
        document_id = indexed.value["document_id"]
        # La déduplication Gateway V24 est par tenant. Un identifiant réutilisé
        # peut appartenir à un autre dossier ou à une collection historique.
        if not indexed.value["created"] and (
            previous is None
            or (previous.tender_id, previous.document_sha256, previous.document_id)
            != (tender_id, digest, document_id)
        ):
            return Outcome(False, None, "index_ownership_unconfirmed")
        return Outcome(True, PreparedTender(tender_id, document_id, digest, requirements, tuple(warnings)),
                       "enabled", indexed.request_id)

    def ask_dao(self, dao: PreparedTender, question: str, top_k: int = 4) -> Outcome[RagAnswer]:
        """Accepte uniquement une réponse fondée, citant des pages du DAO préparé."""
        collection = isolated_collection_for(dao.tender_id)
        out = self.feature.run("questions_dao", lambda gw: gw.rag_query(question, collection, top_k))
        answer = out.value
        if not out.ok or answer is None:
            return out
        request_id = answer.get("request_id")
        if answer["insufficient_information"] or not answer["citations"]:
            return Outcome(False, None, "insufficient_information", request_id)
        if answer.get("grounded") is not True or answer.get("grounding_issues"):
            return Outcome(False, None, "unverified_answer", request_id)
        if any(
            citation["document_id"] != dao.document_id
            or (citation.get("page") or 0) < 1
            or not citation["excerpt"].strip()
            for citation in answer["citations"]
        ):
            return Outcome(False, None, "unverified_document_source", request_id)
        return Outcome(True, answer, out.reason, request_id)

    def draft_proposal(self, matrix: ComplianceMatrix, kind: ProposalKind) -> Outcome[ProposalDraft]:
        """Produit un brouillon cité lié à la matrice soumise au validateur métier."""
        out = self.ask_dao(matrix.dao, _PROPOSAL_QUESTIONS[kind])
        if not out.ok or out.value is None:
            return Outcome(False, None, out.reason, out.request_id)
        citations = tuple(
            TenderEvidence(c["document_id"], c.get("page") or 0, c["excerpt"])
            for c in out.value["citations"]
        )
        return Outcome(True, ProposalDraft(kind, matrix, out.value["answer"], citations), out.reason,
                       out.request_id)
