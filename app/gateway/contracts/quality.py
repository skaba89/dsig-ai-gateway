"""HTTP contracts for evaluated quality dossiers and human decisions."""
from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Code = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,62}$")]
Point = Annotated[str, Field(pattern=r"^[a-z0-9_]+:[a-z0-9_]+(#[0-9]+)?$", max_length=128)]
ReasonCode = Annotated[str, Field(pattern=r"^[a-z][a-z_-]{0,30}$")]
ReadingMethod = Literal["text_layer", "tesseract", "tesseract_line_autocontrast", "paddleocr", "office"]


class QualityCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: Code
    raw: str = Field(max_length=512)
    confidence: int = Field(strict=True, ge=0, le=100)
    origin: Literal["rule", "ocr", "llm"]
    page: int | None = Field(default=None, strict=True, ge=1, le=10_000)
    method: ReadingMethod | None = None
    evidence_sha256: Digest | None = None

    @field_validator("raw")
    @classmethod
    def valid_unicode(cls, value: str) -> str:
        value.encode("utf-8")
        return value


class QualityCorrection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: Code
    raw: str = Field(max_length=512)
    page: int = Field(strict=True, ge=1, le=10_000)
    evidence_sha256: Digest

    @field_validator("raw")
    @classmethod
    def valid_unicode(cls, value: str) -> str:
        value.encode("utf-8")
        return value


class QualityDossierCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reference: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,95}$")
    version: int = Field(strict=True, ge=1, le=2_147_483_647)
    policy_id: str = Field(pattern=r"^[a-z0-9-]+\.[a-z0-9-]+$", max_length=80)
    candidates: list[QualityCandidate] = Field(max_length=200)
    upstream_flags: list[Code] = Field(default_factory=list, max_length=20)
    document_sha256: Digest | None = None
    previous_digest: Digest | None = None
    corrections: list[QualityCorrection] = Field(default_factory=list, max_length=20)


class QualityEvidenceRef(BaseModel):
    origin: Literal["rule", "ocr", "llm", "human"]
    page: int | None
    method: ReadingMethod | None = None
    confidence: int | None = None
    evidence_sha256: Digest | None = None


class QualityIssueView(BaseModel):
    id: str
    code: str
    severity: Literal["block", "review"]
    field: str | None
    sources: list[QualityEvidenceRef]


class QualityAssessment(BaseModel):
    evaluated_on: date
    policy_fingerprint: Digest
    decision: Literal["blocked", "review", "ready"]
    human_validation_required: Literal[True] = True
    validated_fields: list[str]
    corrected_fields: list[str]
    checks_passed: list[str]
    checks_skipped: list[str]
    issues: list[QualityIssueView]
    document_sha256: Digest | None = None
    previous_digest: Digest | None = None


class QualityDossier(BaseModel):
    id: UUID
    reference: str
    version: int
    policy_id: str
    digest: Digest
    submitted_by: str
    submitted_at: datetime
    assessment: QualityAssessment
    is_current: bool = True


class QualityDecisionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    digest: Digest
    approve: bool = Field(strict=True)
    acknowledged: list[Point] = Field(default_factory=list, max_length=250)
    reason_code: ReasonCode | None = None


class QualityDecisionView(BaseModel):
    dossier_id: UUID
    digest: Digest
    policy_id: str
    report_decision: Literal["blocked", "review", "ready"]
    decision: Literal["approved", "rejected"]
    submitted_by: str
    reviewer: str
    acknowledged: list[str]
    issue_codes: list[str]
    reason_code: str
    decided_at: datetime


class QualityDossierHistory(BaseModel):
    dossier: QualityDossier
    decisions: list[QualityDecisionView]
