"""V13 : rotation des clés avec période de grâce, rôles, scopes connus."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from gateway.auth import AuthError, KeyStore

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "keys.py"


def run(path: Path, *args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "DSIG_KEYS_FILE": str(path)}
    return subprocess.run([sys.executable, str(SCRIPT), *args], env=env, capture_output=True,  # noqa: S603
                          text=True, check=False)


def bump(p: Path) -> None:
    os.utime(p, (os.path.getmtime(p) + 5,) * 2)


@pytest.fixture
def store(tmp_path):
    p = tmp_path / "keys.json"
    assert run(p, "init").returncode == 0
    return p


def test_rotation_keeps_old_key_during_grace_then_refuses_it(store):
    cred, key = run(store, "add", "kora-finance", "kora-web", "--role", "app").stdout.strip().split("\t")
    ks = KeyStore(store)
    assert ks.authenticate("Bearer " + key).app == "kora-web"
    out = run(store, "rotate", cred, "1")
    assert out.returncode == 0, out.stderr
    new_id, new_key, _ = out.stdout.strip().split("\t")
    bump(store)
    # Période de grâce : l'ancienne ET la nouvelle clé fonctionnent, mêmes droits.
    old_p, new_p = ks.authenticate("Bearer " + key), ks.authenticate("Bearer " + new_key)
    assert old_p.scopes == new_p.scopes and new_p.credential_id == new_id
    data = json.loads(store.read_text())
    old = next(c for c in data["credentials"] if c["id"] == cred)
    assert 3500 < old["expires_at"] - time.time() <= 3600
    # Expiration atteinte : refus sans redémarrage ni rechargement du fichier.
    old["expires_at"] = int(time.time()) - 1
    store.write_text(json.dumps(data))
    bump(store)
    with pytest.raises(AuthError):
        ks.authenticate("Bearer " + key)
    assert ks.authenticate("Bearer " + new_key).credential_id == new_id


def test_zero_grace_revokes_immediately_and_bounds_are_enforced(store):
    cred, key = run(store, "add", "kora-finance", "kb", "chat").stdout.strip().split("\t")
    assert run(store, "rotate", cred, "500").returncode != 0  # > 168 h refusé
    assert run(store, "rotate", cred, "0").returncode == 0
    bump(store)
    with pytest.raises(AuthError):
        KeyStore(store).authenticate("Bearer " + key)


def test_roles_and_unknown_scopes(store):
    out = run(store, "add", "dsig-ops", "cockpit", "--role", "operator")
    _, key = out.stdout.strip().split("\t")
    p = KeyStore(store).authenticate("Bearer " + key)
    assert p.allows("metrics:read") and p.allows("admin:read") and not p.allows("chat")
    assert not p.allows("admin:write")
    assert run(store, "add", "x-tenant", "app", "--role", "root").returncode != 0
    bad = run(store, "add", "x-tenant", "app", "chat", "jobs:wirte")
    assert bad.returncode != 0 and "jobs:wirte" in bad.stderr


def test_expired_keys_are_not_counted_as_active(store):
    data = json.loads(store.read_text())
    data["credentials"][0]["expires_at"] = int(time.time()) - 10
    store.write_text(json.dumps(data))
    assert KeyStore(store).check() == len(data["credentials"]) - 1
