"""Fondation V11-V20 : corrélation, métriques, point d'extension des quotas."""
from __future__ import annotations

import json
from contextlib import asynccontextmanager

from conftest import V2_KEY, bearer, create_app_with_fake_ollama
from fastapi.testclient import TestClient
from gateway.auth import digest
from gateway.config import Settings
from gateway.quota import QuotaExceeded, Reservation

METRICS_KEY = "metrics-" + "m" * 40


def test_correlation_id_propagated_when_well_formed(client):
    r = client.get("/healthz", headers={"X-Request-ID": "kora-req-0001"})
    assert r.headers["X-Request-ID"] == "kora-req-0001"


def test_correlation_id_replaced_when_malformed(client):
    for bad in ["short", "a" * 80, "x\r\nInjected: 1", "../../etc"]:
        r = client.get("/healthz", headers={"X-Request-ID": bad})
        assert r.headers["X-Request-ID"] != bad
        assert len(r.headers["X-Request-ID"]) == 32


def _metrics_client(tmp_path, fake_ollama, quotas=None):
    keys = tmp_path / "k.json"
    keys.write_text(json.dumps({"version": 2, "credentials": [
        {"id": "c1", "tenant": "kora-finance", "app": "kora-backend", "scopes": ["chat"],
         "sha256": digest(V2_KEY)},
        {"id": "prom", "tenant": "dsig-ops", "app": "prometheus", "scopes": ["metrics:read"],
         "sha256": digest(METRICS_KEY)},
    ]}))
    app = create_app_with_fake_ollama(Settings(keys_file=keys, model="qwen3:0.6b",
                                                allowed_models=("qwen3:0.6b",),
                                                min_interval_s=0, max_wait_s=1), fake_ollama)
    if quotas is not None:
        app.state.quotas = quotas
    return TestClient(app)


def test_metrics_require_dedicated_scope(tmp_path, fake_ollama):
    with _metrics_client(tmp_path, fake_ollama) as c:
        assert c.get("/metrics").status_code == 401
        assert c.get("/metrics", headers=bearer(V2_KEY)).status_code == 403
        assert c.get("/metrics", headers=bearer(METRICS_KEY)).status_code == 200


def test_metrics_count_inference_and_tokens_without_content(tmp_path, fake_ollama):
    with _metrics_client(tmp_path, fake_ollama) as c:
        assert c.post("/v1/chat", json={"prompt": "secret-prompt-xyz"},
                      headers=bearer(V2_KEY)).status_code == 200
        c.get("/v1/jobs/abc123", headers=bearer(V2_KEY))
        body = c.get("/metrics", headers=bearer(METRICS_KEY)).text
    assert 'dsig_inference_total{model="qwen3:0.6b",outcome="ok"} 1.0' in body
    assert 'dsig_tokens_total{direction="prompt",tenant="kora-finance"} 12.0' in body
    # Gabarit de route, jamais l'identifiant ; jamais le contenu du prompt.
    assert 'route="/v1/jobs/{job_id}"' in body
    assert "abc123" not in body and "secret-prompt-xyz" not in body


class RecordingQuotas:
    def __init__(self, refuse: bool = False) -> None:
        self.refuse = refuse
        self.committed: list[Reservation] = []
        self.released: list[Reservation] = []

    @asynccontextmanager
    async def guard(self, principal, kind, units=1, idempotency_key=None, estimate_tokens=0):
        if self.refuse:
            raise QuotaExceeded("requests_per_day", 3600)
        res = Reservation(kind=kind, units=units)
        try:
            yield res
        except BaseException:
            self.released.append(res)
            raise
        self.committed.append(res)

    def priority_floor(self, principal):
        return 0

    def max_document_bytes(self, principal):
        return None

    def usage(self, principal):
        return None


def test_quota_refusal_is_429_with_retry_after_and_no_inference(tmp_path, fake_ollama):
    with _metrics_client(tmp_path, fake_ollama, RecordingQuotas(refuse=True)) as c:
        r = c.post("/v1/chat", json={"prompt": "x"}, headers=bearer(V2_KEY))
        assert r.status_code == 429
        assert r.json()["error"]["code"] == "quota_exceeded"
        assert r.headers["Retry-After"] == "3600"
        assert fake_ollama.calls == []
        assert 'dsig_quota_rejections_total{counter="requests_per_day",tenant="kora-finance"} 1.0' \
            in c.get("/metrics", headers=bearer(METRICS_KEY)).text


def test_quota_committed_with_real_tokens_and_released_on_failure(tmp_path, fake_ollama):
    q = RecordingQuotas()
    with _metrics_client(tmp_path, fake_ollama, q) as c:
        assert c.post("/v1/chat", json={"prompt": "x"}, headers=bearer(V2_KEY)).status_code == 200
        fake_ollama.fail = True
        assert c.post("/v1/chat", json={"prompt": "x"}, headers=bearer(V2_KEY)).status_code == 503
    assert [(r.kind, r.tokens) for r in q.committed] == [("chat", 13)]
    assert [r.kind for r in q.released] == ["chat"]
