"""Document and OCR contract (V05)."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class DocumentView(BaseModel):
    id: str
    tenant: str
    filename: str
    mime_type: str
    size_bytes: int
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    status: Literal["received", "processing", "ready", "rejected", "failed"]
    created_at: datetime


class OcrTable(BaseModel):
    rows: list[list[str | None]]
    name: str | None = None


class OcrPage(BaseModel):
    number: int = Field(ge=1)
    text: str
    # "text_layer" = extracted without OCR; "tesseract"/"paddleocr" = OCR engine.
    method: Literal["text_layer", "tesseract", "paddleocr", "office"]
    # Mean word confidence 0-100 when an OCR engine was used.
    confidence: float | None = Field(default=None, ge=0, le=100)
    tables: list[OcrTable] = Field(default_factory=list, exclude_if=lambda tables: not tables)


class OcrResult(BaseModel):
    document_id: str | None = None
    mime_type: str
    pages: list[OcrPage]
    languages: list[str] = ["fra"]
    warnings: list[str] = []

    @property
    def text(self) -> str:
        return "\n\n".join(p.text for p in self.pages)


# --- V23 : intelligence documentaire deterministe -------------------------------
# Tout ce qui suit est une PROPOSITION a valider par un humain : la passerelle ne
# decide de rien, elle extrait et signale ce qui merite une verification.

DocumentKind = Literal[
    "facture", "devis", "bon_de_commande", "dao", "contrat", "releve_bancaire", "autre"
]
FieldName = Literal[
    "numero", "date_document", "date_echeance", "date_limite_depot",
    "montant_ht", "tva", "montant_ttc", "devise", "nif", "rccm",
]


class ExtractedField(BaseModel):
    name: FieldName
    # Valeur normalisee : date ISO (AAAA-MM-JJ), montant en chaine decimale
    # ("1475000", "12.50"), code devise ISO 4217, ou texte tel que lu.
    value: str
    # Confiance de la REGLE (pas d'un modele) : 90 etiquette specifique sur la
    # ligne ; 70 etiquette generique ou valeur sur la ligne suivante ; 50 deduite.
    confidence: int = Field(ge=0, le=100)
    page: int = Field(ge=1)
    # Ligne source (tronquee) pour la verification humaine.
    evidence: str


class AnalysisCheck(BaseModel):
    name: Literal["totaux_coherents", "taux_tva", "echeance_apres_document"]
    ok: bool
    detail: str


class DocumentAnalysis(BaseModel):
    kind: DocumentKind
    kind_confidence: int = Field(ge=0, le=100)
    # Mots-cles normalises ayant determine le type (explicabilite).
    signals: list[str] = []
    fields: list[ExtractedField] = []
    checks: list[AnalysisCheck] = []
    # Vide = rien a signaler ; sinon la proposition doit etre relue. Les tableaux
    # sont dans extraction.pages[].tables (V23, extraction structuree).
    review_reasons: list[str] = []
    extraction: OcrResult
