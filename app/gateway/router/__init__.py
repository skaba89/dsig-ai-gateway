"""V11 — routeur de modèles local.

Responsabilités :
* registre des modèles (config/models.json) et inventaire de leurs capacités ;
* santé du moteur (Ollama) mise en cache, sans tâche de fond ;
* choix du modèle selon la tâche ET la mémoire disponible de l'hôte ;
* disjoncteur par modèle (échecs consécutifs -> ouvert, puis demi-ouvert) ;
* au plus ``MAX_ATTEMPTS`` tentatives, jamais deux fois sur le même modèle ;
* repli **local uniquement** : la chaîne ``fallback`` ne référence que des
  modèles du registre, tous servis par le moteur local. Il n'existe aucun
  moteur distant : un nom de moteur inconnu est refusé au chargement.

Un modèle explicitement demandé par l'appelant n'est jamais remplacé par un
autre : le repli ne s'applique qu'au modèle par défaut de la tâche.
"""
from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from ..contracts.admin import BreakerState, EngineState, ModelInfo, ModelList
from ..llm import Completion, ModelUnavailable, OllamaClient, StreamChunk
from ..resources import EngineMemory

DEFAULT_REGISTRY = Path(__file__).with_name("models.json")
LOCAL_ENGINES = {"ollama"}
MAX_ATTEMPTS = 2
HEALTH_TTL_S = 30.0


class NoRoute(Exception):
    """Aucun modèle utilisable pour cette tâche (désactivé, disjoncté, absent ou trop gros)."""

    def __init__(self, task: str, reasons: dict[str, str]) -> None:
        super().__init__(task)
        self.task = task
        self.reasons = reasons


@dataclass
class ModelSpec:
    name: str
    engine: str
    tasks: list[str]
    licence: str
    memory_mib: int
    enabled: bool = True
    fallback: str | None = None
    default_for: list[str] = field(default_factory=list)


class Breaker:
    def __init__(self, threshold: int = 3, cooldown_s: float = 30.0,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.threshold, self.cooldown_s, self.clock = threshold, cooldown_s, clock
        self.failures = 0
        self.opened_at: float | None = None

    @property
    def state(self) -> BreakerState:
        if self.opened_at is None:
            return BreakerState.CLOSED
        if self.clock() - self.opened_at >= self.cooldown_s:
            return BreakerState.HALF_OPEN
        return BreakerState.OPEN

    def allows(self) -> bool:
        return self.state is not BreakerState.OPEN

    def success(self) -> None:
        self.failures, self.opened_at = 0, None

    def failure(self) -> None:
        self.failures += 1
        # En demi-ouvert, un seul échec rouvre ; sinon, il faut atteindre le seuil.
        if self.opened_at is not None or self.failures >= self.threshold:
            self.opened_at = self.clock()


def load_registry(path: Path | None, allowed: tuple[str, ...], default_model: str) -> dict[str, ModelSpec]:
    """Registre = fichier JSON ; à défaut, une entrée par modèle autorisé (compatibilité V0.1)."""
    if path is not None and path.exists():
        raw = json.loads(path.read_text("utf-8"))["models"]
        specs = {m["name"]: ModelSpec(**m) for m in raw}
    else:
        specs = {m: ModelSpec(name=m, engine="ollama", tasks=["chat", "rag_answer"],
                              licence="voir docs/LICENSES.md", memory_mib=0) for m in allowed}
    for s in specs.values():
        if s.engine not in LOCAL_ENGINES:
            raise ValueError(f"moteur non local refusé : {s.name} -> {s.engine}")
        if s.fallback is not None and s.fallback not in specs:
            raise ValueError(f"repli inconnu : {s.name} -> {s.fallback}")
        # AI_ALLOWED_MODELS reste la liste blanche finale.
        s.enabled = s.enabled and s.name in allowed
    return specs


def host_headroom_mib(meminfo: Path = Path("/proc/meminfo")) -> int | None:
    """MemAvailable de l'hôte en Mio (None si illisible, ex. hors Linux)."""
    try:
        for line in meminfo.read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


class ModelRouter:
    def __init__(self, ollama: OllamaClient, specs: dict[str, ModelSpec], default_model: str,
                 metrics=None, reserve_mib: int = 1024,
                 headroom: Callable[[], int | None] = host_headroom_mib,
                 clock: Callable[[], float] = time.monotonic,
                 engine_memory: Callable[[], EngineMemory | None] | None = None) -> None:
        self.ollama, self.specs, self.default_model = ollama, specs, default_model
        self.metrics, self.reserve_mib, self.headroom, self.clock = metrics, reserve_mib, headroom, clock
        self.engine_memory = engine_memory
        self.breakers = {name: Breaker(clock=clock) for name in specs}
        self._installed: set[str] | None = None
        self._loaded: set[str] = set()
        self._checked_at = -HEALTH_TTL_S

    # --- santé du moteur --------------------------------------------------
    async def engine_state(self, force: bool = False) -> EngineState:
        if force or self.clock() - self._checked_at >= HEALTH_TTL_S:
            self._checked_at = self.clock()
            try:
                self._installed = await self.ollama.installed_models()
            except (httpx.HTTPError, ValueError, KeyError):
                self._installed = None
        return EngineState.DOWN if self._installed is None else EngineState.UP

    # --- choix ----------------------------------------------------------------
    def default_for(self, task: str) -> str:
        for s in self.specs.values():
            if task in s.default_for and s.enabled:
                return s.name
        return self.default_model

    def _rejection(self, spec: ModelSpec, task: str) -> str | None:
        if not spec.enabled:
            return "disabled"
        if task not in spec.tasks:
            return "task_unsupported"
        if not self.breakers[spec.name].allows():
            return "breaker_open"
        if self._installed is not None and spec.name not in self._installed:
            return "not_installed"
        incremental = 0 if spec.name in self._loaded else spec.memory_mib
        free = self.headroom()
        if free is not None and free < self.reserve_mib + incremental:
            return "insufficient_memory"
        if self.engine_memory is not None:
            engine = self.engine_memory()
            if engine is None or free is None:
                return "memory_observation_unavailable"
            if ((engine.limit_mib is not None and spec.memory_mib > engine.limit_mib)
                    or (engine.available_mib is not None and incremental > engine.available_mib)):
                return "insufficient_engine_memory"
        return None

    def candidates(self, task: str, requested: str | None) -> tuple[list[str], dict[str, str]]:
        start = requested or self.default_for(task)
        if start not in self.specs:
            raise NoRoute(task, {start: "unknown_model"})
        chain, seen = [], set()
        name: str | None = start
        while name is not None and name not in seen:
            seen.add(name)
            chain.append(name)
            # Modèle explicitement demandé : pas de substitution silencieuse.
            name = None if requested else self.specs[name].fallback
        usable, reasons = [], {}
        for n in chain:
            why = self._rejection(self.specs[n], task)
            if why:
                reasons[n] = why
            else:
                usable.append(n)
        return usable[:MAX_ATTEMPTS], reasons

    async def _refresh_residency(self) -> None:
        # A previous response alone cannot prove residency after keep-alive expiry,
        # another model load, or an Ollama restart.
        try:
            self._loaded = await self.ollama.loaded_models()
        except (httpx.HTTPError, AttributeError, KeyError, TypeError, ValueError):
            self._loaded.clear()

    def _count(self, task: str, model: str, reason: str) -> None:
        if self.metrics is not None:
            self.metrics.route_decisions.labels(task, model, reason).inc()

    async def _eligible(self, task: str, requested: str | None) -> list[str]:
        await self.engine_state()
        observed = bool(self._loaded) or self.engine_memory is not None
        if observed:
            await self._refresh_residency()
        usable, reasons = self.candidates(task, requested)
        if not observed and "insufficient_memory" in reasons.values():
            # Passerelle redemarree : le modele est peut-etre deja resident et ne coute plus rien.
            await self._refresh_residency()
            usable, reasons = self.candidates(task, requested)
        for model, why in reasons.items():
            self._count(task, model, why)
        if not usable:
            raise NoRoute(task, reasons)
        return usable

    async def stream(self, task: str, messages: list[dict[str, str]], max_tokens: int,
                     requested: str | None = None) -> AsyncIterator[tuple[str, StreamChunk]]:
        """Never retry a streamed response: a retry could duplicate partial output."""
        model = (await self._eligible(task, requested))[0]
        breaker = self.breakers[model]
        try:
            async with aclosing(self.ollama.stream_chat(model, messages, max_tokens)) as chunks:
                async for chunk in chunks:
                    if chunk.completion is not None:
                        breaker.success()
                        self._loaded = {model}
                        self._gauge(model)
                        self._count(task, model, "primary")
                    yield model, chunk
        except ModelUnavailable:
            breaker.failure()
            self._gauge(model)
            self._count(task, model, "failed")
            raise

    async def complete(self, task: str, messages: list[dict[str, str]], max_tokens: int,
                       requested: str | None = None,
                       json_schema: dict | None = None) -> tuple[str, Completion]:
        usable = await self._eligible(task, requested)
        last: Exception | None = None
        for i, model in enumerate(usable):
            if i:
                await self._refresh_residency()
                why = self._rejection(self.specs[model], task)
                if why:
                    self._count(task, model, why)
                    continue
            breaker = self.breakers[model]
            try:
                out = (await self.ollama.chat(model, messages, max_tokens, json_schema)
                       if json_schema is not None
                       else await self.ollama.chat(model, messages, max_tokens))
            except ModelUnavailable as exc:
                breaker.failure()
                self._gauge(model)
                self._count(task, model, "failed")
                last = exc
                continue
            breaker.success()
            self._loaded = {model}  # Encourage une nouvelle observation au prochain appel.
            self._gauge(model)
            self._count(task, model, "fallback" if i else "primary")
            return model, out
        raise ModelUnavailable(str(last))

    def _gauge(self, model: str) -> None:
        if self.metrics is not None:
            self.metrics.breaker_open.labels(model).set(
                0 if self.breakers[model].state is BreakerState.CLOSED else 1)

    # --- inventaire -----------------------------------------------------------
    async def inventory(self) -> ModelList:
        state = await self.engine_state()
        return ModelList(
            engine_state=state, default_model=self.default_model,
            models=[ModelInfo(name=s.name, engine=s.engine, tasks=s.tasks, licence=s.licence,
                              memory_mib=s.memory_mib, enabled=s.enabled,
                              installed=None if self._installed is None else s.name in self._installed,
                              breaker=self.breakers[s.name].state, fallback=s.fallback)
                    for s in self.specs.values()])
