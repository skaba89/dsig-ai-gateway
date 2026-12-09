"""V04 : file de travaux sur Valkey (protocole Redis).

Garanties :
- priorite 0 (urgent) a 9, FIFO strict a priorite egale (compteur atomique) ;
- idempotence : meme (tenant, idempotency_key) => meme job ;
- deduplication : meme (tenant, type, payload) non termine => meme job ;
- bail de traitement : un worker mort libere son job a l'expiration du bail ;
- retries avec backoff exponentiel, puis Dead Letter Queue ;
- annulation (immediate si en file, cooperative si en cours) ;
- expiration : un job non demarre avant ``expires_at`` part en DLQ ;
- isolation : toute lecture/annulation verifie le tenant ; un job d'un
  autre tenant est indiscernable d'un job inexistant ;
- plafond de jobs actifs par tenant (equite sur un VPS partage).

Les transitions d'etat sont atomiques (scripts Lua) ; seul le worker
titulaire du bail peut terminer un job.
"""
from __future__ import annotations

import hashlib
import json
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from redis import Redis

from ..contracts import JobCreate, JobStatus, JobType, JobView

_CLAIM = """
local best_id, best_score, best_key
for i = 1, #KEYS - 1 do
  local r = redis.call('ZRANGE', KEYS[i], 0, 0, 'WITHSCORES')
  if r[1] and (best_score == nil or tonumber(r[2]) < best_score) then
    best_id = r[1]; best_score = tonumber(r[2]); best_key = KEYS[i]
  end
end
if not best_id then return false end
redis.call('ZREM', best_key, best_id)
local jk = ARGV[4] .. 'job:' .. best_id
redis.call('HSET', jk, 'status', 'running', 'worker', ARGV[3], 'updated_at', ARGV[1])
redis.call('HINCRBY', jk, 'attempts', 1)
redis.call('ZADD', KEYS[#KEYS], tonumber(ARGV[1]) + tonumber(ARGV[2]), best_id)
return best_id
"""

# KEYS: job, leases, active, dedup, ready, delayed
# ARGV: expected_status ('*' = any non terminal), worker ('' = any), new_status,
#       now_ms, field_json, terminal_ttl_s, id, retry_due_ms ('' = none)
_TRANSITION = """
local st = redis.call('HGET', KEYS[1], 'status')
if not st then return 'missing' end
if st == 'succeeded' or st == 'cancelled' or st == 'dead_lettered' then return 'terminal' end
if ARGV[1] ~= '*' and st ~= ARGV[1] then return 'state' end
if ARGV[2] ~= '' and redis.call('HGET', KEYS[1], 'worker') ~= ARGV[2] then return 'lease' end
local fields = cjson.decode(ARGV[5])
for k, v in pairs(fields) do redis.call('HSET', KEYS[1], k, v) end
redis.call('HSET', KEYS[1], 'status', ARGV[3], 'updated_at', ARGV[4])
redis.call('ZREM', KEYS[2], ARGV[7])
redis.call('ZREM', KEYS[5], ARGV[7])
redis.call('ZREM', KEYS[6], ARGV[7])
if ARGV[3] == 'succeeded' or ARGV[3] == 'cancelled' or ARGV[3] == 'dead_lettered' then
  redis.call('SREM', KEYS[3], ARGV[7])
  local dk = redis.call('HGET', KEYS[1], 'dedup_key')
  if dk and dk ~= '' and redis.call('GET', dk) == ARGV[7] then redis.call('DEL', dk) end
  redis.call('EXPIRE', KEYS[1], tonumber(ARGV[6]))
end
if ARGV[8] ~= '' then redis.call('ZADD', KEYS[6], tonumber(ARGV[8]), ARGV[7]) end
return 'ok'
"""


class QueueFull(Exception):
    pass


def _now_ms() -> int:
    return int(time.time() * 1000)


class JobQueue:
    def __init__(self, redis: Redis, prefix: str = "dsig:", lease_ms: int = 300_000,
                 max_active_per_tenant: int = 20, backoff_base_ms: int = 5_000,
                 backoff_max_ms: int = 300_000, terminal_ttl_s: int = 86_400,
                 clock: Callable[[], int] = _now_ms) -> None:
        self.r = redis
        self.p = prefix
        self.lease_ms = lease_ms
        self.max_active = max_active_per_tenant
        self.backoff_base_ms = backoff_base_ms
        self.backoff_max_ms = backoff_max_ms
        self.terminal_ttl_s = terminal_ttl_s
        self.now = clock
        self._claim = redis.register_script(_CLAIM)
        self._transition = redis.register_script(_TRANSITION)

    # --- cles ---------------------------------------------------------------
    def _job(self, jid: str) -> str:
        return f"{self.p}job:{jid}"

    def _ready(self, jtype: str) -> str:
        return f"{self.p}ready:{jtype}"

    def _active(self, tenant: str) -> str:
        return f"{self.p}active:{tenant}"

    @property
    def _leases(self) -> str:
        return f"{self.p}leases"

    @property
    def _delayed(self) -> str:
        return f"{self.p}delayed"

    @property
    def dlq(self) -> str:
        return f"{self.p}dlq"

    def _score(self, priority: int) -> int:
        # Compteur atomique (pas l'horloge) : FIFO strict meme pour deux jobs
        # crees dans la meme milliseconde, et sur plusieurs instances.
        return priority * 10**13 + int(self.r.incr(f"{self.p}seq"))

    # --- producteur -----------------------------------------------------------
    def enqueue(self, tenant: str, req: JobCreate) -> tuple[JobView, bool]:
        """Retourne (job, cree). ``cree`` est faux pour un rejeu idempotent/duplique."""
        now = self.now()
        jid = uuid.uuid4().hex
        payload = json.dumps(req.payload, sort_keys=True, separators=(",", ":"))
        dedup_key = (f"{self.p}dedup:{tenant}:{req.type.value}:"
                     f"{hashlib.sha256(payload.encode()).hexdigest()}")
        idem_key = f"{self.p}idem:{tenant}:{req.idempotency_key}" if req.idempotency_key else None
        if idem_key:
            existing = self.r.get(idem_key)
            if existing and (job := self.get(tenant, existing.decode())):
                return job, False
        existing = self.r.get(dedup_key)
        if existing and (job := self.get(tenant, existing.decode())) and not job.status.terminal:
            if idem_key:
                self.r.set(idem_key, job.id, ex=req.ttl_seconds, nx=True)
            return job, False
        if self.r.scard(self._active(tenant)) >= self.max_active:
            # Purge des entrees dont le job a expire, avant de refuser.
            for member in self.r.smembers(self._active(tenant)):
                if not self.r.exists(self._job(member.decode())):
                    self.r.srem(self._active(tenant), member)
            if self.r.scard(self._active(tenant)) >= self.max_active:
                raise QueueFull(tenant)
        if idem_key and not self.r.set(idem_key, jid, ex=req.ttl_seconds, nx=True):
            # Course entre deux requetes identiques : le gagnant fait foi.
            winner = self.r.get(idem_key)
            if winner and (job := self.get(tenant, winner.decode())):
                return job, False
        pipe = self.r.pipeline(transaction=True)
        pipe.hset(self._job(jid), mapping={
            "id": jid, "tenant": tenant, "type": req.type.value, "status": "queued",
            "priority": req.priority, "attempts": 0, "max_attempts": req.max_attempts,
            "payload": payload, "created_at": now, "updated_at": now,
            "expires_at": now + req.ttl_seconds * 1000, "dedup_key": dedup_key,
            "cancel_requested": 0, "worker": "", "result": "", "error": "",
        })
        pipe.expire(self._job(jid), req.ttl_seconds + self.terminal_ttl_s)
        pipe.set(dedup_key, jid, ex=req.ttl_seconds, nx=True)
        pipe.sadd(self._active(tenant), jid)
        pipe.zadd(self._ready(req.type.value), {jid: self._score(req.priority)})
        pipe.execute()
        return self.get(tenant, jid), True  # type: ignore[return-value]

    # --- lecture ----------------------------------------------------------------
    def _raw(self, jid: str) -> dict[str, str] | None:
        data = self.r.hgetall(self._job(jid))
        return {k.decode(): v.decode() for k, v in data.items()} if data else None

    def get(self, tenant: str, jid: str) -> JobView | None:
        if not jid.isalnum() or len(jid) > 64:
            return None
        d = self._raw(jid)
        if not d or d["tenant"] != tenant:
            return None  # pas de fuite d'existence entre tenants
        ts = lambda ms: datetime.fromtimestamp(int(ms) / 1000, UTC)  # noqa: E731
        return JobView(
            id=d["id"], tenant=d["tenant"], type=JobType(d["type"]), status=JobStatus(d["status"]),
            priority=int(d["priority"]), attempts=int(d["attempts"]),
            max_attempts=int(d["max_attempts"]), created_at=ts(d["created_at"]),
            updated_at=ts(d["updated_at"]),
            result=json.loads(d["result"]) if d.get("result") else None,
            error=d.get("error") or None,
        )

    def active_jobs(self, tenant: str, limit: int = 100) -> list[JobView]:
        """Travaux non terminés du tenant (V21). Les terminés ne sont plus indexés."""
        jids = sorted(m.decode() for m in self.r.smembers(self._active(tenant)))
        views = [v for jid in jids if (v := self.get(tenant, jid)) is not None]
        return sorted(views, key=lambda v: v.created_at, reverse=True)[:limit]

    # --- transitions ---------------------------------------------------------
    def _move(self, jid: str, expected: str, worker: str, status: str,
              fields: dict[str, Any] | None = None, retry_due_ms: int | None = None) -> str:
        d = self._raw(jid)
        if d is None:
            return "missing"
        keys = [self._job(jid), self._leases, self._active(d["tenant"]),
                d.get("dedup_key", ""), self._ready(d["type"]), self._delayed]
        res = self._transition(keys=keys, args=[expected, worker, status, self.now(),
                                                json.dumps(fields or {}), self.terminal_ttl_s, jid,
                                                "" if retry_due_ms is None else retry_due_ms])
        return res.decode() if isinstance(res, bytes) else res

    def cancel(self, tenant: str, jid: str) -> JobView | None:
        job = self.get(tenant, jid)
        if job is None:
            return None
        if job.status in (JobStatus.QUEUED, JobStatus.FAILED):
            self._move(jid, job.status.value, "", "cancelled", {"error": "cancelled by client"})
        elif job.status == JobStatus.RUNNING:
            self.r.hset(self._job(jid), "cancel_requested", 1)
        return self.get(tenant, jid)

    # --- consommateur -----------------------------------------------------------
    def claim(self, worker: str, types: list[JobType]) -> dict[str, Any] | None:
        self.promote_due()
        keys = [self._ready(t.value) for t in types] + [self._leases]
        jid = self._claim(keys=keys, args=[self.now(), self.lease_ms, worker, self.p])
        if not jid:
            return None
        jid = jid.decode() if isinstance(jid, bytes) else jid
        d = self._raw(jid)
        if d is None:
            return None
        if self.now() > int(d["expires_at"]):
            self._move(jid, "running", worker, "dead_lettered", {"error": "expired before start"})
            self.r.rpush(self.dlq, jid)
            return None
        d["payload"] = json.loads(d["payload"])
        return d

    def heartbeat(self, worker: str, jid: str) -> bool:
        """Prolonge le bail. Faux si le job a ete repris ou si l'annulation est demandee."""
        d = self._raw(jid)
        if not d or d["worker"] != worker or d["status"] != "running":
            return False
        self.r.zadd(self._leases, {jid: self.now() + self.lease_ms}, xx=True)
        return d.get("cancel_requested") != "1"

    def complete(self, worker: str, jid: str, result: dict[str, Any]) -> str:
        d = self._raw(jid)
        if d and d.get("cancel_requested") == "1":
            return self._move(jid, "running", worker, "cancelled", {"error": "cancelled by client"})
        return self._move(jid, "running", worker, "succeeded", {"result": json.dumps(result)})

    def fail(self, worker: str, jid: str, error: str, permanent: bool = False) -> str:
        d = self._raw(jid)
        if d is None:
            return "missing"
        error = error[:500]
        if d.get("cancel_requested") == "1":
            return self._move(jid, "running", worker, "cancelled", {"error": "cancelled by client"})
        if permanent or int(d["attempts"]) >= int(d["max_attempts"]):
            res = self._move(jid, "running", worker, "dead_lettered", {"error": error})
            if res == "ok":
                self.r.rpush(self.dlq, jid)
            return res
        delay = min(self.backoff_base_ms * 2 ** (int(d["attempts"]) - 1), self.backoff_max_ms)
        return self._move(jid, "running", worker, "failed", {"error": error, "worker": ""},
                          retry_due_ms=self.now() + delay)

    def promote_due(self) -> int:
        """Remet en file les jobs dont le delai de retry est echu."""
        now = self.now()
        moved = 0
        for raw in self.r.zrangebyscore(self._delayed, "-inf", now, start=0, num=100):
            jid = raw.decode()
            if self.r.zrem(self._delayed, jid):
                d = self._raw(jid)
                if d and d["status"] == "failed":
                    self.r.hset(self._job(jid), mapping={"status": "queued", "updated_at": now})
                    self.r.zadd(self._ready(d["type"]), {jid: self._score(int(d["priority"]))})
                    moved += 1
        return moved

    def reap_expired_leases(self) -> int:
        """Worker disparu : le job echoue (retry ou DLQ) a l'expiration du bail."""
        n = 0
        for raw in self.r.zrangebyscore(self._leases, "-inf", self.now(), start=0, num=100):
            jid = raw.decode()
            d = self._raw(jid)
            if d and d["status"] == "running":
                self.fail(d["worker"], jid, "lease expired (worker lost)")
                n += 1
            else:
                self.r.zrem(self._leases, jid)
        return n

    def requeue_dead(self, jid: str) -> bool:
        """Action d'exploitation : rejoue un job de la DLQ (compteur remis a zero)."""
        d = self._raw(jid)
        if not d or d["status"] != "dead_lettered":
            return False
        now = self.now()
        pipe = self.r.pipeline(transaction=True)
        pipe.lrem(self.dlq, 0, jid)
        pipe.hset(self._job(jid), mapping={"status": "queued", "attempts": 0, "error": "",
                                           "worker": "", "updated_at": now,
                                           "expires_at": now + 86_400_000})
        pipe.persist(self._job(jid))
        pipe.sadd(self._active(d["tenant"]), jid)
        pipe.zadd(self._ready(d["type"]), {jid: self._score(int(d["priority"]))})
        pipe.execute()
        return True

    def stats(self) -> dict[str, int]:
        out = {f"ready:{t.value}": self.r.zcard(self._ready(t.value)) for t in JobType}
        out.update(delayed=self.r.zcard(self._delayed), running=self.r.zcard(self._leases),
                   dead=self.r.llen(self.dlq))
        return out
