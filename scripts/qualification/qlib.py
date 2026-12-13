"""Bibliotheque commune de qualification (stdlib uniquement).

Principes :
* toute valeur ecrite dans un rapport est mesuree ; une mesure impossible est
  consignee comme erreur, jamais estimee ;
* aucune action sur un conteneur qui n'appartient pas au projet Compose
  ``dsig-ai-gateway`` ;
* lecture seule par defaut.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import socket
import statistics
import subprocess  # noqa: S404 - appels docker en liste, sans shell
import time
import urllib.error
import urllib.request
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

AI_PROJECT = "dsig-ai-gateway"
GIB = 1024**3
MIB = 1024**2
DOCKER = os.environ.get("DOCKER", "docker")
PROC = Path(os.environ.get("QUAL_PROC_ROOT", "/proc"))
CGROUP_ROOT = Path(os.environ.get("QUAL_CGROUP_ROOT", "/sys/fs/cgroup"))


def utcnow() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


# --------------------------------------------------------------------------- hote


def meminfo() -> dict[str, int]:
    """/proc/meminfo en octets."""
    out: dict[str, int] = {}
    for line in (PROC / "meminfo").read_text().splitlines():
        name, _, rest = line.partition(":")
        parts = rest.split()
        if parts:
            out[name] = int(parts[0]) * (1024 if len(parts) > 1 else 1)
    return out


def psi(resource: str = "memory") -> dict[str, dict[str, float]]:
    """Pressure Stall Information ; {} si le noyau ne l'expose pas."""
    path = PROC / "pressure" / resource
    if not path.exists():
        return {}
    res: dict[str, dict[str, float]] = {}
    for line in path.read_text().splitlines():
        kind, *kv = line.split()
        res[kind] = {k: float(v) for k, v in (item.split("=") for item in kv)}
    return res


def cpu_times() -> tuple[int, int]:
    """(total, idle) en jiffies depuis /proc/stat."""
    fields = (PROC / "stat").read_text().splitlines()[0].split()[1:]
    vals = [int(v) for v in fields]
    idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
    return sum(vals[:8]), idle


def cpu_busy_pct(interval: float = 1.0) -> float:
    t0, i0 = cpu_times()
    time.sleep(interval)
    t1, i1 = cpu_times()
    dt = t1 - t0
    return 0.0 if dt <= 0 else round(100.0 * (1 - (i1 - i0) / dt), 1)


def oom_kills() -> int:
    for line in (PROC / "vmstat").read_text().splitlines():
        if line.startswith("oom_kill "):
            return int(line.split()[1])
    return -1


def disk_free(path: str) -> dict[str, float]:
    st = os.statvfs(path)
    total = st.f_blocks * st.f_frsize
    free = st.f_bavail * st.f_frsize
    return {
        "path": path,
        "total_gib": round(total / GIB, 2),
        "free_gib": round(free / GIB, 2),
        "used_pct": round(100 * (1 - free / total), 1) if total else 0.0,
    }


def host_identity() -> dict[str, Any]:
    cpu_model = ""
    flags: set[str] = set()
    cpuinfo = PROC / "cpuinfo"
    if cpuinfo.exists():
        for line in cpuinfo.read_text().splitlines():
            if line.startswith("model name") and not cpu_model:
                cpu_model = line.split(":", 1)[1].strip()
            if line.startswith("flags") and not flags:
                flags = set(line.split(":", 1)[1].split())
    mi = meminfo()
    return {
        "hostname": socket.gethostname(),
        "kernel": platform.release(),
        "cpu_model": cpu_model,
        "cpus": os.cpu_count(),
        "avx2": "avx2" in flags,
        "avx512f": "avx512f" in flags,
        "mem_total_gib": round(mi.get("MemTotal", 0) / GIB, 2),
        "swap_total_gib": round(mi.get("SwapTotal", 0) / GIB, 2),
    }


# ------------------------------------------------------------------------- docker


def docker(*args: str, check: bool = True, timeout: float = 60) -> str:
    if not shutil.which(DOCKER):
        raise RuntimeError(f"commande {DOCKER!r} introuvable")
    res = subprocess.run(  # noqa: S603 - binaire docker, arguments en liste
        [DOCKER, *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if check and res.returncode != 0:
        raise RuntimeError(f"docker {' '.join(args)} : {res.stderr.strip()}")
    return res.stdout


@dataclass
class Container:
    id: str
    name: str
    project: str
    service: str
    state: str
    health: str
    restarts: int
    image: str
    mem_limit: int = 0
    nano_cpus: int = 0
    labels: dict[str, str] = field(default_factory=dict)

    @property
    def is_ai(self) -> bool:
        return self.project == AI_PROJECT


def list_containers(all_: bool = True) -> list[Container]:
    ids = docker("ps", "-q", *(["-a"] if all_ else [])).split()
    if not ids:
        return []
    # Un conteneur ephemere d'un autre projet peut disparaitre entre ps et inspect :
    # docker renvoie alors une erreur, mais decrit bien tous les conteneurs restants.
    raw = json.loads(docker("inspect", "--type", "container", *ids, check=False) or "[]")
    if not raw:
        raise RuntimeError("docker inspect : aucun conteneur lisible")
    out = []
    for c in raw:
        labels = c["Config"].get("Labels") or {}
        st = c["State"]
        out.append(
            Container(
                id=c["Id"],
                name=c["Name"].lstrip("/"),
                project=labels.get("com.docker.compose.project", ""),
                service=labels.get("com.docker.compose.service", ""),
                state=st.get("Status", ""),
                health=(st.get("Health") or {}).get("Status", "none"),
                restarts=int(c.get("RestartCount", 0)),
                image=c["Config"].get("Image", ""),
                mem_limit=int(c["HostConfig"].get("Memory") or 0),
                nano_cpus=int(c["HostConfig"].get("NanoCpus") or 0),
                labels=labels,
            )
        )
    return out


def find_ai_container(service: str) -> Container | None:
    # Un conteneur d'essai peut coexister avec le conteneur installe, arrete : celui en marche prime.
    found = [c for c in list_containers() if c.is_ai and c.service == service]
    return min(found, key=lambda c: c.state != "running", default=None)


def cgroup_dir(container_id: str) -> Path | None:
    for cand in (
        CGROUP_ROOT / "system.slice" / f"docker-{container_id}.scope",
        CGROUP_ROOT / "docker" / container_id,
    ):
        if cand.exists():
            return cand
    return None


def cgroup_mem(cg: Path) -> int:
    return int((cg / "memory.current").read_text())


def cgroup_cpu_usec(cg: Path) -> int:
    for line in (cg / "cpu.stat").read_text().splitlines():
        if line.startswith("usage_usec"):
            return int(line.split()[1])
    return 0


# ------------------------------------------------------------------------- ollama


class OllamaError(RuntimeError):
    def __init__(self, status: int, body: str):
        super().__init__(f"HTTP {status}: {body[:200]}")
        self.status = status
        self.body = body


@dataclass
class Ollama:
    url: str
    timeout: float = 600

    def _req(
        self, method: str, path: str, payload: dict | None = None, timeout: float | None = None
    ) -> urllib.request.Request:
        if not self.url.startswith(
            ("http://127.", "http://172.", "http://10.", "http://192.168.", "http://localhost")
        ):
            raise ValueError("Ollama doit etre joint sur une adresse locale ou privee")
        data = json.dumps(payload).encode() if payload is not None else None
        return urllib.request.Request(  # noqa: S310 - URL privee verifiee ci-dessus
            self.url.rstrip("/") + path,
            data=data,
            method=method,
            headers={"Content-Type": "application/json"},
        )

    def get(self, path: str) -> Any:
        try:
            with urllib.request.urlopen(self._req("GET", path), timeout=30) as r:  # noqa: S310
                return json.load(r)
        except urllib.error.HTTPError as e:
            raise OllamaError(e.code, e.read().decode(errors="replace")) from e

    def post(self, path: str, payload: dict, timeout: float | None = None) -> Any:
        try:
            with urllib.request.urlopen(  # noqa: S310 - schema http verifie dans _req
                self._req("POST", path, payload),
                timeout=timeout or self.timeout,
            ) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            raise OllamaError(e.code, e.read().decode(errors="replace")) from e

    def stream(self, path: str, payload: dict, timeout: float | None = None) -> Iterator[tuple[float, dict]]:
        """Itere (horodatage monotone, fragment) sur une reponse NDJSON."""
        payload = {**payload, "stream": True}
        try:
            with urllib.request.urlopen(  # noqa: S310 - schema http verifie dans _req
                self._req("POST", path, payload),
                timeout=timeout or self.timeout,
            ) as r:
                for line in r:
                    if line.strip():
                        yield time.monotonic(), json.loads(line)
        except urllib.error.HTTPError as e:
            raise OllamaError(e.code, e.read().decode(errors="replace")) from e

    def loaded(self) -> list[dict]:
        return self.get("/api/ps").get("models", [])

    def unload(self, model: str) -> None:
        self.post("/api/generate", {"model": model, "keep_alive": 0}, timeout=60)

    def unload_all(self, wait: float = 30) -> float:
        """Decharge tous les modeles ; renvoie la duree jusqu'a /api/ps vide."""
        t0 = time.monotonic()
        for m in self.loaded():
            self.unload(m["name"])
        while self.loaded():
            if time.monotonic() - t0 > wait:
                raise TimeoutError("modeles toujours charges apres dechargement")
            time.sleep(0.2)
        return time.monotonic() - t0


def discover_ollama_url(explicit: str | None = None) -> str:
    """URL d'Ollama : explicite, sinon IP du conteneur du projet (sans port publie)."""
    if explicit:
        return explicit
    c = find_ai_container("ollama")
    if c is None or c.state != "running":
        raise RuntimeError("conteneur ollama du projet dsig-ai-gateway absent ou arrete")
    info = json.loads(docker("inspect", c.id))[0]
    for net in (info["NetworkSettings"].get("Networks") or {}).values():
        ip = net.get("IPAddress")
        if not ip:
            continue
        url = f"http://{ip}:11434"
        try:
            Ollama(url).get("/api/version")
            return url
        except (OSError, OllamaError, ValueError):
            continue
    raise RuntimeError("Ollama injoignable depuis l'hote (definir OLLAMA_URL)")


# ---------------------------------------------------------------- statistiques


def percentile(values: Iterable[float], p: float) -> float | None:
    vals = sorted(values)
    if not vals:
        return None
    if len(vals) == 1:
        return round(vals[0], 3)
    k = (len(vals) - 1) * p / 100
    lo, hi = int(k), min(int(k) + 1, len(vals) - 1)
    return round(vals[lo] + (vals[hi] - vals[lo]) * (k - lo), 3)


def summarize(values: list[float]) -> dict[str, float | int | None]:
    return {
        "n": len(values),
        "min": round(min(values), 3) if values else None,
        "p50": percentile(values, 50),
        "p95": percentile(values, 95),
        "max": round(max(values), 3) if values else None,
        "mean": round(statistics.fmean(values), 3) if values else None,
    }


# ------------------------------------------------------------------- preuves


def git_sha() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],  # noqa: S603,S607
            capture_output=True,
            text=True,
            check=True,
            cwd=Path(__file__).parent,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "inconnu"


def write_evidence(path: str | Path, kind: str, data: dict[str, Any]) -> Path:
    """Ecrit un fichier de preuve JSON horodate et auto-decrit (0600)."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    doc = {"kind": kind, "generated_at": utcnow(), "tool_version": git_sha(), "host": host_identity(), **data}
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=False))
    tmp.chmod(0o600)
    tmp.replace(p)
    return p
