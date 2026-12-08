from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from .common import Usage


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=1, max_length=6000)
    max_tokens: int = Field(default=128, ge=1, le=256)
    # Optional model override; must be in AI_ALLOWED_MODELS.
    model: str | None = Field(default=None, max_length=64)


class ChatResponse(BaseModel):
    model: str
    text: str
    request_id: str | None = None
    usage: Usage = Usage()
