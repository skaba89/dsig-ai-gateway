"""A01 — sortie structurée (contrat v1, docs/contracts/STRUCTURED-V1.md).

Le client n'impose ni schéma libre ni consigne libre : `json_schema` et `instructions`
doivent correspondre, empreinte SHA-256 à l'appui, à une entrée du registre opérateur
pour son tenant. La réponse est un objet JSON conforme, sinon une erreur explicite
(`output_invalid`, `output_truncated`) : jamais de réparation.
"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .common import Usage

SCHEMA_ID = r"^[a-z0-9][a-z0-9_.-]{2,63}$"
MAX_MESSAGES_CHARS = 16_000


class StructuredMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Pas de rôle « system » : la consigne vient du champ `instructions`, épinglé.
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=12_000)


class StructuredRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_id: str = Field(pattern=SCHEMA_ID)
    schema_version: int = Field(ge=1, le=10_000)
    instructions: str = Field(min_length=1, max_length=8_000)
    json_schema: dict[str, Any]
    messages: list[StructuredMessage] = Field(min_length=1, max_length=8)
    max_tokens: int = Field(default=512, ge=1, le=2_048)
    model: str | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def _bounded(self) -> StructuredRequest:
        if sum(len(m.content) for m in self.messages) > MAX_MESSAGES_CHARS:
            raise ValueError("messages too long")
        if self.messages[-1].role != "user":
            raise ValueError("last message must be from user")
        return self


class StructuredResponse(BaseModel):
    model: str
    schema_id: str
    schema_version: int
    data: dict[str, Any]
    request_id: str | None = None
    usage: Usage = Usage()
