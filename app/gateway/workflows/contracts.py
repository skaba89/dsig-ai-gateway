"""Declarative workflows. Definitions are supplied by trusted server code."""

from __future__ import annotations

from graphlib import CycleError, TopologicalSorter
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from ..contracts import JobType

Identifier = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]*$")]
ObjectKey = Annotated[str, Field(min_length=1, max_length=128)]
Trigger = Literal["manual", "event", "schedule"]
TriggerKey = Annotated[str, Field(min_length=1, max_length=256)]
Version = Annotated[int, Field(ge=1, le=2_147_483_647, strict=True)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WorkflowScope(Contract):
    model_config = ConfigDict(extra="forbid", frozen=True)

    tenant: Identifier
    app: Identifier


class Source(Contract):
    step: Identifier | None = None  # None selects workflow inputs.
    path: tuple[ObjectKey, ...] = Field(default=(), max_length=8)


class Condition(Contract):
    source: Source
    equals: JsonValue


class Step(Contract):
    id: Identifier
    after: tuple[Identifier, ...] = Field(default=(), max_length=20)
    when: Condition | None = None


class JobStep(Step):
    kind: Literal["job"] = "job"
    job_type: JobType
    payload: dict[ObjectKey, JsonValue] = Field(default_factory=dict, max_length=64)
    bindings: dict[ObjectKey, Source] = Field(default_factory=dict, max_length=64)
    priority: int = Field(default=5, ge=0, le=9)
    max_attempts: int = Field(default=3, ge=1, le=10)
    timeout_s: int = Field(default=900, ge=1, le=86_400)


class ApprovalStep(Step):
    kind: Literal["approval"] = "approval"


class WorkflowDefinition(Contract):
    id: Identifier
    version: Version
    steps: tuple[Annotated[JobStep | ApprovalStep, Field(discriminator="kind")], ...] = Field(
        min_length=1, max_length=20
    )
    timeout_s: int = Field(default=86_400, ge=1, le=7 * 86_400)

    @model_validator(mode="after")
    def validate_graph(self) -> Self:
        step_ids = {step.id for step in self.steps}
        if len(step_ids) != len(self.steps):
            raise ValueError("duplicate step ID")
        for step in self.steps:
            dependencies = set(step.after)
            if len(dependencies) != len(step.after) or dependencies - step_ids:
                raise ValueError(f"invalid dependencies for {step.id}")
            sources = [step.when.source] if step.when else []
            if isinstance(step, JobStep):
                if step.bindings.keys() & step.payload.keys():
                    raise ValueError(f"binding overlaps literal payload for {step.id}")
                sources.extend(step.bindings.values())
            if any(source.step is not None and source.step not in dependencies for source in sources):
                raise ValueError(f"source is not a direct dependency of {step.id}")
        try:
            tuple(TopologicalSorter({step.id: step.after for step in self.steps}).static_order())
        except CycleError as exc:
            raise ValueError("workflow contains a dependency cycle") from exc
        return self
