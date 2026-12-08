from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sdk" / "python"))
from dsig_gateway import GatewayClient, GatewayError  # noqa: E402

KEY = "k" * 48


def client(handler, **kw):
    return GatewayClient("http://gw", KEY, transport=httpx.MockTransport(handler), max_retry_wait_s=0, **kw)


def test_chat_sends_bearer_and_parses():
    def h(req):
        assert req.headers["Authorization"] == f"Bearer {KEY}"
        return httpx.Response(200, json={"text": "4", "model": "qwen3:0.6b", "request_id": "r1"})

    r = client(h).chat("2+2")
    assert (r.text, r.model, r.request_id) == ("4", "qwen3:0.6b", "r1")


def test_retries_on_429_then_succeeds():
    calls = []

    def h(req):
        calls.append(1)
        if len(calls) < 3:
            return httpx.Response(429, headers={"Retry-After": "0"}, json={"error": {"code": "busy"}})
        return httpx.Response(200, json={"text": "ok", "model": "m"})

    assert client(h).chat("x").text == "ok" and len(calls) == 3


def test_gives_up_and_raises_structured_error():
    h = lambda req: httpx.Response(429, json={"error": {"code": "busy", "request_id": "r9"}})  # noqa: E731
    with pytest.raises(GatewayError) as e:
        client(h, max_retries=1).chat("x")
    assert (e.value.status, e.value.code, e.value.request_id) == (429, "busy", "r9")


def test_4xx_not_retried():
    calls = []

    def h(req):
        calls.append(1)
        return httpx.Response(401, json={"error": {"code": "unauthorized"}})

    with pytest.raises(GatewayError):
        client(h).chat("x")
    assert len(calls) == 1


def test_submit_job_always_has_idempotency_key():
    seen = []

    def h(req):
        seen.append(json.loads(req.content))
        return httpx.Response(202, json={"id": "j1", "status": "queued"})

    c = client(h)
    c.submit_job("ocr", {"a": 1})
    c.submit_job("ocr", {"a": 1}, idempotency_key="facture-2026-0001")
    assert len(seen[0]["idempotency_key"]) >= 8 and seen[1]["idempotency_key"] == "facture-2026-0001"


def test_rejects_missing_key():
    with pytest.raises(ValueError):
        GatewayClient("http://gw", "")
