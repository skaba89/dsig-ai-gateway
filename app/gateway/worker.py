"""Worker V04 : execute les jobs, un a la fois (VPS CPU partage).

    python -m gateway.worker

Les lots V05-V10 enregistrent leurs traitements via ``register``. Un type
sans traitement enregistre part directement en DLQ (pas de boucle de retry).
Garde-fou Phase 4 : si la RAM disponible passe sous ``WORKER_MIN_MEM_MIB``,
le worker ne prend plus de job et attend (arret securise, pas de crash).
"""
from __future__ import annotations

import logging
import os
import signal
import socket
import threading
from collections.abc import Callable
from typing import Any

from redis import Redis

from .contracts import JobType
from .queue import JobQueue

log = logging.getLogger("dsig.worker")
Handler = Callable[[dict[str, Any], Callable[[], bool]], dict[str, Any]]
HANDLERS: dict[JobType, Handler] = {}


class PermanentError(Exception):
    """Erreur non rejouable (entree invalide) : DLQ immediate."""


def register(job_type: JobType) -> Callable[[Handler], Handler]:
    def deco(fn: Handler) -> Handler:
        HANDLERS[job_type] = fn
        return fn

    return deco


def mem_available_mib() -> int | None:
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024
    except OSError:
        return None
    return None


class Worker:
    def __init__(self, queue: JobQueue, worker_id: str | None = None, min_mem_mib: int = 768,
                 idle_sleep_s: float = 1.0, mem_probe: Callable[[], int | None] = mem_available_mib,
                 types: list[JobType] | None = None):
        self.q = queue
        self.id = worker_id or f"{socket.gethostname()}-{os.getpid()}"
        self.min_mem_mib = min_mem_mib
        self.idle_sleep_s = idle_sleep_s
        self.mem_probe = mem_probe
        self.stopping = threading.Event()
        # None = tous les types ; l'image ML ne reclame que les types ML_*.
        self.types = types or list(JobType)

    def resources_ok(self) -> bool:
        mib = self.mem_probe()
        return mib is None or mib >= self.min_mem_mib

    def run_once(self) -> str:
        """Une iteration ; retourne ce qui s'est passe (utile aux tests)."""
        self.q.reap_expired_leases()
        if not self.resources_ok():
            return "paused_low_memory"
        job = self.q.claim(self.id, self.types)
        if job is None:
            return "idle"
        jid, jtype = job["id"], JobType(job["type"])
        handler = HANDLERS.get(jtype)
        if handler is None:
            self.q.fail(self.id, jid, f"no handler for {jtype.value}", permanent=True)
            return "dead_no_handler"

        def still_wanted() -> bool:
            return self.q.heartbeat(self.id, jid) and not self.stopping.is_set()

        try:
            # Le tenant vient du job (authentifie), jamais du payload client.
            result = handler({**job["payload"], "_tenant": job["tenant"]}, still_wanted)
        except PermanentError as exc:
            self.q.fail(self.id, jid, f"permanent: {exc}", permanent=True)
            return "dead_permanent"
        except Exception as exc:  # noqa: BLE001 - tout echec du traitement est retente
            log.warning("job %s failed: %s", jid, type(exc).__name__)
            self.q.fail(self.id, jid, f"{type(exc).__name__}: {exc}")
            return "failed"
        status = self.q.complete(self.id, jid, result)
        return "succeeded" if status == "ok" else f"complete_{status}"

    def run(self) -> None:
        signal.signal(signal.SIGTERM, lambda *_: self.stopping.set())
        signal.signal(signal.SIGINT, lambda *_: self.stopping.set())
        log.info("worker %s started", self.id)
        while not self.stopping.is_set():
            outcome = self.run_once()
            if outcome in ("idle", "paused_low_memory"):
                self.stopping.wait(self.idle_sleep_s if outcome == "idle" else 10)
        log.info("worker %s stopped", self.id)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    url = os.environ["REDIS_URL"]
    types = [JobType(t) for t in os.getenv("WORKER_TYPES", "").split(",") if t] or None
    Worker(JobQueue(Redis.from_url(url)), min_mem_mib=int(os.getenv("WORKER_MIN_MEM_MIB", "768")),
           types=types).run()


if __name__ == "__main__":
    main()
