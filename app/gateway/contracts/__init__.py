"""Frozen v1 API contracts shared by every lot (V03-V10).

Rules (see docs/CONTRACTS.md):
- Adding an optional field is allowed.
- Renaming, removing or changing the type of a field requires a new
  version module (v2) and a deprecation period.
- Lots import from here; they never redefine these models.
"""
from .chat import ChatRequest, ChatResponse
from .common import ErrorBody, ErrorResponse, Principal, Usage
from .documents import (
    AnalysisCheck,
    DocumentAnalysis,
    DocumentView,
    ExtractedField,
    OcrPage,
    OcrResult,
)
from .jobs import JobCreate, JobStatus, JobType, JobView
from .rag import Citation, RagAnswer, RagQuery

__all__ = [
    "AnalysisCheck",
    "Citation",
    "ChatRequest",
    "ChatResponse",
    "DocumentAnalysis",
    "DocumentView",
    "ErrorBody",
    "ErrorResponse",
    "ExtractedField",
    "JobCreate",
    "JobStatus",
    "JobType",
    "JobView",
    "OcrPage",
    "OcrResult",
    "Principal",
    "RagAnswer",
    "RagQuery",
    "Usage",
]
