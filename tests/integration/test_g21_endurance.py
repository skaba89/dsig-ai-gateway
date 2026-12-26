"""G21 — charge continue, pannes et reprise sur la passerelle réelle.

Réels : uvicorn avec la commande de l'image, TCP, authentification, admission, quotas et
Valkey. Simulé : le moteur (serveur HTTP local à latence fixe). Ce test prouve la tenue de
la passerelle, jamais le débit d'un modèle. Durée : ``ENDURANCE_S`` secondes (défaut 60).
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pytest
from gateway.auth import digest
from redis import Redis

pytestmark = pytest.mark.integration
REDIS_URL = os.getenv("TEST_REDIS_URL")
if not REDIS_URL:
    pytest.skip("TEST_REDIS_URL absent", allow_module_level=True)

ROOT = Path(__file__).resolve().parents[2]
DURATION_S = float(os.getenv("ENDURANCE_S", "60"))
TENANTS = {"kora-finance": "endurance-" + "k" * 40, "minefleet-360": "endurance-" + "m" * 40}
MODEL = "qwen3:4b-q4_K_M"


class Engine:
    """Moteur simulé : compte les inférences simultanées et tombe en panne sur demande."""

    def __init__(self) -> None:
        self.failing, self.active, self.peak, self.lock = False, 0, 0, threading.Lock()
        engine = self

        class Handler(BaseHTTPRequestHandler):
            def reply(self, status: int, body: dict) -> None:
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:
                self.reply(200, {"models": [{"name": MODEL}]})

            def do_POST(self) -> None:
                self.rfile.read(int(self.headers["Content-Length"]))
                with engine.lock:
                    engine.active += 1
                    engine.peak = max(engine.peak, engine.active)
                time.sleep(0.02)
                with engine.lock:
                    engine.active -= 1
                if engine.failing:
                    self.reply(500, {"error": "panne provoquée"})
                else:
                    self.reply(200, {"message": {"content": "ok"}, "done": True, "prompt_eval_count": 5, "eval_count": 2})

            def log_message(self, *_) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


class ValkeyLink:
    """Relais TCP vers le vrai Valkey, que l'on peut couper."""

    def __init__(self, url: str) -> None:
        self.target, self.cut, self.pairs = urlsplit(url), False, []
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.url = f"redis://127.0.0.1:{self.listener.getsockname()[1]}{self.target.path}"
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                client, _ = self.listener.accept()
            except OSError:
                return
            if self.cut:
                client.close()
                continue
            server = socket.create_connection((self.target.hostname, self.target.port or 6379))
            self.pairs += [client, server]
            for source, sink in ((client, server), (server, client)):
                threading.Thread(target=self._pump, args=(source, sink), daemon=True).start()

    @staticmethod
    def _pump(source: socket.socket, sink: socket.socket) -> None:
        try:
            while data := source.recv(65_536):
                sink.sendall(data)
        except OSError:
            pass
        for side in (source, sink):
            side.close()

    def break_link(self) -> None:
        self.cut = True
        for side in self.pairs:
            try:
                side.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        self.pairs = []


def rss_mib(pid: int) -> float:
    status = Path(f"/proc/{pid}/status").read_text()
    return int(next(x for x in status.splitlines() if x.startswith("VmRSS")).split()[1]) / 1024


def free_port() -> int:
    with socket.create_server(("127.0.0.1", 0)) as s:
        return s.getsockname()[1]


@pytest.fixture
def stack(tmp_path):
    direct = Redis.from_url(REDIS_URL, decode_responses=True)
    direct.flushdb()
    engine, link = Engine(), ValkeyLink(REDIS_URL)
    keys, plans = tmp_path / "keys.json", tmp_path / "plans.json"
    keys.write_text(json.dumps({"version": 2, "credentials": [
        {"id": f"c-{t}", "tenant": t, "app": "backend", "scopes": ["chat", "usage:read"], "sha256": digest(k)}
        for t, k in TENANTS.items()]}))
    plans.write_text(json.dumps({"default_plan": "essai", "assignments": {}, "plans": {"essai": {
        "limits": {}, "concurrency": 4, "max_document_mib": 1, "job_priority_floor": 0}}}))
    # Le moteur simulé n'occupe pas la mémoire d'un vrai modèle : registre propre au test.
    models = tmp_path / "models.json"
    models.write_text(json.dumps({"models": [{
        "name": MODEL, "engine": "ollama", "tasks": ["chat"], "licence": "Apache-2.0", "memory_mib": 16,
        "enabled": True, "fallback": None, "default_for": ["chat"]}]}))
    port = free_port()
    dockerfile = (ROOT / "app/Dockerfile").read_text("utf-8")
    command = json.loads(next(x for x in dockerfile.splitlines() if x.startswith("CMD "))[4:])
    command[command.index("--host") + 1], command[command.index("--port") + 1] = "127.0.0.1", str(port)
    log = (tmp_path / "gateway.log").open("w")
    process = subprocess.Popen([sys.executable, "-m", *command], cwd=ROOT / "app", stdout=log, stderr=log, env={
        "PATH": os.environ["PATH"], "DSIG_KEYS_FILE": str(keys), "PLANS_FILE": str(plans),
        "MODELS_FILE": str(models),
        "OLLAMA_URL": engine.url, "REDIS_URL": link.url, "QUOTAS_ENABLED": "true",
        "RATE_MIN_INTERVAL_S": "0", "INFERENCE_MAX_WAIT_S": "5"})
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                if httpx.get(f"{base}/healthz").status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.1)
        else:
            pytest.fail((tmp_path / "gateway.log").read_text()[-2000:])
        yield base, engine, link, direct, process.pid, tmp_path / "gateway.log"
    finally:
        process.terminate()
        process.wait(timeout=20)
        log.close()
        link.break_link()
        link.listener.close()
        engine.server.shutdown()
        direct.flushdb()
        direct.close()


def load(base: str, seconds: float, *, impatient: bool = False) -> dict[str, Counter]:
    """Trois clients par tenant, en continu. ``impatient`` : un client abandonne ses appels."""
    results = {t: Counter() for t in TENANTS}
    lock, stop = threading.Lock(), time.monotonic() + seconds

    def client(tenant: str, timeout: float) -> None:
        with httpx.Client(base_url=base, timeout=timeout, headers={
                "Authorization": f"Bearer {TENANTS[tenant]}"}) as http:
            while time.monotonic() < stop:
                try:
                    status = http.post("/v1/chat", json={"prompt": "x", "max_tokens": 8}).status_code
                except httpx.TimeoutException:
                    status = "abandon"
                with lock:
                    results[tenant][status] += 1
                if status not in (200, "abandon"):
                    time.sleep(0.05)

    threads = [threading.Thread(target=client, args=(t, 0.03 if impatient and i == 0 else 30))
               for t in TENANTS for i in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


def usage(base: str, tenant: str) -> dict[str, int]:
    r = httpx.get(f"{base}/v1/usage", headers={"Authorization": f"Bearer {TENANTS[tenant]}"}, timeout=10)
    assert r.status_code == 200 and r.json()["tenant"] == tenant
    return {x["counter"]: x["used"] for x in r.json()["limits"]}


def test_sustained_load_outages_and_recovery(stack):
    base, engine, link, valkey, pid, log = stack
    load(base, 3)
    start_rss, warm = rss_mib(pid), {t: usage(base, t) for t in TENANTS}

    steady = load(base, DURATION_S)
    for tenant, seen in steady.items():
        assert set(seen) <= {200, 429} and seen[200] > 0, seen
        now = usage(base, tenant)
        # Décompte exact : une unité et 7 tokens par réponse, rien pour un refus.
        assert now["requests_per_day"] - warm[tenant]["requests_per_day"] == seen[200]
        assert now["tokens_per_month"] - warm[tenant]["tokens_per_month"] == 7 * seen[200]
        assert now["concurrency"] == 0
    end_rss = rss_mib(pid)

    abandoned = load(base, 5, impatient=True)
    time.sleep(1)
    assert any(seen["abandon"] for seen in abandoned.values())
    assert all(usage(base, t)["concurrency"] == 0 for t in TENANTS)

    engine.failing = True
    broken_engine = load(base, 3)
    engine.failing = False
    assert all(set(seen) <= {503, 429} and seen[503] for seen in broken_engine.values()), broken_engine
    time.sleep(31)  # disjoncteur

    timer = threading.Timer(1.5, link.break_link)
    timer.start()
    cut = load(base, 4)
    assert all(set(seen) <= {200, 429, 503} and seen[503] for seen in cut.values()), cut
    link.cut = False
    recovered = load(base, 5)
    assert all(set(seen) <= {200, 429} and seen[200] for seen in recovered.values()), recovered

    events = Counter(fields["tenant"] for _, fields in valkey.xrange("usage:events"))
    report = {
        "moteur": "simulé (20 ms)", "duree_s": DURATION_S,
        "regime_continu": {t: {str(k): v for k, v in seen.items()} for t, seen in steady.items()},
        "abandons": {t: seen["abandon"] for t, seen in abandoned.items()},
        "panne_moteur": {t: {str(k): v for k, v in seen.items()} for t, seen in broken_engine.items()},
        "coupure_valkey": {t: {str(k): v for k, v in seen.items()} for t, seen in cut.items()},
        "reprise": {t: {str(k): v for k, v in seen.items()} for t, seen in recovered.items()},
        "baux_perdus": {t: usage(base, t)["concurrency"] for t in TENANTS},
        "inferences_simultanees_max": engine.peak,
        "rss_mib": {"debut": round(start_rss, 1), "fin": round(end_rss, 1)}}
    print(json.dumps(report, ensure_ascii=False))
    out = ROOT / "reports"
    out.mkdir(exist_ok=True)
    (out / "endurance.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), "utf-8")

    assert engine.peak == 1, "deux inférences simultanées"
    assert end_rss - start_rss < 25, "mémoire de la passerelle en hausse continue"
    assert set(events) == set(TENANTS)
    assert "Traceback" not in log.read_text("utf-8")
