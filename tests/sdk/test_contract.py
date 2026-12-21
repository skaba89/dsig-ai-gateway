"""Contrat SDK Python <-> passerelle réelle (application FastAPI, Ollama simulé).

Le SDK parle à la vraie application (validation Pydantic, authentification,
quotas Valkey via fakeredis) : un champ mal nommé, un scope ou un code
d'erreur divergent font échouer ces tests. Le modèle est simulé : ces tests
prouvent le contrat HTTP, jamais la qualité des réponses.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import fakeredis
import pytest
from conftest import create_app_with_fake_ollama
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sdk" / "python"))
from dsig_gateway import (  # noqa: E402
    AuthenticationError,
    GatewayClient,
    InvalidRequestError,
    PermissionDeniedError,
    QuotaExceededError,
    UnavailableError,
    types,
)
from gateway.auth import digest  # noqa: E402
from gateway.config import Settings  # noqa: E402

FULL = "full-" + "f" * 44
VIEWER = "view-" + "v" * 44
SCHOOL = "school-" + "s" * 44
# Chaque opération /v1 de l'OpenAPI doit être couverte par une méthode du SDK.
COVERAGE = {
    ("POST", "/v1/chat/stream"): "chat_stream", ("POST", "/v1/structured"): "structured",
    ("POST", "/v1/chat"): "chat", ("GET", "/v1/models"): "models", ("GET", "/v1/usage"): "usage",
    ("POST", "/v1/jobs"): "submit_job", ("GET", "/v1/jobs/{job_id}"): "job",
    ("DELETE", "/v1/jobs/{job_id}"): "cancel_job", ("POST", "/v1/documents/extract"): "extract",
    ("POST", "/v1/documents/analyze"): "analyze",
    ("POST", "/v1/rag/documents"): "rag_ingest", ("POST", "/v1/rag/query"): "rag_query",
    ("DELETE", "/v1/rag/documents/{document_id}"): "rag_delete",
    ("GET", "/v1/admin/organization"): "admin_organization", ("GET", "/v1/admin/security"): "admin_security",
    ("GET", "/v1/admin/config"): "admin_config", ("GET", "/v1/admin/jobs"): "admin_jobs",
    ("GET", "/v1/admin/documents"): "admin_documents", ("GET", "/v1/admin/audit"): "admin_audit",
    ("POST", "/v1/quality/dossiers"): "quality_submit",
    ("GET", "/v1/quality/dossiers/{dossier_id}"): "quality_dossier",
    ("POST", "/v1/quality/dossiers/{dossier_id}/decision"): "quality_decide",
    ("GET", "/v1/quality/dossiers/{dossier_id}/history"): "quality_history",
}


@pytest.fixture
def gw(tmp_path, fake_ollama):
    keys = tmp_path / "keys.json"
    keys.write_text(json.dumps({"version": 2, "credentials": [
        {"id": "c-full", "tenant": "kora-finance", "app": "kora-backend", "scopes": ["*"], "sha256": digest(FULL)},
        {"id": "c-view", "tenant": "kora-finance", "app": "kora-cockpit", "scopes": ["models:read", "usage:read"],
         "sha256": digest(VIEWER)},
        {"id": "c-school", "tenant": "gestion-scolaire-pro", "app": "school-backend",
         "scopes": ["jobs:read", "jobs:write"], "sha256": digest(SCHOOL)},
    ]}))
    plans = tmp_path / "plans.json"
    base = json.loads((ROOT / "app/gateway/quotas/plans.json").read_text("utf-8"))
    base["plans"]["starter"]["limits"]["requests_per_day"] = 3
    plans.write_text(json.dumps(base))
    fake_ollama.models = {"qwen3:4b-q4_K_M"}
    app = create_app_with_fake_ollama(
        Settings(keys_file=keys, model="qwen3:4b-q4_K_M", allowed_models=("qwen3:4b-q4_K_M",),
                 min_interval_s=0, max_wait_s=1, quotas_enabled=True, plans_file=plans),
        fake_ollama, redis_client=fakeredis.FakeRedis(),
    )
    with TestClient(app) as tc:
        yield app, tc


def sdk(tc, key=FULL):
    return GatewayClient("http://testserver", key, http_client=tc, max_retries=0)


def test_shared_transport_keeps_tenant_and_job_idempotency_separate(gw):
    _, tc = gw
    kora = sdk(tc)
    school = sdk(tc, SCHOOL)
    body = {"synthetic": True}
    request_id = "d09-fixture-1"
    kora_job = kora.submit_job("ocr", body, idempotency_key=request_id)
    school_job = school.submit_job("ocr", body, idempotency_key=request_id)
    assert kora_job["tenant"] == "kora-finance"
    assert school_job["tenant"] == "gestion-scolaire-pro"
    assert kora_job["id"] != school_job["id"]
    assert kora.submit_job("ocr", body, idempotency_key=request_id)["id"] == kora_job["id"]
    with pytest.raises(InvalidRequestError) as err:
        school.job(kora_job["id"])
    assert err.value.status == 404
    with pytest.raises(PermissionDeniedError):
        school.admin_organization()


def test_every_v1_operation_is_covered_by_the_sdk():
    spec = json.loads((ROOT / "docs/openapi.json").read_text("utf-8"))
    ops = {(m.upper(), p) for p, item in spec["paths"].items() if p.startswith("/v1/") for m in item}
    assert ops == set(COVERAGE)
    assert all(callable(getattr(GatewayClient, name)) for name in COVERAGE.values())


def test_chat_models_and_usage_round_trip(gw):
    _, tc = gw
    c = sdk(tc)
    r = c.chat("Combien font 2+2 ?", max_tokens=16, request_id="sdk-contract-0001")
    assert set(r) <= set(types.ChatResponse.__annotations__) and r["text"] == "4"
    assert r["request_id"] == "sdk-contract-0001"
    m = c.models()
    assert m["default_model"] == "qwen3:4b-q4_K_M" and {"name", "engine", "licence"} <= set(m["models"][0])
    u = c.usage()
    assert (u["tenant"], u["app"], u["plan"]) == ("kora-finance", "kora-backend", "starter")
    chat_day = next(x for x in u["limits"] if x["counter"] == "requests_per_day")
    assert (chat_day["used"], chat_day["limit"]) == (1, 3)


def test_quota_exhaustion_surfaces_as_quota_exceeded(gw):
    _, tc = gw
    c = sdk(tc)
    for _ in range(3):
        c.chat("x", max_tokens=4)
    with pytest.raises(QuotaExceededError) as e:
        c.chat("x", max_tokens=4)
    assert e.value.status == 429 and e.value.retry_after and e.value.retry_after > 0


def test_jobs_lifecycle_and_idempotency(gw):
    _, tc = gw
    c = sdk(tc)
    a = c.submit_job("ocr", {"document": "d1"}, idempotency_key="facture-2026-0001")
    b = c.submit_job("ocr", {"document": "d1"}, idempotency_key="facture-2026-0001")
    assert a["id"] == b["id"] and a["status"] == "queued"
    assert c.job(a["id"])["status"] == "queued"
    assert c.cancel_job(a["id"])["status"] == "cancelled"
    with pytest.raises(InvalidRequestError) as e:
        c.job("00000000-0000-0000-0000-000000000000")
    assert e.value.status == 404


def test_auth_and_scope_errors_are_typed(gw):
    _, tc = gw
    with pytest.raises(AuthenticationError):
        sdk(tc, "nope-" + "n" * 44).models()
    with pytest.raises(PermissionDeniedError):
        sdk(tc, VIEWER).chat("x")
    assert sdk(tc, VIEWER).models()["engine_state"] in ("up", "down", "unknown")


def test_admin_read_round_trip(gw):
    """V21 : le SDK lit l'administration du tenant ; la clé viewer est refusée."""
    _, tc = gw
    c = sdk(tc)
    org = c.admin_organization()
    assert org["tenant"] == "kora-finance"
    assert {x["id"] for x in org["credentials"]} == {"c-full", "c-view"}
    assert all("sha256" not in x for x in org["credentials"])
    assert {x["id"] for x in c.admin_security()["checks"]} >= {"no_wildcard_keys", "quotas_enforced"}
    assert c.admin_config()["quotas_enabled"] is True
    job = c.submit_job("ocr", {"document": "adm"})
    assert [j["id"] for j in c.admin_jobs()["jobs"]] == [job["id"]]
    with pytest.raises(UnavailableError):
        c.admin_documents()
    with pytest.raises(UnavailableError):
        c.admin_audit(limit=10)
    with pytest.raises(PermissionDeniedError):
        sdk(tc, VIEWER).admin_organization()


def test_chat_stream_sdk_parses_terminal_without_retry():
    import httpx

    def reply(request):
        assert request.url.path == "/v1/chat/stream"
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, content=(
            'event: delta\ndata: {"text":"Bonjour"}\n\n'
            'event: done\ndata: {"model":"qwen3:8b","usage":{}}\n\n'
        ))
    with GatewayClient("http://testserver", FULL, transport=httpx.MockTransport(reply)) as client:
        events = list(client.chat_stream("Bonjour"))
    assert [event["event"] for event in events] == ["delta", "done"]
    assert events[0]["data"]["text"] == "Bonjour"
