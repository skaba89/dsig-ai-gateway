"""V12 — quotas et abonnements, appliqués de façon stricte sur Valkey.

Principe : **réserver avant, confirmer après**.

1. ``guard`` réserve atomiquement (script Lua) toutes les unités concernées
   (requêtes, documents, travaux, tokens estimés, concurrence) au niveau du
   tenant ET de l'application. Si une seule limite serait dépassée, rien n'est
   réservé et l'appel est refusé (429 ``quota_exceeded``) avant tout travail.
2. En cas de succès, les tokens réservés sont corrigés par les tokens
   réellement consommés et un évènement d'usage est ajouté au flux
   ``usage:events`` (sans aucun contenu client).
3. En cas d'échec, toute la réservation est rendue : un appel en erreur ne
   consomme rien.

Concurrence : chaque appel en cours détient un bail daté. Un bail jamais rendu
(processus tué, Valkey coupé) expire seul au bout de ``CONCURRENCY_TTL_S``, même
si le tenant continue d'appeler.

Idempotence : une clé d'idempotence déjà vue pour ce tenant ne réserve rien
une seconde fois. Valkey indisponible : refus (503), jamais d'accès gratuit.
"""
from __future__ import annotations

import json
import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import anyio
from redis import Redis
from redis.exceptions import RedisError
from starlette.concurrency import run_in_threadpool

from ..contracts import Principal
from ..contracts.admin import QuotaLimit, UsageView
from ..quota import QuotaExceeded, Reservation

log = logging.getLogger("dsig.gateway.quotas")
DEFAULT_PLANS = Path(__file__).with_name("plans.json")
STREAM = "usage:events"
STREAM_MAXLEN = 200_000
CONCURRENCY_TTL_S = 900  # filet de sécurité si un processus meurt pendant un appel

# Compteur alimenté par chaque type d'appel.
KIND_COUNTER = {"chat": "requests_per_day", "rag_query": "rag_queries_per_day",
                "document": "documents_per_month", "rag_ingest": "documents_per_month"}
PERIOD = {"requests_per_day": "day", "rag_queries_per_day": "day", "jobs_per_day": "day",
          "documents_per_month": "month", "tokens_per_month": "month"}
COUNTERS = tuple(PERIOD)


class QuotaUnavailable(Exception):
    """Valkey injoignable : les quotas ne peuvent pas être garantis."""


def counter_for(kind: str) -> str:
    return "jobs_per_day" if kind.startswith("job:") else KIND_COUNTER[kind]


@dataclass(frozen=True)
class Plan:
    name: str
    limits: dict[str, int | None]
    concurrency: int
    max_document_mib: int
    job_priority_floor: int


@dataclass
class Assignment:
    plan: str
    apps: dict[str, dict[str, int]] = field(default_factory=dict)


class PlanBook:
    """Plans + affectations tenant -> plan (+ plafonds par application)."""

    def __init__(self, data: dict) -> None:
        self.plans = {n: Plan(name=n, limits={c: p["limits"].get(c) for c in COUNTERS},
                              concurrency=int(p["concurrency"]),
                              max_document_mib=int(p["max_document_mib"]),
                              job_priority_floor=int(p["job_priority_floor"]))
                      for n, p in data["plans"].items()}
        self.default = data.get("default_plan")
        if self.default is not None and self.default not in self.plans:
            raise ValueError(f"plan par défaut inconnu : {self.default}")
        self.assignments = {}
        for tenant, a in data.get("assignments", {}).items():
            if a["plan"] not in self.plans:
                raise ValueError(f"plan inconnu pour {tenant} : {a['plan']}")
            for app, caps in a.get("apps", {}).items():
                unknown = set(caps) - set(COUNTERS)
                if unknown:
                    raise ValueError(f"compteur inconnu pour {tenant}/{app} : {sorted(unknown)}")
            self.assignments[tenant] = Assignment(a["plan"], a.get("apps", {}))

    @classmethod
    def load(cls, path: Path | None) -> PlanBook:
        return cls(json.loads((path or DEFAULT_PLANS).read_text("utf-8")))

    def plan_for(self, tenant: str) -> Plan | None:
        a = self.assignments.get(tenant)
        name = a.plan if a else self.default
        return self.plans.get(name) if name else None

    def app_caps(self, tenant: str, app: str) -> dict[str, int]:
        a = self.assignments.get(tenant)
        return dict(a.apps.get(app, {})) if a else {}


# Réservation atomique : vérifie TOUTES les limites puis incrémente TOUT, ou rien.
# KEYS[1..n] : compteurs, KEYS[n+1] : baux de concurrence (membre = appel, score = expiration).
# ARGV : n, puis pour chaque compteur (montant, limite|-1, ttl), puis (limite, maintenant, ttl, appel).
_RESERVE = """
local n = tonumber(ARGV[1])
for i = 1, n do
  local amount = tonumber(ARGV[1 + (i-1)*3 + 1])
  local limit = tonumber(ARGV[1 + (i-1)*3 + 2])
  if limit >= 0 and amount > 0 then
    local cur = tonumber(redis.call('GET', KEYS[i]) or '0')
    if cur + amount > limit then return i end
  end
end
local leases, base = KEYS[n + 1], 1 + n * 3
local now, lease_ttl = tonumber(ARGV[base + 2]), tonumber(ARGV[base + 3])
redis.call('ZREMRANGEBYSCORE', leases, '-inf', now)
if redis.call('ZCARD', leases) >= tonumber(ARGV[base + 1]) then return n + 1 end
redis.call('ZADD', leases, now + lease_ttl, ARGV[base + 4])
redis.call('EXPIRE', leases, lease_ttl)
for i = 1, n do
  local amount = tonumber(ARGV[1 + (i-1)*3 + 1])
  local ttl = tonumber(ARGV[1 + (i-1)*3 + 3])
  if amount > 0 then
    redis.call('INCRBY', KEYS[i], amount)
    redis.call('EXPIRE', KEYS[i], ttl)
  end
end
return 0
"""


def _period_bounds(period: str, now: datetime) -> tuple[str, int]:
    """Suffixe de clé et secondes restantes avant la fin de la période (UTC)."""
    if period == "day":
        end = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        return now.strftime("%Y%m%d"), int((end - now).total_seconds())
    nxt = (now.replace(day=28) + timedelta(days=4)).replace(day=1, hour=0, minute=0, second=0,
                                                            microsecond=0)
    return now.strftime("%Y%m"), int((nxt - now).total_seconds())


@dataclass
class _Line:
    key: str
    counter: str
    amount: int
    limit: int | None
    ttl: int
    retry_after: int


class ValkeyQuotas:
    name = "valkey"

    def __init__(self, redis: Redis, book: PlanBook, clock=lambda: datetime.now(UTC)) -> None:
        self.r, self.book, self.clock = redis, book, clock
        self._reserve = redis.register_script(_RESERVE)

    # --- règles du plan -----------------------------------------------------
    def _plan(self, principal: Principal) -> Plan:
        plan = self.book.plan_for(principal.tenant)
        if plan is None:
            raise QuotaExceeded("no_plan", 86_400)
        return plan

    def priority_floor(self, principal: Principal) -> int:
        return self._plan(principal).job_priority_floor

    def max_document_bytes(self, principal: Principal) -> int | None:
        return self._plan(principal).max_document_mib * 1024 * 1024

    # --- calcul des lignes à réserver ------------------------------------------
    def _lines(self, principal: Principal, counter: str, units: int, tokens: int) -> list[_Line]:
        plan = self._plan(principal)
        caps = self.book.app_caps(principal.tenant, principal.app)
        now = self.clock()
        out = []
        for name, amount in ((counter, units), ("tokens_per_month", tokens)):
            suffix, remaining = _period_bounds(PERIOD[name], now)
            ttl = remaining + 86_400
            base = f"quota:{principal.tenant}"
            out.append(_Line(f"{base}:{name}:{suffix}", name, amount, plan.limits.get(name), ttl,
                             remaining))
            out.append(_Line(f"{base}:app:{principal.app}:{name}:{suffix}", name, amount,
                             caps.get(name), ttl, remaining))
        return out

    def _leases(self, principal: Principal) -> str:
        return f"quota:{principal.tenant}:leases"

    def _try_reserve(self, principal: Principal, lines: list[_Line], lease: str) -> None:
        argv: list[int] = [len(lines)]
        for ln in lines:
            argv += [ln.amount, -1 if ln.limit is None else ln.limit, ln.ttl]
        leases = [self._plan(principal).concurrency, int(self.clock().timestamp()), CONCURRENCY_TTL_S, lease]
        try:
            failed = int(self._reserve(keys=[*(ln.key for ln in lines), self._leases(principal)],
                                       args=[*argv, *leases]))
        except RedisError as exc:
            raise QuotaUnavailable() from exc
        if failed > len(lines):
            raise QuotaExceeded("concurrency", 5)
        if failed:
            ln = lines[failed - 1]
            raise QuotaExceeded(ln.counter, ln.retry_after)

    def _adjust(self, principal: Principal, lines: list[_Line], lease: str, deltas: dict[str, int]) -> None:
        pipe = self.r.pipeline()
        pipe.zrem(self._leases(principal), lease)
        for ln in lines:
            d = deltas.get(ln.counter, 0)
            if d:
                pipe.incrby(ln.key, d)
        pipe.execute()

    # --- API du point d'extension ---------------------------------------------------
    @asynccontextmanager
    async def guard(self, principal: Principal, kind: str, units: int = 1,
                    idempotency_key: str | None = None,
                    estimate_tokens: int = 0) -> AsyncIterator[Reservation]:
        res = Reservation(kind=kind, units=units)
        idem = None
        if idempotency_key:
            idem = f"quota:{principal.tenant}:idem:{idempotency_key}"
            try:
                # Durée courte tant que l'appel n'est pas confirmé : si Valkey tombe entre-temps,
                # la clé ne doit pas faire passer les reprises pour des rejeux gratuits pendant 7 jours.
                first = await run_in_threadpool(self.r.set, idem, "1", nx=True, ex=CONCURRENCY_TTL_S)
            except RedisError as exc:
                raise QuotaUnavailable() from exc
            if not first:
                # Rejeu : déjà compté lors du premier appel.
                res.units = 0
                yield res
                return
        lines = self._lines(principal, counter_for(kind), units, max(0, estimate_tokens))
        lease = uuid.uuid4().hex
        try:
            await run_in_threadpool(self._try_reserve, principal, lines, lease)
        except BaseException:
            if idem:
                await self._finish(self._forget, idem)
            raise
        try:
            yield res
        except BaseException:
            # Une réponse partielle a déjà livré du contenu : décompte prudent.
            # Les autres échecs conservent le remboursement historique.
            if res.charge_on_failure:
                try:
                    await self._finish(
                        self._commit, principal, lines, lease, idem, res, units, estimate_tokens)
                except RedisError:
                    log.warning("quota_partial_commit_unavailable")
            else:
                await self._finish(self._release, principal, lines, lease, idem)
            raise
        try:
            await self._finish(self._commit, principal, lines, lease, idem, res, units, estimate_tokens)
        except RedisError as exc:
            # La réservation reste décomptée : jamais d'accès gratuit.
            raise QuotaUnavailable() from exc

    @staticmethod
    async def _finish(func, *args) -> None:
        """Termine l'écriture même si l'appel est annulé (client parti, délai dépassé)."""
        with anyio.CancelScope(shield=True):
            await run_in_threadpool(func, *args)

    def _forget(self, idem: str) -> None:
        try:
            self.r.delete(idem)
        except RedisError:
            log.warning("quota_idempotency_not_released")

    def _release(self, principal: Principal, lines: list[_Line], lease: str, idem: str | None) -> None:
        try:
            self._adjust(principal, lines, lease, {ln.counter: -ln.amount for ln in lines})
        except RedisError:
            # L'erreur d'origine prime ; le bail expirera seul et le décompte reste prudent.
            log.warning("quota_reservation_not_released")
        if idem:
            self._forget(idem)

    def _commit(self, principal: Principal, lines: list[_Line], lease: str, idem: str | None,
                res: Reservation, reserved_units: int, reserved_tokens: int) -> None:
        deltas = {"tokens_per_month": res.tokens - max(0, reserved_tokens)}
        unit_counter = next(ln.counter for ln in lines)
        deltas[unit_counter] = res.units - reserved_units
        self._adjust(principal, lines, lease, deltas)
        if idem:
            self.r.expire(idem, 7 * 86_400)
        if res.units or res.tokens:
            event = {"tenant": principal.tenant, "app": principal.app, "kind": res.kind,
                     "units": res.units, "tokens": res.tokens, "ts": f"{time.time():.3f}"}
            event.update({k: v for k, v in res.meta.items() if k in {"model", "prompt_version",
                                                                      "request_id", "pages"}})
            self.r.xadd(STREAM, event, maxlen=STREAM_MAXLEN, approximate=True)

    def usage(self, principal: Principal) -> UsageView:
        plan = self._plan(principal)
        caps = self.book.app_caps(principal.tenant, principal.app)
        now = self.clock()
        limits = []
        for name in COUNTERS:
            suffix, _ = _period_bounds(PERIOD[name], now)
            used = int(self.r.get(f"quota:{principal.tenant}:{name}:{suffix}") or 0)
            limits.append(QuotaLimit(counter=name, period=PERIOD[name], limit=plan.limits.get(name),
                                     used=max(0, used)))
            if name in caps:
                app_used = int(self.r.get(
                    f"quota:{principal.tenant}:app:{principal.app}:{name}:{suffix}") or 0)
                limits.append(QuotaLimit(counter=f"app:{name}", period=PERIOD[name],
                                         limit=caps[name], used=max(0, app_used)))
        limits.append(QuotaLimit(counter="concurrency", period="instant", limit=plan.concurrency,
                                 used=int(self.r.zcount(self._leases(principal), f"({now.timestamp()}",
                                                        "+inf"))))
        return UsageView(tenant=principal.tenant, app=principal.app, plan=plan.name, limits=limits)
