"""The SDK uses real ASGI routes and an in-memory queue, never a customer backend."""

import json
import secrets
import sys
from pathlib import Path

import fakeredis
import httpx
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sdk/python"))
from dsig_gateway import GatewayClient, GatewayError  # noqa: E402
from dsig_gateway.integrations import CATALOG, GatewayFeature  # noqa: E402
from gateway.auth import digest  # noqa: E402
from gateway.config import Settings  # noqa: E402
from gateway.main import create_app  # noqa: E402

APPS = (
    "kora-finance",
    "guinea-tender-ia",
    "minefleet-360",
    "makitiplus",
    "agri360-africa",
    "rights360-africa",
    "guineacare",
    "gestion-scolaire-pro",
)


@pytest.mark.parametrize("product", APPS)
def test_queue_receipt(product, tmp_path, monkeypatch, fake_ollama):
    monkeypatch.setenv("DSIG_AI_SYNTHETIC_DATA", "1")
    monkeypatch.setenv(CATALOG[product]["flag"], "1")
    keys = [secrets.token_hex(24) for _ in range(4)]
    credentials = [
        dict(
            id=f"cred-{i}",
            tenant=tenant,
            app=product,
            sha256=digest(keys[i]),
            scopes=["jobs:read"] if i == 2 else ["jobs:read", "jobs:write"],
        )
        for i, tenant in enumerate(["demo-a", "demo-b", "demo-a"])
    ]
    path = tmp_path / "keys.json"
    path.write_text(json.dumps(dict(version=2, credentials=credentials)))
    settings = Settings(keys_file=path, min_interval_s=0, quotas_enabled=True)
    gateway = create_app(
        settings, httpx.MockTransport(fake_ollama.handler), redis_client=fakeredis.FakeRedis()
    )
    with TestClient(gateway) as transport:

        def client(i):
            return GatewayClient("http://testserver", keys[i], http_client=transport, max_retries=0)

        def submit(gw):
            return gw.submit_job(
                "ml_anomaly", {"rows": [{"value": i} for i in range(25)]}, idempotency_key="demo-batch-001"
            )

        feature = GatewayFeature(product, lambda: client(0))
        first = feature.run("submit", submit)
        assert first.ok, first.reason
        receipt = first.value["id"]
        assert feature.run("submit", submit).value["id"] == receipt
        assert submit(client(1))["id"] != receipt
        for operation, status in [
            (lambda: submit(client(3)), 401),
            (lambda: submit(client(2)), 403),
            (lambda: client(1).job(receipt), 404),
            (lambda: client(1).cancel_job(receipt), 404),
        ]:
            with pytest.raises(GatewayError) as caught:
                operation()
            assert caught.value.status == status
            assert caught.value.request_id
        assert client(2).job(receipt)["status"] == "queued"
        assert client(0).cancel_job(receipt)["status"] == "cancelled"
        queue = gateway.state.queue
        gateway.state.queue = None
        failed = feature.run("submit", submit, fallback="manual")
        assert (failed.ok, failed.value, failed.reason) == (False, "manual", "unavailable")
        assert failed.request_id
        gateway.state.queue = queue
        recovered = feature.run("read", lambda gw: gw.job(receipt))
        assert recovered.ok and recovered.value["status"] == "cancelled"
        assert not fake_ollama.calls
