"""Synthetic transports only. No application deployment or network access."""

import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sdk" / "python"))
from dsig_gateway import GatewayClient  # noqa: E402
from dsig_gateway.integrations import CATALOG, GatewayFeature  # noqa: E402

APPS = (
    "kora-finance", "guinea-tender-ia", "minefleet-360", "makitiplus",
    "agri360-africa", "rights360-africa", "guineacare", "gestion-scolaire-pro",
)


@pytest.mark.parametrize("app", APPS)
def test_independent_activation_and_recovery(app, monkeypatch):
    flags = [CATALOG[name]["flag"] for name in APPS]
    assert len(set(flags)) == len(APPS)
    for flag in flags:
        monkeypatch.delenv(flag, raising=False)
    monkeypatch.setenv("DSIG_AI_SYNTHETIC_DATA", "1")
    monkeypatch.setenv(CATALOG[app]["flag"], "1")
    calls = []

    def respond(request):
        calls.append(request.url.path)
        if len(calls) == 1:
            raise httpx.ConnectError("offline", request=request)
        return httpx.Response(200, json={"text": "ok", "model": "m"})

    def client():
        return GatewayClient("http://gw", "x" * 48, transport=httpx.MockTransport(respond), max_retries=0)

    def invoke(feature):
        return feature.run("probe", lambda gw: gw.chat("synthetic")["text"], fallback="manual")

    for other in APPS:
        if other != app:
            assert invoke(GatewayFeature(other, client)).reason == "disabled"
    assert not calls
    feature = GatewayFeature(app, client, failure_threshold=3)
    failed = invoke(feature)
    assert (failed.ok, failed.value, failed.reason) == (False, "manual", "unavailable")
    recovered = invoke(feature)
    assert (recovered.ok, recovered.value) == (True, "ok")
    assert len(calls) == 2
