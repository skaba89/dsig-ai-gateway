"""Opt-in ranking of trusted metadata only. Never return an answer from a similarity score.

Build scope server-side from authenticated identity, model revisions and an opaque digest
covering instructions, conversation, retrieval sources, parameters and policy. Rotate the
generation on invalidation. Recheck authorization and TTL at exact-cache lookup. Similarity
does not establish factual equivalence. No automatic chat integration.
"""
import math
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import islice


@dataclass(frozen=True)
class Scope:
    tenant: str
    app: str
    principal: str
    model_revision: str
    embedding_revision: str
    context_digest: str
    generation: str

    def __post_init__(self) -> None:
        for field in vars(self).values():
            if not isinstance(field, str) or not field.strip():
                raise ValueError("incomplete scope")


@dataclass(frozen=True)
class Candidate:
    scope: Scope
    lookup_id: str
    embedding: tuple[float, ...]
    expires_at: float


def _unit(vector: tuple[float, ...]) -> tuple[float, ...] | None:
    if not isinstance(vector, tuple) or not 1 <= len(vector) <= 4096:
        return None
    if any(type(x) not in (int, float) or not -1e100 <= x <= 1e100 for x in vector):
        return None
    norm = math.hypot(*vector)
    if norm < 1e-100:
        return None
    return tuple(x / norm for x in vector)


def _timestamp(value: object) -> bool:
    return type(value) in (float, int) and 0 <= value < 253402300800


def match_candidate(
    scope: Scope,
    query: tuple[float, ...],
    candidates: Iterable[Candidate],
    *,
    now: float,
    threshold: float,
    enabled: bool = False,
) -> str | None:
    """Return one opaque lookup ID from at most 128 prefiltered records, abstaining on ties."""
    if enabled is not True or not isinstance(scope, Scope):
        return None
    if not _timestamp(now) or type(threshold) not in (float, int) or not 0 < threshold <= 1:
        return None
    target = _unit(query)
    if target is None:
        return None
    best = -1.0
    selected = None
    for index, item in enumerate(islice(candidates, 129)):
        if index == 128:
            return None
        if item.scope != scope or not _timestamp(item.expires_at) or item.expires_at <= now:
            continue
        vector = _unit(item.embedding)
        if vector is None or len(vector) != len(target):
            continue
        score = min(1.0, math.fsum(x * y for x, y in zip(target, vector, strict=True)))
        if score < threshold:
            continue
        if score > best:
            best, selected = score, item.lookup_id
        elif score == best and selected != item.lookup_id:
            selected = None
    return selected
