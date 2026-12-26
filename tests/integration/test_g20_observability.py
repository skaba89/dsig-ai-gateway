"""G20 — chaîne d'alerte complète : passerelle, Prometheus et Alertmanager réels, configuration du dépôt.

Simulés : le moteur d'inférence et l'API Telegram (serveur HTTP local). Délais raccourcis pour le test ;
règles, expressions, authentification et script de préparation sont ceux livrés. Exige Docker.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

pytestmark = pytest.mark.integration
ROOT = Path(__file__).resolve().parents[2]
MODEL = "qwen3:4b-q4_K_M"
if not shutil.which("docker"):
    pytest.skip("Docker absent", allow_module_level=True)


def image(service: str) -> str:
    compose = (ROOT / "compose.observability.yaml").read_text("utf-8")
    return re.search(rf"image: \$\{{{service}_IMAGE:-([^}}]+)\}}", compose)[1]


def free_port() -> int:
    with socket.create_server(("127.0.0.1", 0)) as s:
        return s.getsockname()[1]


def wait(check, seconds: float, what: str):
    stop = time.monotonic() + seconds
    while time.monotonic() < stop:
        try:
            if found := check():
                return found
        except (httpx.HTTPError, KeyError, IndexError):
            pass
        time.sleep(0.5)
    pytest.fail(f"délai dépassé : {what}")


class Outside:
    """Moteur d'inférence et API Telegram simulés."""

    def __init__(self) -> None:
        self.failing, self.messages = False, []
        outside = self

        class Handler(BaseHTTPRequestHandler):
            def reply(self, status: int, body: dict) -> None:
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:
                self.reply(200, {"models": [{"name": MODEL}]})

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path.startswith("/bot"):
                    outside.messages.append((self.path, body))
                    self.reply(200, {"ok": True, "result": {"message_id": 1, "date": 1, "chat": {
                        "id": 1, "type": "private"}}})
                elif outside.failing:
                    self.reply(500, {"error": "panne provoquée"})
                else:
                    self.reply(200, {"message": {"content": "ok"}, "done": True, "prompt_eval_count": 5, "eval_count": 2})

            def log_message(self, *_) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


def render(work: Path, **env: str) -> None:
    subprocess.run(["bash", "scripts/32-observability.sh", "render"], cwd=work, check=True, capture_output=True,
                   env={"PATH": os.environ["PATH"], **env})


@pytest.fixture
def work(tmp_path):
    for name in ("scripts", "deploy/observability"):
        shutil.copytree(ROOT / name, tmp_path / name, ignore=shutil.ignore_patterns("__pycache__"))
    (tmp_path / "secrets").mkdir()
    keys = subprocess.run([sys.executable, "scripts/keys.py", "init"], cwd=tmp_path, check=True,
                          capture_output=True, text=True).stdout
    return tmp_path, keys.splitlines()[0].split("\t")[2]


def test_render_never_erases_a_telegram_token(work):
    path, _ = work
    token = path / "secrets/telegram_bot_token"
    token.write_text("jeton-conserve")
    render(path)  # TELEGRAM_CHAT_ID absent
    assert token.read_text() == "jeton-conserve"


def test_engine_failure_reaches_telegram_and_is_resolved(work):
    path, chat_key = work
    (path / "secrets/telegram_bot_token").write_text("jeton-de-test")
    render(path, TELEGRAM_CHAT_ID="42")
    metrics_key = (path / "secrets/prometheus_token").read_text().strip()
    outside, gateway_port, prom_port, am_port = Outside(), free_port(), free_port(), free_port()
    gateway, prometheus, alertmanager = (f"http://127.0.0.1:{p}" for p in (gateway_port, prom_port, am_port))

    def edit(name: str, *changes: tuple[str, str]) -> None:
        text = (path / name).read_text("utf-8")
        for pattern, value in changes:
            text, count = re.subn(pattern, value, text)
            assert count, f"{name} : {pattern}"
        (path / name).write_text(text, "utf-8")

    edit("deploy/observability/prometheus.yml", ("gateway:8000", f"127.0.0.1:{gateway_port}"),
         ("alertmanager:9093", f"127.0.0.1:{am_port}"), (r"_interval: \d+s", "_interval: 1s"))
    edit("deploy/observability/alerts.yml", (r"for: \d+m", "for: 2s"))
    edit("state/alertmanager.yml", (r"group_wait: \w+", "group_wait: 1s"), (r"group_interval: \w+", "group_interval: 1s"),
         ("- bot_token_file", f"- api_url: {outside.url}\n        bot_token_file"))
    models = path / "models.json"
    models.write_text(json.dumps({"models": [{
        "name": MODEL, "engine": "ollama", "tasks": ["chat"], "licence": "Apache-2.0", "memory_mib": 16,
        "enabled": True, "fallback": None, "default_for": ["chat"]}]}))

    suffix, names = uuid.uuid4().hex[:8], []

    def container(kind: str, image_ref: str, volumes: list[str], *args: str) -> None:
        names.append(f"g20-{kind}-{suffix}")
        mounts = [x for v in volumes for x in ("-v", f"{path}/{v}:ro")]
        subprocess.run(["docker", "run", "-d", "--name", names[-1], "--network", "host", "--user",
                        f"{os.getuid()}:{os.getgid()}", "--tmpfs", "/data:mode=1777", "--workdir", "/data",
                        *mounts, image_ref, *args], check=True, capture_output=True, timeout=300)

    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "gateway.main:create_app", "--factory", "--host", "127.0.0.1",
         "--port", str(gateway_port), "--log-level", "warning"], cwd=ROOT / "app", env={
            "PATH": os.environ["PATH"], "DSIG_KEYS_FILE": str(path / "secrets/keys.json"),
            "OLLAMA_URL": outside.url, "MODELS_FILE": str(models), "RATE_MIN_INTERVAL_S": "0"})
    try:
        container("am", image("ALERTMANAGER"), ["state/alertmanager.yml:/a.yml",
                  "secrets/telegram_bot_token:/run/dsig/telegram_bot_token"], "--config.file=/a.yml",
                  "--storage.path=/data", f"--web.listen-address=127.0.0.1:{am_port}", "--cluster.listen-address=")
        container("prom", image("PROMETHEUS"), ["deploy/observability:/etc/prometheus",
                  "secrets/prometheus_token:/run/dsig/prometheus_token"],
                  "--config.file=/etc/prometheus/prometheus.yml", "--storage.tsdb.path=/data",
                  f"--web.listen-address=127.0.0.1:{prom_port}")

        def service_ready(url: str) -> bool:
            try:
                return httpx.get(f"{url}/-/ready", timeout=2, trust_env=False).status_code == 200
            except httpx.TransportError:
                return False

        wait(lambda: service_ready(prometheus), 60, "Prometheus readiness")
        wait(lambda: service_ready(alertmanager), 60, "Alertmanager readiness")

        def query(expr: str):
            return httpx.get(f"{prometheus}/api/v1/query", params={"query": expr}).json()["data"]["result"]

        def firing() -> set[str]:
            return {a["labels"]["alertname"] for a in httpx.get(f"{alertmanager}/api/v2/alerts").json()}

        def chat() -> int:
            return httpx.post(f"{gateway}/v1/chat", json={"prompt": "x", "max_tokens": 8}, timeout=20,
                              headers={"Authorization": f"Bearer {chat_key}"}).status_code

        # Collecte réelle avec la clé dédiée, qui n'ouvre rien d'autre ; la clé d'application est refusée.
        wait(lambda: query('up{job="dsig-gateway"} == 1'), 60, "première collecte")
        headers = {"Authorization": f"Bearer {metrics_key}"}
        assert httpx.post(f"{gateway}/v1/chat", json={"prompt": "x"}, headers=headers).status_code == 403
        assert httpx.get(f"{gateway}/metrics").status_code == 401
        assert httpx.get(f"{gateway}/metrics", headers={"Authorization": f"Bearer {chat_key}"}).status_code == 403
        assert chat() == 200
        wait(lambda: query('sum(dsig_inference_total{outcome="ok"}) == 1'), 20, "inférence visible")
        assert "DisjoncteurModeleOuvert" not in firing()

        outside.failing = True
        assert [chat() for _ in range(3)] == [503] * 3
        wait(lambda: "DisjoncteurModeleOuvert" in firing(), 30, "alerte dans Alertmanager")
        sent = wait(lambda: [m for m in outside.messages if "DisjoncteurModeleOuvert" in m[1]["text"]], 30, "message")
        assert sent[0][0] == "/botjeton-de-test/sendMessage" and str(sent[0][1]["chat_id"]) == "42"

        outside.failing = False
        wait(lambda: chat() == 200, 45, "reprise après le disjoncteur")
        wait(lambda: any("esolved" in m[1]["text"] for m in outside.messages), 60, "message de retour à la normale")

        server.terminate()
        server.wait(timeout=20)
        wait(lambda: "GatewayInjoignable" in firing(), 30, "alerte passerelle arrêtée")
        logs = "".join(subprocess.run(["docker", "logs", n], capture_output=True, text=True).stderr for n in names)
        assert "jeton-de-test" not in logs and metrics_key not in logs
    finally:
        for name in names:
            subprocess.run(["docker", "rm", "-f", name], capture_output=True)
        if server.poll() is None:
            server.terminate()
            server.wait(timeout=20)
        outside.server.shutdown()
