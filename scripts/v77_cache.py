"""Offline curated FAQ only. Call after auth and quota checks, never with chat data."""

import json
import time
from dataclasses import asdict

from gateway.queue.cache import TenantCache
from gateway.queue.semantic import Candidate, Scope, match_candidate
from redis.exceptions import RedisError


class PublicFAQ:
    """One bounded trusted snapshot per worker. Replace on any policy/catalog change."""

    def __init__(self, cache: TenantCache, items: tuple[Candidate, ...], threshold: float = 0.99):
        if len(items) > 128 or not 0.95 <= threshold <= 1:
            raise ValueError("invalid index")
        self.cache = cache
        self.items = items
        self.threshold = threshold

    @staticmethod
    def key(scope: Scope, question: str) -> str:
        return json.dumps([asdict(scope), question], sort_keys=True)

    def lookup(
        self,
        scope: Scope,
        question: str,
        vector: tuple[float, ...],
        allowed: dict[str, str],
        *,
        semantic: bool = False,
    ) -> str | None:
        """allowed maps current approved paraphrases to immutable public answer IDs."""
        answer = allowed.get(question)
        if not answer:
            return None

        def read(q: str) -> str | None:
            value = self.cache.get(scope.tenant, "v77_public", self.key(scope, q))
            if isinstance(value, dict) and value.get("id") == answer and isinstance(value.get("text"), str):
                expiry = value.get("expires")
                if isinstance(expiry, (float, int)) and time.time() < expiry <= time.time() + 3600:
                    return value["text"]
            return None

        try:
            exact = read(question)
            if exact or semantic is not True:
                return exact
            candidate = match_candidate(
                scope, vector, self.items, now=time.time(), threshold=self.threshold, enabled=True
            )
            if candidate and allowed.get(candidate) == answer:
                return read(candidate)
        except (RedisError, ValueError, OSError):
            return None
        return None
