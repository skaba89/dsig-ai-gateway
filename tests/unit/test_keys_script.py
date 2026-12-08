from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from gateway.auth import AuthError, KeyStore

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "keys.py"


def run(path: Path, *args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "DSIG_KEYS_FILE": str(path)}
    return subprocess.run([sys.executable, str(SCRIPT), *args], env=env, capture_output=True,  # noqa: S603
                          text=True, check=False)


def test_init_add_disable_roundtrip(tmp_path):
    p = tmp_path / "keys.json"
    out = run(p, "init")
    assert out.returncode == 0, out.stderr
    first_key = out.stdout.splitlines()[0].split("\t")[2]
    store = KeyStore(p)
    assert store.authenticate("Bearer " + first_key).tenant == "kora-finance"
    assert first_key not in p.read_text()  # only hashes on disk

    assert run(p, "init").returncode != 0  # never regenerates

    added = run(p, "add", "minefleet-360", "mf-backend", "chat", "rag:read")
    cred_id, key = added.stdout.strip().split("\t")
    principal = store.authenticate("Bearer " + key)
    assert principal.allows("rag:read") and principal.tenant == "minefleet-360"

    assert run(p, "disable", cred_id).returncode == 0
    os.utime(p, (os.path.getmtime(p) + 5,) * 2)
    with pytest.raises(AuthError):
        store.authenticate("Bearer " + key)
    assert "DESACTIVEE" in run(p, "list").stdout


def test_bad_slug_refused(tmp_path):
    p = tmp_path / "keys.json"
    run(p, "init")
    assert run(p, "add", "Bad Tenant!", "x1").returncode != 0


def test_migrate_preserves_issued_v01_keys(tmp_path):
    p = tmp_path / "keys.json"
    legacy = {"kora-finance": "K" * 64, "qualification": "Q" * 64}
    p.write_text(json.dumps(legacy))
    out = run(p, "migrate")
    assert out.returncode == 0, out.stderr
    data = json.loads(p.read_text())
    assert data["version"] == 2 and "K" * 64 not in p.read_text()
    assert KeyStore(p).authenticate("Bearer " + "K" * 64).tenant == "kora-finance"
    backups = list(tmp_path.glob("keys.v01.*.json"))
    assert len(backups) == 1 and json.loads(backups[0].read_text()) == legacy
