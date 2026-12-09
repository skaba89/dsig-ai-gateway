"""Retrieval-augmented generation contract (V06)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class RagQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=3, max_length=2000)
    collection: str = Field(default="default", pattern=r"^[a-z0-9][a-z0-9_-]{0,62}$")
    top_k: int = Field(default=4, ge=1, le=10)
    # Chunks scoring below this cosine similarity are ignored.
    min_score: float = Field(default=0.35, ge=0, le=1)
    # V24 : "hybrid" = vecteurs + plein texte français (fusion RRF). Défaut inchangé
    # tant que la mesure (rag-eval) n'a pas montré un gain.
    mode: Literal["vector", "hybrid"] = "vector"


class Citation(BaseModel):
    document_id: str
    chunk_id: str
    page: int | None = None
    score: float
    excerpt: str = Field(max_length=500)


class RagAnswer(BaseModel):
    answer: str
    citations: list[Citation]
    # True when no chunk passed min_score: the model is NOT called and the
    # answer says so explicitly instead of guessing.
    insufficient_information: bool
    model: str | None = None
    request_id: str | None = None
    # V11 : version du prompt système utilisé (traçabilité des réponses).
    prompt_version: str | None = None
    # V24 : contrôle déterministe de la réponse. ``grounded`` faux = au moins une
    # référence absente/invalide ou un nombre absent des sources citées : la réponse
    # NE DOIT PAS être présentée comme vérifiée. ``None`` = modèle non appelé.
    grounded: bool | None = None
    grounding_issues: list[str] = Field(default_factory=list)
