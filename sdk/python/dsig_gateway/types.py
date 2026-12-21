"""Généré par scripts/gen_sdk_types.py depuis docs/openapi.json — ne pas modifier."""
# ruff: noqa: E501
from __future__ import annotations

from typing import Any, Literal, NotRequired, TypedDict


class AdminDocument(TypedDict):
    collection: str
    created_at: str
    filename: str
    id: str
    mime_type: str
    size_bytes: int
    status: str


class AdminDocumentList(TypedDict):
    documents: list[AdminDocument]
    tenant: str


class AdminJob(TypedDict):
    attempts: int
    created_at: str
    id: str
    priority: int
    status: str
    type: str
    updated_at: str


class AdminJobList(TypedDict):
    jobs: list[AdminJob]
    scope: NotRequired[str]
    tenant: str


class AnalysisCheck(TypedDict):
    detail: str
    name: str
    ok: bool


class AuditEntry(TypedDict):
    action: str
    actor: str
    id: int
    occurred_at: str
    request_id: NotRequired[str | None]
    target: NotRequired[str | None]


class AuditList(TypedDict):
    entries: list[AuditEntry]
    tenant: str


class ChatRequest(TypedDict):
    max_tokens: NotRequired[int]
    model: NotRequired[str | None]
    prompt: str


class ChatResponse(TypedDict):
    model: str
    request_id: NotRequired[str | None]
    text: str
    usage: NotRequired[Usage]


class Citation(TypedDict):
    chunk_id: str
    document_id: str
    excerpt: str
    page: NotRequired[int | None]
    score: float


class ConfigView(TypedDict):
    allowed_models: list[str]
    body_limit_bytes: int
    database_enabled: bool
    default_model: str
    host_reserve_mib: int
    max_tokens_cap: int
    max_wait_s: float
    max_waiters: int
    min_interval_s: float
    num_ctx: int
    openapi_exposed: bool
    profile: str
    queue_enabled: bool
    quotas_enabled: bool
    rag_enabled: bool
    request_timeout_s: float


class CredentialInfo(TypedDict):
    app: str
    expires_at: NotRequired[str | None]
    id: str
    scopes: list[str]
    status: str


class DeleteResult(TypedDict):
    deleted_chunks: int
    document_id: str


class DocumentAnalysis(TypedDict):
    checks: NotRequired[list[AnalysisCheck]]
    extraction: OcrResult
    fields: NotRequired[list[ExtractedField]]
    kind: str
    kind_confidence: int
    review_reasons: NotRequired[list[str]]
    signals: NotRequired[list[str]]


class ExtractedField(TypedDict):
    alternate_readings: NotRequired[list[FieldReading]]
    confidence: int
    evidence: str
    method: NotRequired[str | None]
    name: str
    ocr_confidence: NotRequired[float | None]
    origin: NotRequired[str]
    page: int
    review_reasons: NotRequired[list[str]]
    value: str


class FieldReading(TypedDict):
    evidence: str
    method: NotRequired[str]
    ocr_confidence: NotRequired[float | None]
    page: int
    value: NotRequired[str | None]


class IngestResult(TypedDict):
    chunks: int
    created: bool
    document_id: str


class JobCreate(TypedDict):
    idempotency_key: NotRequired[str | None]
    max_attempts: NotRequired[int]
    payload: NotRequired[dict[str, Any]]
    priority: NotRequired[int]
    ttl_seconds: NotRequired[int]
    type: JobType


class JobView(TypedDict):
    attempts: int
    created_at: str
    error: NotRequired[str | None]
    id: str
    max_attempts: int
    priority: int
    result: NotRequired[dict[str, Any] | None]
    status: JobStatus
    tenant: str
    type: JobType
    updated_at: str


class ModelInfo(TypedDict):
    breaker: NotRequired[BreakerState]
    enabled: bool
    engine: str
    fallback: NotRequired[str | None]
    installed: NotRequired[bool | None]
    licence: str
    memory_mib: int
    name: str
    tasks: list[str]


class ModelList(TypedDict):
    default_model: str
    engine_state: EngineState
    models: list[ModelInfo]


class OcrAmountWord(TypedDict):
    box: list[int]
    confidence: NotRequired[float | None]
    field: str
    method: NotRequired[str]
    text: str


class OcrLineCheck(TypedDict):
    amount_word: NotRequired[OcrAmountWord | None]
    confidence: NotRequired[float | None]
    line: int
    method: NotRequired[str]
    primary_confidence: float
    text: str


class OcrPage(TypedDict):
    confidence: NotRequired[float | None]
    line_checks: NotRequired[list[OcrLineCheck]]
    method: str
    number: int
    tables: NotRequired[list[OcrTable]]
    text: str


class OcrResult(TypedDict):
    document_id: NotRequired[str | None]
    languages: NotRequired[list[str]]
    mime_type: str
    pages: list[OcrPage]
    warnings: NotRequired[list[str]]


class OcrTable(TypedDict):
    name: NotRequired[str | None]
    rows: list[list[str | None]]


class OrganizationView(TypedDict):
    applications: list[str]
    credentials: list[CredentialInfo]
    tenant: str


class QualityAssessment(TypedDict):
    checks_passed: list[str]
    checks_skipped: list[str]
    corrected_fields: list[str]
    decision: str
    document_sha256: NotRequired[str | None]
    evaluated_on: str
    human_validation_required: NotRequired[bool]
    issues: list[QualityIssueView]
    policy_fingerprint: str
    previous_digest: NotRequired[str | None]
    validated_fields: list[str]


class QualityCandidate(TypedDict):
    confidence: int
    evidence_sha256: NotRequired[str | None]
    field: str
    method: NotRequired[str | None]
    origin: str
    page: NotRequired[int | None]
    raw: str


class QualityCorrection(TypedDict):
    evidence_sha256: str
    field: str
    page: int
    raw: str


class QualityDecisionCreate(TypedDict):
    acknowledged: NotRequired[list[str]]
    approve: bool
    digest: str
    reason_code: NotRequired[str | None]


class QualityDecisionView(TypedDict):
    acknowledged: list[str]
    decided_at: str
    decision: str
    digest: str
    dossier_id: str
    issue_codes: list[str]
    policy_id: str
    reason_code: str
    report_decision: str
    reviewer: str
    submitted_by: str


class QualityDossier(TypedDict):
    assessment: QualityAssessment
    digest: str
    id: str
    is_current: NotRequired[bool]
    policy_id: str
    reference: str
    submitted_at: str
    submitted_by: str
    version: int


class QualityDossierCreate(TypedDict):
    candidates: list[QualityCandidate]
    corrections: NotRequired[list[QualityCorrection]]
    document_sha256: NotRequired[str | None]
    policy_id: str
    previous_digest: NotRequired[str | None]
    reference: str
    upstream_flags: NotRequired[list[str]]
    version: int


class QualityDossierHistory(TypedDict):
    decisions: list[QualityDecisionView]
    dossier: QualityDossier


class QualityEvidenceRef(TypedDict):
    confidence: NotRequired[int | None]
    evidence_sha256: NotRequired[str | None]
    method: NotRequired[str | None]
    origin: str
    page: int | None


class QualityIssueView(TypedDict):
    code: str
    field: str | None
    id: str
    severity: str
    sources: list[QualityEvidenceRef]


class QuotaLimit(TypedDict):
    counter: str
    limit: NotRequired[int | None]
    period: str
    used: int


class RagAnswer(TypedDict):
    answer: str
    citations: list[Citation]
    grounded: NotRequired[bool | None]
    grounding_issues: NotRequired[list[str]]
    insufficient_information: bool
    model: NotRequired[str | None]
    prompt_version: NotRequired[str | None]
    request_id: NotRequired[str | None]


class RagQuery(TypedDict):
    collection: NotRequired[str]
    min_score: NotRequired[float]
    mode: NotRequired[str]
    question: str
    top_k: NotRequired[int]


class SecurityCheck(TypedDict):
    detail: str
    id: str
    ok: bool


class SecurityView(TypedDict):
    checks: list[SecurityCheck]
    tenant: str


class StructuredMessage(TypedDict):
    content: str
    role: str


class StructuredRequest(TypedDict):
    instructions: str
    json_schema: dict[str, Any]
    max_tokens: NotRequired[int]
    messages: list[StructuredMessage]
    model: NotRequired[str | None]
    schema_id: str
    schema_version: int


class StructuredResponse(TypedDict):
    data: dict[str, Any]
    model: str
    request_id: NotRequired[str | None]
    schema_id: str
    schema_version: int
    usage: NotRequired[Usage]


class Usage(TypedDict):
    completion_tokens: NotRequired[int | None]
    duration_ms: NotRequired[int | None]
    prompt_tokens: NotRequired[int | None]


class UsageView(TypedDict):
    app: str
    limits: list[QuotaLimit]
    plan: str
    tenant: str


BreakerState = Literal["closed", "open", "half_open"]


EngineState = Literal["up", "down", "unknown"]


JobStatus = Literal["queued", "running", "succeeded", "failed", "cancelled", "dead_lettered"]


JobType = Literal["ocr", "rag_ingest", "ml_forecast", "ml_classify", "ml_anomaly", "ml_optimize", "stt", "tts", "vision"]
