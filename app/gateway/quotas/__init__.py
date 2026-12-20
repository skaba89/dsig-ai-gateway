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
si le tenant continue d'appeler. Les règlements connus mais non acquittés
sont rejoués par le même processus après reconnexion, sans double décompte.
Un processus tué conserve le décompte prudent ; aucun remboursement deviné.

Idempotence : une clé d'idempotence déjà vue pour ce tenant ne réserve rien
une seconde fois. Valkey indisponible : refus (503), jamais d'accès gratuit.
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Lock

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
MAX_PENDING_SETTLEMENTS = 1024
RECOVERY_BATCH = 16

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


# Les scripts Valkey sont sérialisés sur l'instance autonome. Un UUID de bail
# sert aussi de jeton de propriété. Les compteurs, le bail, l'idempotence et
# l'événement sont modifiés dans le même script de règlement.
# KEYS: compteurs (n), ensemble des baux, reçu de règlement, [idempotence].
# ARGV: n, lignes (montant, limite|-1, ttl), limite concurrence, now, ttl, UUID.
_RESERVE = """
local n = tonumber(ARGV[1])
local leases, receipt, idem, base = KEYS[n + 1], KEYS[n + 2], KEYS[n + 3], 1 + n * 3
local now, lease_ttl, lease = tonumber(ARGV[base + 2]), tonumber(ARGV[base + 3]), ARGV[base + 4]
if redis.call('GET', receipt) then return n + 4 end
local active = tonumber(redis.call('ZSCORE', leases, lease) or '0')
if active > now then return 0 end  -- réponse du premier EVAL éventuellement perdue
if idem then
  local owner = redis.call('GET', idem)
  if owner == 'confirmed' or (owner == '1' and redis.call('TTL', idem) > lease_ttl) then
    return n + 2
  end
  if owner then return n + 3 end
end
for i = 1, n do
  local amount = tonumber(ARGV[1 + (i-1)*3 + 1])
  local limit = tonumber(ARGV[1 + (i-1)*3 + 2])
  local raw = redis.call('GET', KEYS[i])
  local cur = tonumber(raw or '0')
  if not cur or (raw and raw ~= string.format('%.0f', cur)) or cur < 0
    or cur % 1 ~= 0 or amount < 0 or cur + amount > 9007199254740991 then
    return redis.error_reply('invalid quota counter')
  end
  if limit >= 0 and amount > 0 and cur + amount > limit then return i end
end
redis.call('ZREMRANGEBYSCORE', leases, '-inf', now)
if redis.call('ZCARD', leases) >= tonumber(ARGV[base + 1]) then return n + 1 end
redis.call('ZADD', leases, now + lease_ttl, lease)
redis.call('EXPIRE', leases, lease_ttl)
for i = 1, n do
  local amount = tonumber(ARGV[1 + (i-1)*3 + 1])
  local ttl = tonumber(ARGV[1 + (i-1)*3 + 3])
  if amount > 0 then
    redis.call('INCRBY', KEYS[i], amount)
    redis.call('EXPIRE', KEYS[i], ttl)
  end
end
if idem then redis.call('SET', idem, lease, 'EX', lease_ttl) end
return 0
"""

# KEYS: compteurs (n), baux, reçu, stream global, [idempotence].
# ARGV: n, UUID, now, action:empreinte, durée reçu, durée idempotence, maxlen,
#       puis n triplets (delta, réservation initiale, ttl), événement (paires k/v).
# 1=appliqué, 2=déjà appliqué, 0=bail absent/expiré (pas de mutation), -1=conflit.
_SETTLE = """
local n, lease, now, action = tonumber(ARGV[1]), ARGV[2], tonumber(ARGV[3]), ARGV[4]
local leases, receipt, stream, idem = KEYS[n + 1], KEYS[n + 2], KEYS[n + 3], KEYS[n + 4]
local old = redis.call('GET', receipt)
if old then
  if old == action then return 2 end
  return -1
end
local score = tonumber(redis.call('ZSCORE', leases, lease) or '0')
if score <= now then return 0 end
local owner = idem and redis.call('GET', idem)
local event_start = 8 + n * 3
-- Lua n'annule pas les écritures sur erreur. Valider types et bornes AVANT toute écriture.
for i = 1, n do
  local j = 8 + (i - 1) * 3
  local delta, reserved = tonumber(ARGV[j]), tonumber(ARGV[j + 1])
  local raw = redis.call('GET', KEYS[i])
  local cur = tonumber(raw or '0')
  if not cur or (raw and raw ~= string.format('%.0f', cur)) or cur % 1 ~= 0
    or cur < reserved or reserved + delta < 0 or cur + delta > 9007199254740991 then
    return redis.error_reply('invalid quota settlement counter')
  end
end
if event_start <= #ARGV then
  local kind = redis.call('TYPE', stream).ok
  if kind ~= 'none' and kind ~= 'stream' then return redis.error_reply('invalid quota event stream') end
  redis.call('XADD', stream, 'MAXLEN', '~', ARGV[7], '*', unpack(ARGV, event_start))
end
for i = 1, n do
  local j = 8 + (i - 1) * 3
  local delta, ttl = tonumber(ARGV[j]), tonumber(ARGV[j + 2])
  if delta ~= 0 then
    redis.call('INCRBY', KEYS[i], delta)
    if redis.call('TTL', KEYS[i]) == -1 then redis.call('EXPIRE', KEYS[i], ttl) end
  end
end
if owner == lease then
  if string.sub(action, 1, 7) == 'commit:' then
    redis.call('SET', idem, 'confirmed', 'EX', ARGV[6])
  else
    redis.call('DEL', idem)
  end
end
redis.call('ZREM', leases, lease)
redis.call('SET', receipt, action, 'EX', ARGV[5])
return 1
"""


def _period_bounds(period: str, now: datetime) -> tuple[str, int]:
    """Suffixe de clé et secondes restantes avant la fin de la période (UTC)."""
    if period == "day":
        end = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        return now.strftime("%Y%m%d"), int((end - now).total_seconds())
    nxt = (now.replace(day=28) + timedelta(days=4)).replace(day=1, hour=0, minute=0, second=0,
                                                            microsecond=0)
    return now.strftime("%Y%m"), int((nxt - now).total_seconds())


@dataclass(frozen=True)
class _Line:
    key: str
    counter: str
    amount: int
    limit: int | None
    ttl: int
    retry_after: int


@dataclass(frozen=True)
class _Settlement:
    principal: Principal
    lines: tuple[_Line, ...]
    lease: str
    idem: str | None
    action: str
    deltas: tuple[tuple[str, int], ...]
    event: tuple[tuple[str, str], ...] = ()
    uncertain_reserve: bool = False


class ValkeyQuotas:
    name = "valkey"

    def __init__(self, redis: Redis, book: PlanBook, clock=lambda: datetime.now(UTC)) -> None:
        self.r, self.book, self.clock = redis, book, clock
        self._reserve = redis.register_script(_RESERVE)
        self._settle = redis.register_script(_SETTLE)
        self._pending: dict[str, tuple[_Settlement, float]] = {}
        self._pending_lock = Lock()
        self._recovery_lock = Lock()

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

    def _receipt(self, principal: Principal, lease: str) -> str:
        return f"quota:{principal.tenant}:settled:{lease}"

    def _try_reserve(self, principal: Principal, lines: list[_Line], lease: str, idem: str | None) -> bool:
        argv: list[int] = [len(lines)]
        for ln in lines:
            argv += [ln.amount, -1 if ln.limit is None else ln.limit, ln.ttl]
        leases = [self._plan(principal).concurrency, int(self.clock().timestamp()), CONCURRENCY_TTL_S, lease]
        keys = [*(ln.key for ln in lines), self._leases(principal), self._receipt(principal, lease)]
        if idem:
            keys.append(idem)
        try:
            failed = int(self._reserve(keys=keys, args=[*argv, *leases]))
        except RedisError as exc:
            raise QuotaUnavailable() from exc
        if failed == len(lines) + 2:
            return False  # rejeu confirmé, le routeur des travaux vérifie la déduplication
        if failed == len(lines) + 3:
            raise QuotaExceeded("idempotency_in_progress", 5)
        if failed == len(lines) + 4:
            raise QuotaUnavailable()
        if failed > len(lines):
            raise QuotaExceeded("concurrency", 5)
        if failed:
            ln = lines[failed - 1]
            raise QuotaExceeded(ln.counter, ln.retry_after)
        return True

    def _adjust(self, settlement: _Settlement) -> bool:
        """Exécute/rejoue un règlement immuable ; seul le propriétaire du bail le termine."""
        principal, lines = settlement.principal, settlement.lines
        lease = settlement.lease
        keys = [*(ln.key for ln in lines), self._leases(principal), self._receipt(principal, lease), STREAM]
        if settlement.idem:
            keys.append(settlement.idem)
        payload = []
        deltas = dict(settlement.deltas)
        for ln in lines:
            payload += [deltas.get(ln.counter, 0), ln.amount, ln.ttl]
        for pair in settlement.event:
            payload.extend(pair)
        # Même action mais données différentes = conflit, jamais un succès de rejeu.
        fingerprint = hashlib.sha256(json.dumps([keys, payload], separators=(",", ":")).encode()).hexdigest()
        args = [len(lines), lease, int(self.clock().timestamp()), f"{settlement.action}:{fingerprint}",
                CONCURRENCY_TTL_S, 7 * 86_400, STREAM_MAXLEN, *payload]
        result = int(self._settle(keys=keys, args=args))
        if result == -1:
            raise RedisError("conflicting quota settlement")
        return result in (1, 2)

    def _remember(self, settlement: _Settlement) -> None:
        with self._pending_lock:
            now = time.monotonic()
            self._prune_pending(now)
            if settlement.lease in self._pending:
                return
            if len(self._pending) < MAX_PENDING_SETTLEMENTS:
                self._pending[settlement.lease] = (settlement, now + 2 * CONCURRENCY_TTL_S)
                return
        # Mémoire bornée : conserver le décompte prudent et la fin naturelle du bail.
        log.error("quota_recovery_capacity_exhausted")

    def _prune_pending(self, now: float) -> None:
        # Appelé sous verrou. Au-delà du délai maximal bail/reçu, aucune écriture
        # tardive n'est permise ; seule notre mémoire locale est libérée.
        for lease, (_, deadline) in list(self._pending.items()):
            if deadline <= now:
                self._pending.pop(lease, None)
                log.warning("quota_recovery_pending_expired")

    def _recover(self, principal: Principal) -> None:
        """Reconnexion opportuniste : au plus RECOVERY_BATCH règlements du tenant.

        Aucun balayage/destruction de baux d'une autre requête. Seuls les résultats
        explicitement connus par ce processus sont éligibles ; le TTL reste le filet.
        """
        if not self._recovery_lock.acquire(blocking=False):
            return
        try:
            with self._pending_lock:
                self._prune_pending(time.monotonic())
                batch = [s for s, _ in self._pending.values() if s.principal.tenant == principal.tenant]
            for settlement in batch[:RECOVERY_BATCH]:
                try:
                    settled = self._adjust(settlement)
                except RedisError:
                    break  # une prochaine interaction tentera la reconnexion
                if not settled and not settlement.uncertain_reserve:
                    log.warning("quota_recovery_expired_or_missing_lease")
                with self._pending_lock:
                    self._pending.pop(settlement.lease, None)
        finally:
            self._recovery_lock.release()

    def _complete(self, settlement: _Settlement) -> None:
        try:
            if not self._adjust(settlement) and not settlement.uncertain_reserve:
                # Un appel tardif ne peut pas ressusciter un bail expiré ni deviner
                # un remboursement. Le décompte initial est conservé.
                raise RedisError("quota lease no longer available")
        except RedisError:
            self._remember(settlement)
            raise

    # --- API du point d'extension ---------------------------------------------------
    @asynccontextmanager
    async def guard(self, principal: Principal, kind: str, units: int = 1,
                    idempotency_key: str | None = None,
                    estimate_tokens: int = 0) -> AsyncIterator[Reservation]:
        res = Reservation(kind=kind, units=units)
        await run_in_threadpool(self._recover, principal)
        idem = f"quota:{principal.tenant}:idem:{idempotency_key}" if idempotency_key else None
        lines = self._lines(principal, counter_for(kind), units, max(0, estimate_tokens))
        lease = uuid.uuid4().hex
        try:
            first = await run_in_threadpool(self._try_reserve, principal, lines, lease, idem)
        except QuotaExceeded:
            raise
        except BaseException:
            # Un EVAL de réservation peut avoir réussi sans réponse. Aucun travail
            # n'a commencé : une annulation de CE bail est sans risque.
            self._remember(self._refund(principal, lines, lease, idem, uncertain_reserve=True))
            raise
        if not first:
            res.units = 0
            yield res
            return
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

    @staticmethod
    def _refund(principal: Principal, lines: list[_Line], lease: str, idem: str | None,
                *, uncertain_reserve: bool = False) -> _Settlement:
        return _Settlement(principal, tuple(lines), lease, idem, "release",
                           tuple({ln.counter: -ln.amount for ln in lines}.items()),
                           uncertain_reserve=uncertain_reserve)

    def _release(self, principal: Principal, lines: list[_Line], lease: str, idem: str | None) -> None:
        try:
            self._complete(self._refund(principal, lines, lease, idem))
        except RedisError:
            # L'erreur d'origine prime. Le résultat connu sera rejoué, ou le TTL expirera.
            log.warning("quota_reservation_not_released")

    def _commit(self, principal: Principal, lines: list[_Line], lease: str, idem: str | None,
                res: Reservation, reserved_units: int, reserved_tokens: int) -> None:
        deltas = {"tokens_per_month": res.tokens - max(0, reserved_tokens)}
        unit_counter = next(ln.counter for ln in lines)
        deltas[unit_counter] = res.units - reserved_units
        event = {}
        if res.units or res.tokens:
            event = {"tenant": principal.tenant, "app": principal.app, "kind": res.kind,
                     "units": res.units, "tokens": res.tokens, "ts": f"{time.time():.3f}"}
            event.update({k: v for k, v in res.meta.items() if k in {"model", "prompt_version",
                                                                      "request_id", "pages"}})
        self._complete(_Settlement(principal, tuple(lines), lease, idem, "commit", tuple(deltas.items()),
                                   tuple((k, str(v)) for k, v in event.items())))

    def usage(self, principal: Principal) -> UsageView:
        self._recover(principal)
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
