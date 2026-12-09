"""Passerelle réelle avec Ollama simulé, pour le test bout en bout du SDK TypeScript.

    python tests/sdk/serve_fake.py 18765 /chemin/cle   # écrit la clé jetable (0600), sert sur 127.0.0.1

Seul le moteur d'inférence est simulé (réponse fixe) : authentification,
validation, quotas (Valkey simulé par fakeredis) et files sont le vrai code.

Profil Enterprise (V22) : avec ``DSIG_E2E_OWNER_DATABASE_URL`` (PostgreSQL jetable
de la CI, migré ici de zéro) et ``DSIG_E2E_REDIS_URL`` (Valkey réel), la base, la
RLS, l'audit, la file et les quotas sont réels. Restent simulés : le modèle de chat
et l'embedding (empreinte lexicale de test), mesurés à part par ``rag-eval``.
"""
from __future__ import annotations

import json
import os
import secrets
import subprocess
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
    owner_url = os.getenv("DSIG_E2E_OWNER_DATABASE_URL")
    if owner_url:
        app = create_app(Settings(keys_file=keys, min_interval_s=0, max_wait_s=1, quotas_enabled=True,
                                  database_url=_provision(owner_url, "sdk-e2e"),
                                  redis_url=os.environ["DSIG_E2E_REDIS_URL"]),
                         httpx.MockTransport(FakeOllama().handler))
        from gateway.rag.embed import HashingEmbedder

        app.state.embedder = HashingEmbedder()
    else:
        app = create_app(Settings(keys_file=keys, min_interval_s=0, max_wait_s=1, quotas_enabled=True),
                         httpx.MockTransport(FakeOllama().handler), redis_client=fakeredis.FakeRedis())
    # La capacité mémoire de la machine ne contraint pas le moteur simulé.
    app.state.headroom = lambda: 10_000
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else tmp / "key"
    out.touch(mode=0o600)
    out.write_text(key)  # jamais sur la sortie standard (journaux CI)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


def _provision(owner_url: str, tenant: str) -> str:
    """Base jetable de la CI : migrations de zéro, tenant, rôle applicatif. Retourne l'URL ``dsig_app``."""
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    app_dir = ROOT / "app"
    env = {**os.environ, "MIGRATION_DATABASE_URL": owner_url}
    for step in (("downgrade", "base"), ("upgrade", "head")):
        subprocess.run([sys.executable, "-m", "alembic", "-c", str(app_dir / "alembic.ini"), *step],  # noqa: S603
                       check=True, env=env, cwd=app_dir, stdout=subprocess.DEVNULL)
    password = secrets.token_urlsafe(24)
    owner = create_engine(owner_url)
    with owner.begin() as c:
        c.execute(text(f"ALTER ROLE dsig_app LOGIN PASSWORD '{password}'"))  # noqa: S608 - jeton généré ici
        c.execute(text("INSERT INTO tenants (slug, name) VALUES (:s, :s)"), {"s": tenant})
    owner.dispose()
    return make_url(owner_url).set(username="dsig_app", password=password).render_as_string(hide_password=False)


if __name__ == "__main__":
    main()
