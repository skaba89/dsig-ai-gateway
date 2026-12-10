"""Provisioned actors for the opt-in quality API, separate from request data."""
from __future__ import annotations

from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from .contracts.common import SLUG, Principal


class QualityActor(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    tenant: str = Field(pattern=SLUG)
    app: str = Field(pattern=SLUG)
    credential_id: str = Field(min_length=1, max_length=128)
    actor: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{1,63}$")
    approver: Annotated[bool, Field(strict=True)] = False


class QualityAccess:
    def __init__(self, path: Path) -> None:
        self.path = path

    def actor_for(self, principal: Principal) -> QualityActor | None:
        # Reload when authorizing so a revoked mapping takes effect without a restart.
        with self.path.open("rb") as stream:
            data = stream.read(131_073)
        if len(data) > 131_072:
            raise ValueError("quality access file too large")
        entries = _ACTORS.validate_json(data)
        by_key = {(entry.tenant, entry.app, entry.credential_id): entry for entry in entries}
        if len(by_key) != len(entries):
            raise ValueError("duplicate quality credential mapping")
        return by_key.get((principal.tenant, principal.app, principal.credential_id))


_ACTORS = TypeAdapter(Annotated[list[QualityActor], Field(min_length=1, max_length=500)])
