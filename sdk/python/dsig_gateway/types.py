"""Généré par scripts/gen_sdk_types.py depuis docs/openapi.json — ne pas modifier."""
# ruff: noqa: E501
from __future__ import annotations

from typing import Any, Literal, NotRequired, TypedDict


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


class OcrPage(TypedDict):
    confidence: NotRequired[float | None]
    method: str
    number: int
    text: str


class OcrResult(TypedDict):
    document_id: NotRequired[str | None]
    languages: NotRequired[list[str]]
    mime_type: str
    pages: list[OcrPage]
    warnings: NotRequired[list[str]]


class QuotaLimit(TypedDict):
    counter: str
    limit: NotRequired[int | None]
    period: str
    used: int


class RagAnswer(TypedDict):
    answer: str
    citations: list[Citation]
    insufficient_information: bool
    model: NotRequired[str | None]
    prompt_version: NotRequired[str | None]
    request_id: NotRequired[str | None]


class RagQuery(TypedDict):
    collection: NotRequired[str]
    min_score: NotRequired[float]
    question: str
    top_k: NotRequired[int]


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
