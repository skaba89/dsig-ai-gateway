"""Asynchronous job contract (V04 queue; consumed by V05-V10 workers)."""
from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class JobType(StrEnum):
    OCR = "ocr"  # V05
    RAG_INGEST = "rag_ingest"  # V06
    ML_FORECAST = "ml_forecast"  # V07
    ML_CLASSIFY = "ml_classify"  # V07
    ML_ANOMALY = "ml_anomaly"  # V07
    ML_OPTIMIZE = "ml_optimize"  # V10
    STT = "stt"  # V08, disabled on the current VPS
    TTS = "tts"  # V08, disabled on the current VPS
    VISION = "vision"  # V09, disabled on the current VPS


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"  # transient failure, will be retried
    CANCELLED = "cancelled"
    DEAD_LETTERED = "dead_lettered"  # retries exhausted or poison payload

    @property
    def terminal(self) -> bool:
        return self in {JobStatus.SUCCEEDED, JobStatus.CANCELLED, JobStatus.DEAD_LETTERED}


class JobCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: JobType
    payload: dict[str, Any] = Field(default_factory=dict)
    # 0 = most urgent, 9 = background.
    priority: int = Field(default=5, ge=0, le=9)
    # Same tenant + same key within the TTL returns the existing job.
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=128)
    max_attempts: int = Field(default=3, ge=1, le=10)
    ttl_seconds: int = Field(default=86_400, ge=60, le=7 * 86_400)


class JobView(BaseModel):
    id: str
    tenant: str
    type: JobType
    status: JobStatus
    priority: int
    attempts: int
    max_attempts: int
    created_at: datetime
    updated_at: datetime
    result: dict[str, Any] | None = None
    error: str | None = None
