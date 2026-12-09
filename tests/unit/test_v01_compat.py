"""Non-régression du contrat client V0.1 → V20 (audit de transfert, 2026-12-09).

Rejoue ce que faisait un client de l'ancien prototype (commit 91f891c, « V0.1
recette ») contre la passerelle actuelle : clés au format V0.1, même requête,
mêmes champs de réponse. Deux changements de comportement sont ÉPINGLÉS ici
pour qu'ils restent visibles (docs/TRANSFERT-V20.md §4) :
- enveloppe d'erreur : V0.1 ``{"detail": ...}`` → V20 ``{"error": {code, message, request_id}}`` ;
- champs inconnus : ignorés en V0.1, refusés (422) en V20.
"""
from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient
from gateway.config import Settings
from gateway.main import create_app

# Clés au format V0.1 exact (01-bootstrap.sh V0.1 : {nom: token_urlsafe(48)}).
V01_KEYS = {"kora-finance": "k" * 64, "guinea-tender-ia": "g" * 64, "qualification": "q" * 64}


@pytest.fixture
def v01(tmp_path, fake_ollama):
    p = tmp_path / "keys.json"
    p.write_text(json.dumps(V01_KEYS))
    app = create_app(Settings(keys_file=p, min_interval_s=0, max_wait_s=1, model="qwen3:1.7b",
                              allowed_models=("qwen3:1.7b",)),
                     httpx.MockTransport(fake_ollama.handler))
    fake_ollama.models = {"qwen3:1.7b"}
    with TestClient(app) as c:
        yield c


def call(c, key, body):
    return c.post("/v1/chat", json=body, headers={"Authorization": f"Bearer {key}"})


@pytest.mark.parametrize("name", sorted(V01_KEYS))
def test_every_v01_key_still_works_unchanged(v01, name):
    r = call(v01, V01_KEYS[name], {"prompt": "Reponds en francais: combien font deux plus deux ?",
                                   "max_tokens": 32})
    assert r.status_code == 200, r.text
    body = r.json()
    # Champs lus par les clients V0.1 : présents, même sens.
    assert body["model"] == "qwen3:1.7b" and body["text"] == "4"


def test_v01_limits_are_preserved(v01):
    key = V01_KEYS["qualification"]
    assert call(v01, key, {"prompt": "x" * 6000, "max_tokens": 256}).status_code == 200
    assert call(v01, key, {"prompt": "x" * 6001}).status_code == 422
    assert call(v01, key, {"prompt": ""}).status_code == 422
    assert call(v01, key, {"prompt": "x", "max_tokens": 257}).status_code == 422
    big = v01.post("/v1/chat", content=b"x" * 32769,
                   headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    assert big.status_code == 413


def test_v01_auth_codes_are_preserved(v01):
    assert v01.post("/v1/chat", json={"prompt": "x"}).status_code == 401
    assert call(v01, "faux-" + "z" * 60, {"prompt": "x"}).status_code == 401
    assert v01.get("/healthz").status_code == 200


def test_changed_error_envelope_is_pinned(v01):
    """CHANGEMENT V0.1 → V20 : un client qui lit ``detail`` ne le trouve plus."""
    r = v01.post("/v1/chat", json={"prompt": "x"})
    assert "detail" not in r.json()
    assert r.json()["error"]["code"] == "unauthorized" and r.json()["error"]["request_id"]


def test_changed_unknown_fields_are_pinned(v01):
    """CHANGEMENT V0.1 → V20 : un champ inconnu (ignoré en V0.1) est refusé."""
    r = call(v01, V01_KEYS["kora-finance"], {"prompt": "x", "temperature": 0.2})
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"
