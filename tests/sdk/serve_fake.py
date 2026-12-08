"""Passerelle réelle avec Ollama simulé, pour le test bout en bout du SDK TypeScript.

    python tests/sdk/serve_fake.py 18765 /chemin/cle   # écrit la clé jetable (0600), sert sur 127.0.0.1

Seul le moteur d'inférence est simulé (réponse fixe) : authentification,
validation, quotas (Valkey simulé par fakeredis) et files sont le vrai code.
"""
from __future__ import annotations

import json
import secrets
import sys
import tempfile
from pathlib import Path

import fakeredis
import httpx
import uvicorn

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "tests"))
from conftest import FakeOllama  # noqa: E402
from gateway.auth import digest  # noqa: E402
from gateway.config import Settings  # noqa: E402
from gateway.main import create_app  # noqa: E402


def main() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 18765
    key = secrets.token_urlsafe(36)
    tmp = Path(tempfile.mkdtemp())
    keys = tmp / "keys.json"
    keys.write_text(json.dumps({"version": 2, "credentials": [
        {"id": "c-e2e", "tenant": "sdk-e2e", "app": "sdk-ts", "scopes": ["*"], "sha256": digest(key)}]}))
    app = create_app(Settings(keys_file=keys, min_interval_s=0, max_wait_s=1, quotas_enabled=True),
                     httpx.MockTransport(FakeOllama().handler), redis_client=fakeredis.FakeRedis())
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else tmp / "key"
    out.touch(mode=0o600)
    out.write_text(key)  # jamais sur la sortie standard (journaux CI)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
