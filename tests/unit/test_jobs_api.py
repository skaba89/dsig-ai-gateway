from __future__ import annotations

import json

import fakeredis
import httpx
import pytest
from conftest import V2_KEY, bearer
from fastapi.testclient import TestClient
from gateway.auth import digest
from gateway.config import Settings
from gateway.main import create_app

OTHER_KEY = "other-" + "o" * 44


@pytest.fixture
def api(tmp_path, fake_ollama):
    p = tmp_path / "keys.json"
    p.write_text(json.dumps({"version": 2, "credentials": [
        {"id": "c1", "tenant": "kora-finance", "app": "kb", "scopes": ["jobs:write", "jobs:read"],
         "sha256": digest(V2_KEY)},
        {"id": "c2", "tenant": "guinea-tender-ia", "app": "gt", "scopes": ["jobs:write", "jobs:read"],
         "sha256": digest(OTHER_KEY)},
    ]}))
    app = create_app(Settings(keys_file=p), httpx.MockTransport(fake_ollama.handler),
                     redis_client=fakeredis.FakeRedis())
    with TestClient(app) as c:
        yield c


def test_create_get_cancel(api):
    r = api.post("/v1/jobs", json={"type": "ocr", "payload": {"d": 1}}, headers=bearer(V2_KEY))
    assert r.status_code == 202, r.text
    jid = r.json()["id"]
    assert r.json()["tenant"] == "kora-finance"
    assert api.get(f"/v1/jobs/{jid}", headers=bearer(V2_KEY)).json()["status"] == "queued"
    assert api.delete(f"/v1/jobs/{jid}", headers=bearer(V2_KEY)).json()["status"] == "cancelled"


def test_replay_returns_200_same_job(api):
    body = {"type": "ocr", "payload": {"d": 2}, "idempotency_key": "order-" + "7" * 8}
    a = api.post("/v1/jobs", json=body, headers=bearer(V2_KEY))
    b = api.post("/v1/jobs", json=body, headers=bearer(V2_KEY))
    assert (a.status_code, b.status_code) == (202, 200) and a.json()["id"] == b.json()["id"]


def test_cross_tenant_access_is_404(api):
    jid = api.post("/v1/jobs", json={"type": "ocr"}, headers=bearer(V2_KEY)).json()["id"]
    assert api.get(f"/v1/jobs/{jid}", headers=bearer(OTHER_KEY)).status_code == 404
    assert api.delete(f"/v1/jobs/{jid}", headers=bearer(OTHER_KEY)).status_code == 404


def test_tenant_cannot_be_spoofed_in_body(api):
    r = api.post("/v1/jobs", json={"type": "ocr", "tenant": "guinea-tender-ia"}, headers=bearer(V2_KEY))
    assert r.status_code == 422


def test_disabled_types_refused(api):
    for t in ("stt", "tts", "vision"):
        assert api.post("/v1/jobs", json={"type": t}, headers=bearer(V2_KEY)).status_code == 400


def test_scope_required(client):
    # Le client par defaut n'a que le scope chat, et pas de file configuree.
    r = client.post("/v1/jobs", json={"type": "ocr"}, headers=bearer(V2_KEY))
    assert r.status_code in (403, 503)


def test_queue_unconfigured_is_503(tmp_path, fake_ollama):
    p = tmp_path / "k.json"
    p.write_text(json.dumps({"version": 2, "credentials": [
        {"id": "c1", "tenant": "kora-finance", "app": "kb", "scopes": ["*"], "sha256": digest(V2_KEY)}]}))
    with TestClient(create_app(Settings(keys_file=p), httpx.MockTransport(fake_ollama.handler))) as c:
        assert c.post("/v1/jobs", json={"type": "ocr"}, headers=bearer(V2_KEY)).status_code == 503
