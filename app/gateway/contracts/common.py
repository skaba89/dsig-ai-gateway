from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

# Tenant and application identifiers: lowercase slugs, safe in logs and keys.
SLUG = r"^[a-z0-9][a-z0-9-]{1,62}$"


class Principal(BaseModel):
    """Who is calling. Resolved by auth, never supplied by the client body."""

    model_config = ConfigDict(frozen=True)

    credential_id: str
    tenant: str = Field(pattern=SLUG)
    app: str = Field(pattern=SLUG)
    scopes: frozenset[str] = frozenset()

    def allows(self, scope: str) -> bool:
        return scope in self.scopes or "*" in self.scopes


class Usage(BaseModel):
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    duration_ms: int | None = None


class ErrorBody(BaseModel):
    code: str
    message: str
    request_id: str | None = None


class ErrorResponse(BaseModel):
    error: ErrorBody
