"""V21 : API d'administration en lecture, limitée au tenant appelant."""
from __future__ import annotations

import json
import time

import fakeredis
import httpx
import pytest
from fastapi.testclient import TestClient
from gateway.auth import digest
from gateway.config import Settings
from gateway.contracts import JobCreate, JobType
from gateway.main import create_app

ADMIN = "adm-" + "a" * 44
OTHER = "oth-" + "o" * 44
APPKEY = "app-" + "p" * 44
ROUTES = ["organization", "security", "config", "jobs", "documents", "audit"]


@pytest.fixture
def gw(tmp_path, fake_ollama):
    now = time.time()
    keys = tmp_path / "keys.json"
    keys.write_text(json.dumps({"version": 2, "credentials": [
        {"id": "kora-ops", "tenant": "kora-finance", "app": "kora-cockpit", "scopes": ["admin:read"],
         "sha256": digest(ADMIN)},
        {"id": "kora-app", "tenant": "kora-finance", "app": "kora-backend", "scopes": ["chat", "jobs:write"],
         "sha256": digest(APPKEY)},
        {"id": "kora-old", "tenant": "kora-finance", "app": "kora-backend", "scopes": ["chat"],
         "sha256": "0" * 64, "expires_at": now + 3600},
        {"id": "gt-root", "tenant": "guinea-tender-ia", "app": "gt-backend", "scopes": ["*"],
         "sha256": digest(OTHER)},
        {"id": "kora-off", "tenant": "kora-finance", "app": "kora-legacy", "scopes": ["chat"],
         "sha256": "1" * 64, "disabled": True},
    ]}))
    redis = fakeredis.FakeRedis()
    app = create_app(Settings(keys_file=keys, min_interval_s=0, database_url=None),
                     httpx.MockTransport(fake_ollama.handler), redis_client=redis)
    with TestClient(app) as tc:
        yield app, tc


def h(key):
    return {"Authorization": f"Bearer {key}"}


@pytest.mark.parametrize("route", ROUTES)
def test_admin_routes_require_admin_read(gw, route):
    _, c = gw
    assert c.get(f"/v1/admin/{route}").status_code == 401
    assert c.get(f"/v1/admin/{route}", headers=h(APPKEY)).status_code == 403


def test_organization_lists_only_the_callers_tenant_without_digests(gw):
    _, c = gw
    r = c.get("/v1/admin/organization", headers=h(ADMIN))
    assert r.status_code == 200
    body = r.json()
    assert body["tenant"] == "kora-finance"
    assert {x["id"] for x in body["credentials"]} == {"kora-ops", "kora-app", "kora-old"}
    assert body["applications"] == ["kora-backend", "kora-cockpit"]
    assert {x["id"]: x["status"] for x in body["credentials"]}["kora-old"] == "expiring"
    raw = r.text
    assert "gt-root" not in raw and "guinea" not in raw
    assert "sha256" not in raw and "0" * 64 not in raw and digest(ADMIN) not in raw


def test_other_tenant_sees_only_itself(gw):
    _, c = gw
    body = c.get("/v1/admin/organization", headers=h(OTHER)).json()
    assert body["tenant"] == "guinea-tender-ia"
    assert [x["id"] for x in body["credentials"]] == ["gt-root"]


def test_security_checks_reflect_real_state(gw):
    _, c = gw
    checks = {x["id"]: x for x in c.get("/v1/admin/security", headers=h(OTHER)).json()["checks"]}
    assert checks["no_wildcard_keys"]["ok"] is False
    assert checks["quotas_enforced"]["ok"] is False
    assert checks["openapi_hidden"]["ok"] is True
    kora = {x["id"]: x for x in c.get("/v1/admin/security", headers=h(ADMIN)).json()["checks"]}
    assert kora["no_wildcard_keys"]["ok"] is True
    assert kora["rotation_pending"]["ok"] is False


def test_config_is_a_whitelist_without_urls_or_paths(gw):
    _, c = gw
    r = c.get("/v1/admin/config", headers=h(ADMIN))
    assert r.status_code == 200
    body = r.json()
    assert body["profile"] == "ultra-lite" and body["queue_enabled"] is True and body["database_enabled"] is False
    assert "ollama" not in r.text and "http" not in r.text and "keys.json" not in r.text


def test_jobs_lists_active_jobs_of_the_tenant_only(gw):
    app, c = gw
    q = app.state.queue
    mine, _ = q.enqueue("kora-finance", JobCreate(type=JobType.OCR, payload={"n": 1}))
    q.enqueue("guinea-tender-ia", JobCreate(type=JobType.OCR, payload={"n": 2}))
    body = c.get("/v1/admin/jobs", headers=h(ADMIN)).json()
    assert body["tenant"] == "kora-finance" and body["scope"] == "active"
    assert [j["id"] for j in body["jobs"]] == [mine.id]
    assert "payload" not in body["jobs"][0]


def test_jobs_unavailable_without_queue(gw):
    app, c = gw
    app.state.queue = None
    r = c.get("/v1/admin/jobs", headers=h(ADMIN))
    assert r.status_code == 503 and r.json()["error"]["code"] == "queue_unavailable"


@pytest.mark.parametrize("route", ["documents", "audit"])
def test_db_routes_unavailable_in_ultra_lite(gw, route):
    _, c = gw
    r = c.get(f"/v1/admin/{route}", headers=h(ADMIN))
    assert r.status_code == 503 and r.json()["error"]["code"] == "database_unavailable"


def test_limit_is_bounded(gw):
    _, c = gw
    assert c.get("/v1/admin/audit?limit=501", headers=h(ADMIN)).status_code == 422
    assert c.get("/v1/admin/documents?limit=0", headers=h(ADMIN)).status_code == 422
