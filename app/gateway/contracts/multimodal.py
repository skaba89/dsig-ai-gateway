"""Contrats V08 (voix) et V09 (vision). Ajout optionnel au contrat v1.

Les payloads des jobs ``stt``, ``tts`` et ``vision`` devront respecter ces
modeles. Les services sont DESACTIVES sur le VPS actuel : l'API refuse ces
types (400 job_type_disabled) tant que ``docs/MULTIMODAL.md`` n'a pas ete
qualifie (memoire, latence, licence du modele exact).
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class SttRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: str  # audio deja depose et valide (V05.2)
    language: Literal["fr", "en", "auto"] = "fr"
    max_seconds: int = Field(default=600, ge=1, le=3600)


class SttSegment(BaseModel):
    start_s: float
    end_s: float
    text: str


class SttResult(BaseModel):
    language: str
    duration_s: float
    segments: list[SttSegment]
    model: str


class TtsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=2000)
    voice: str = Field(pattern=r"^[a-z]{2}_[A-Z]{2}-[a-z0-9_-]{1,40}$")  # voix a licence verifiee
    format: Literal["wav", "ogg"] = "ogg"


class VisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: str
    task: Literal["describe", "classify", "extract_fields"]
    labels: list[str] = Field(default_factory=list, max_length=50)
    fields: list[str] = Field(default_factory=list, max_length=30)


class VisionResult(BaseModel):
    task: str
    text: str | None = None
    label: str | None = None
    fields: dict[str, str | None] = Field(default_factory=dict)
    model: str
