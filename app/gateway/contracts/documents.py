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
