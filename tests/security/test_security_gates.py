"""Barrieres de securite non regressives (lot G).

Ces tests decouvrent les routes AUTOMATIQUEMENT : toute nouvelle route /v1
ajoutee sans authentification fera echouer la CI.
"""
from __future__ import annotations

import json
import logging

import fakeredis
import httpx
import pytest
from conftest import V2_KEY, bearer
from fastapi.testclient import TestClient
from gateway.auth import digest
from gateway.config import Settings
from gateway.main import create_app

PUBLIC = {"/healthz", "/readyz"}
ALL_SCOPES_KEY = "all-" + "a" * 44
NO_SCOPE_KEY = "none-" + "n" * 44


@pytest.fixture
def app(tmp_path, fake_ollama):
    p = tmp_path / "keys.json"
    p.write_text(json.dumps({"version": 2, "credentials": [
        {"id": "c-all", "tenant": "kora-finance", "app": "kb", "scopes": ["*"], "sha256": digest(ALL_SCOPES_KEY)},
        {"id": "c-none", "tenant": "kora-finance", "app": "kb", "scopes": [], "sha256": digest(NO_SCOPE_KEY)},
        {"id": "c-chat", "tenant": "kora-finance", "app": "kb", "scopes": ["chat"], "sha256": digest(V2_KEY)},
    ]}))
    return create_app(Settings(keys_file=p, min_interval_s=0), httpx.MockTransport(fake_ollama.handler),
                      redis_client=fakeredis.FakeRedis())


def routes(app):
    # Schema OpenAPI genere (API publique) : couvre les routeurs imbriques.
    for path, ops in app.openapi()["paths"].items():
        for method in ops:
            yield method.upper(), path


def call(c, method, path, headers):
    path = path.replace("{job_id}", "0" * 32)
    kw = {"headers": {**headers, "Content-Type": "application/json"}}
    if method in {"POST", "PUT", "PATCH"}:
        kw["content"] = b"{}"
    return c.request(method, path, **kw)


def test_every_non_public_route_requires_authentication(app):
    with TestClient(app) as c:
        checked = 0
        for method, path in routes(app):
            if path in PUBLIC:
                continue
            for headers in ({}, {"Authorization": "Bearer " + "x" * 48}, {"Authorization": "Basic Zm9vOmJhcg=="}):
                r = call(c, method, path, headers)
                assert r.status_code == 401, (method, path, headers, r.status_code)
            checked += 1
        assert checked >= 5  # chat, jobs x3, documents (+ rag)


def test_every_non_public_route_enforces_a_scope(app):
    with TestClient(app) as c:
        for method, path in routes(app):
            if path in PUBLIC:
                continue
            r = call(c, method, path, bearer(NO_SCOPE_KEY))
            assert r.status_code == 403, (method, path, r.status_code)


def test_errors_never_echo_input_or_leak_internals(app):
    marker = "SECRET-CANARY-91f3"
    with TestClient(app) as c:
        for body in ({"prompt": marker, "max_tokens": 99999}, {"prompt": 1, "x": marker}):
            r = c.post("/v1/chat", json=body, headers=bearer(V2_KEY))
            assert r.status_code == 422 and marker not in r.text
            assert "Traceback" not in r.text and "File \"" not in r.text
        r = c.post("/v1/chat", content=b"{not json", headers={**bearer(V2_KEY), "Content-Type": "application/json"})
        assert r.status_code == 422 and "Traceback" not in r.text


def test_api_keys_and_prompts_never_logged(app, caplog):
    caplog.set_level(logging.DEBUG)
    with TestClient(app) as c:
        c.post("/v1/chat", json={"prompt": "PROMPT-CANARY-77"}, headers=bearer(V2_KEY))
        c.post("/v1/chat", json={"prompt": "x"}, headers=bearer("wrong-" + "w" * 40))
    logs = caplog.text
    assert V2_KEY not in logs and "wrong-" not in logs and "PROMPT-CANARY-77" not in logs
    assert '"tenant": "kora-finance"' in logs  # l'audit garde le tenant, pas le contenu


def test_no_cors_and_hardening_headers(app):
    with TestClient(app) as c:
        r = c.get("/healthz", headers={"Origin": "https://evil.example"})
        assert "access-control-allow-origin" not in {k.lower() for k in r.headers}
        pre = c.options("/v1/chat", headers={"Origin": "https://evil.example",
                                             "Access-Control-Request-Method": "POST"})
        assert "access-control-allow-origin" not in {k.lower() for k in pre.headers}
        r = c.post("/v1/chat", json={"prompt": "x"}, headers=bearer(V2_KEY))
        assert r.headers["X-Content-Type-Options"] == "nosniff"
        assert r.headers["Cache-Control"] == "no-store"
        assert "server" not in {k.lower() for k in r.headers} or "uvicorn" not in r.headers.get("server", "")


def test_openapi_and_docs_not_exposed(app):
    with TestClient(app) as c:
        for path in ("/v1/openapi.json", "/openapi.json", "/docs", "/redoc"):
            assert c.get(path).status_code == 404


def test_tenant_identity_comes_only_from_the_key(app):
    with TestClient(app) as c:
        for field in ("tenant", "tenant_id", "_tenant"):
            r = c.post("/v1/jobs", json={"type": "ocr", field: "guinea-tender-ia"},
                       headers=bearer(ALL_SCOPES_KEY))
            assert r.status_code == 422, field
        r = c.post("/v1/jobs", json={"type": "ocr", "payload": {"_tenant": "guinea-tender-ia"}},
                   headers=bearer(ALL_SCOPES_KEY))
        assert r.status_code == 202 and r.json()["tenant"] == "kora-finance"


@pytest.mark.parametrize("duplicate_field", ["sha256", "id"])
def test_ambiguous_credentials_fail_closed(app, duplicate_field):
    path = app.state.settings.keys_file
    data = json.loads(path.read_text(encoding="utf-8"))
    credentials = data["credentials"]
    credentials[1]["tenant"] = "another-tenant"
    credentials[1][duplicate_field] = credentials[0][duplicate_field]
    path.write_text(json.dumps(data), encoding="utf-8")
    with TestClient(app) as client:
        response = client.post("/v1/chat", json={"prompt": "synthetic"}, headers=bearer(ALL_SCOPES_KEY))
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "key_store_invalid"


def test_no_paid_provider_or_external_ai_endpoint_in_code():
    """Phase 4 : aucun fournisseur IA payant ni repli commercial dans le code livre."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    forbidden = ("api.openai.com", "api.anthropic.com", "generativelanguage.googleapis.com",
                 "api.mistral.ai", "api.cohere", "OPENAI_API_KEY", "ANTHROPIC_API_KEY")
    offenders = []
    for path in [*root.glob("app/**/*.py"), *root.glob("ml/**/*.py"), *root.glob("compose*.yaml"),
                 *[p for p in root.glob("scripts/*") if p.is_file()]]:
        text = path.read_text("utf-8", errors="ignore")
        offenders += [f"{path.name}:{f}" for f in forbidden if f in text]
    assert offenders == []
