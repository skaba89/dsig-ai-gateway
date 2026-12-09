"""Adaptateur Guinea Tender IA (prioritaire, V16).

Cas d'usage : indexer les pièces d'un appel d'offres (DAO) puis poser des
questions **avec citations**. Une réponse sans citation, ou marquée
« information insuffisante » par la passerelle, est renvoyée comme non
exploitable (`ok=False`, raison `insufficient_information`) : l'application
affiche alors les pièces d'origine, jamais une réponse non sourcée.
"""
from __future__ import annotations

import re

from ..types import IngestResult, RagAnswer
from . import GatewayFeature, Outcome

_SAFE = re.compile(r"[^a-z0-9_-]+")


def collection_for(tender_id: str) -> str:
    """Une collection RAG par appel d'offres (motif imposé par la passerelle)."""
    slug = _SAFE.sub("-", tender_id.lower()).strip("-_")[:55]
    if not slug:
        raise ValueError("identifiant d'appel d'offres vide")
    return f"dao-{slug}"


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
        if out.ok and answer is not None and answer.get("grounded") is False:
            return Outcome(False, answer, "unverified_answer", answer.get("request_id"))
        return out
