"""SDK Python : politique de nouvelle tentative et erreurs (transport simulé)."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sdk" / "python"))
import dsig_gateway  # noqa: E402
from dsig_gateway import (  # noqa: E402
    AuthenticationError,
    DeadlineExceededError,
    GatewayClient,
    GatewayError,
    InvalidRequestError,
    QuotaExceededError,
    RateLimitedError,
    UnavailableError,
)

KEY = "k" * 48


def err(status, code, headers=None, rid="r9"):
    return httpx.Response(status, headers=headers, json={"error": {"code": code, "message": "m", "request_id": rid}})


def client(handler, **kw):
    return GatewayClient("http://gw", KEY, transport=httpx.MockTransport(handler), max_retry_wait_s=0, **kw)


def test_shared_http_client_keeps_gateway_keys_isolated():
    seen = []

    def handle(request):
        seen.append(request.headers["Authorization"])
        return httpx.Response(200, json={"models": []})

    second_key = "s" * 48
    with httpx.Client(base_url="http://gw", transport=httpx.MockTransport(handle),
                      auth=("shared", "default")) as http:
        first = GatewayClient("http://gw", KEY, http_client=http)
        second = GatewayClient("http://gw", second_key, http_client=http)
        first.models()
        second.models()
        assert "Authorization" not in http.headers

    assert seen == [f"Bearer {KEY}", f"Bearer {second_key}"]


def test_redirect_does_not_send_document_to_another_host():
    seen = []

    def handle(request):
        seen.append(request.url.host)
        return httpx.Response(307, headers={"Location": "https://other.invalid/documents"}, json=[])

    with httpx.Client(base_url="http://gw", transport=httpx.MockTransport(handle), follow_redirects=True) as http:
        gateway = GatewayClient("http://gw", KEY, http_client=http)
        with pytest.raises(GatewayError) as err:
            gateway.extract("synthese.pdf", b"fixture synthetique")
    assert err.value.status == 307
    assert seen == ["gw"]


def test_chat_sends_bearer_user_agent_request_id_and_parses():
    def h(req):
        assert req.headers["Authorization"] == f"Bearer {KEY}"
        assert req.headers["User-Agent"].startswith("dsig-gateway-python/")
        assert req.headers["X-Request-ID"] == "kora-req-000001"
        assert json.loads(req.content) == {"prompt": "2+2", "max_tokens": 128, "model": "qwen3:1.7b"}
        return httpx.Response(200, json={"text": "4", "model": "qwen3:1.7b", "request_id": "kora-req-000001"})

    r = client(h).chat("2+2", model="qwen3:1.7b", request_id="kora-req-000001")
    assert (r["text"], r["model"], r["request_id"]) == ("4", "qwen3:1.7b", "kora-req-000001")


def test_busy_429_is_retried_then_succeeds():
    calls = []

    def h(req):
        calls.append(1)
        if len(calls) < 3:
            return err(429, "rate_limited", {"Retry-After": "0"})
        return httpx.Response(200, json={"text": "ok", "model": "m"})

    assert client(h).chat("x")["text"] == "ok" and len(calls) == 3


def test_quota_exceeded_is_never_retried_and_exposes_retry_after():
    calls = []

    def h(req):
        calls.append(1)
        return err(429, "quota_exceeded", {"Retry-After": "3600"})

    with pytest.raises(QuotaExceededError) as e:
        client(h).chat("x")
    assert len(calls) == 1 and e.value.retry_after == 3600 and e.value.request_id == "r9"


def test_gives_up_after_bounded_retries_with_typed_error():
    calls = []

    def h(req):
        calls.append(1)
        return err(503, "no_model_available")

    with pytest.raises(UnavailableError) as e:
        client(h, max_retries=2).models()
    assert len(calls) == 3 and (e.value.status, e.value.code) == (503, "no_model_available")


@pytest.mark.parametrize(("status", "cls"), [(401, AuthenticationError), (413, InvalidRequestError),
                                             (422, InvalidRequestError)])
def test_4xx_not_retried(status, cls):
    calls = []

    def h(req):
        calls.append(1)
        return err(status, "x")

    with pytest.raises(cls):
        client(h).chat("x")
    assert len(calls) == 1


def test_read_timeout_not_retried_for_chat_but_retried_for_idempotent_calls():
    calls = {"chat": 0, "job": 0}

    def h(req):
        kind = "chat" if req.url.path == "/v1/chat" else "job"
        calls[kind] += 1
        if calls[kind] == 1:
            raise httpx.ReadTimeout("lent", request=req)
        return httpx.Response(200, json={"text": "ok", "model": "m", "id": "j1", "status": "queued"})

    c = client(h)
    with pytest.raises(httpx.ReadTimeout):
        c.chat("x")  # pourrait avoir été traité et décompté : pas de doublon
    assert c.job("j1")["status"] == "queued"
    assert calls == {"chat": 1, "job": 2}


def test_connect_error_is_retried():
    calls = []

    def h(req):
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ConnectError("refus", request=req)
        return httpx.Response(200, json={"text": "ok", "model": "m"})

    assert client(h).chat("x")["text"] == "ok" and len(calls) == 2


def test_retry_after_http_date_is_understood():
    calls = []

    def h(req):
        calls.append(1)
        if len(calls) == 1:
            return err(429, "rate_limited", {"Retry-After": "Wed, 21 Oct 2015 07:28:00 GMT"})
        return httpx.Response(200, json={"text": "ok", "model": "m"})

    assert client(h).chat("x")["text"] == "ok"


def test_submit_job_always_has_idempotency_key():
    seen = []

    def h(req):
        seen.append(json.loads(req.content))
        return httpx.Response(202, json={"id": "j1", "status": "queued"})

    c = client(h)
    c.submit_job("ocr", {"a": 1})
    c.submit_job("ocr", {"a": 1}, idempotency_key="facture-2026-0001")
    assert len(seen[0]["idempotency_key"]) >= 8 and seen[1]["idempotency_key"] == "facture-2026-0001"


def test_rate_limited_error_class_for_non_quota_429():
    with pytest.raises(RateLimitedError):
        client(lambda req: err(429, "busy"), max_retries=0).chat("x")


def test_rejects_missing_key():
    with pytest.raises(ValueError):
        GatewayClient("http://gw", "")


@pytest.fixture
def clock(monkeypatch):
    clock = SimpleNamespace(now=0.0, waits=[])

    def sleep(seconds):
        clock.waits.append(seconds)
        clock.now += seconds

    monkeypatch.setattr(dsig_gateway, "time", SimpleNamespace(monotonic=lambda: clock.now, sleep=sleep))
    return clock


def test_retry_duration_and_request_io_share_client_budget(clock):
    seen = []

    def handle(req):
        seen.append((req.extensions["timeout"], req.headers["x-request-id"]))
        clock.now += 1
        return err(503, "busy", {"Retry-After": "100"})

    with GatewayClient("http://gw", KEY, timeout_s=6, connect_timeout_s=1, max_retry_wait_s=3,
                       transport=httpx.MockTransport(handle)) as c:
        with pytest.raises(DeadlineExceededError):
            c.chat("essai", request_id="sdk-budget-000001")
    assert clock.waits == [3, 1]
    assert seen == [
        ({"connect": 1, "read": 6, "write": 6, "pool": 6}, "sdk-budget-000001"),
        ({"connect": 1, "read": 2, "write": 2, "pool": 2}, "sdk-budget-000001"),
    ]


def test_wait_job_continues_after_transient_failed_state(clock):
    statuses = iter(["failed", "queued", "succeeded"])

    def handle(req):
        return httpx.Response(200, json={"id": "j1", "status": next(statuses)})

    with client(handle) as c:
        assert c.wait_job("j1", timeout_s=8, poll_s=1)["status"] == "succeeded"
    assert clock.waits == [1, 1.5]


@pytest.mark.parametrize("reply", ["queued", "503", "late_success"])
def test_wait_job_passes_remaining_budget_to_http_and_waits(clock, reply):
    seen = []

    def handle(req):
        seen.append(req.extensions["timeout"]["read"])
        if reply == "503":
            return err(503, "busy", {"Retry-After": "12"})
        if reply == "late_success":
            clock.now += 4
        return httpx.Response(200, json={"id": "j1", "status": "succeeded" if reply == "late_success" else "queued"})

    with GatewayClient("http://gw", KEY, timeout_s=20, transport=httpx.MockTransport(handle)) as c:
        if reply == "late_success":
            # Réponse reçue : elle est rendue, même arrivée après l'échéance (correctif post-#51).
            assert c.wait_job("j1", timeout_s=3, poll_s=10)["status"] == "succeeded"
        else:
            with pytest.raises(DeadlineExceededError, match="j1"):
                c.wait_job("j1", timeout_s=3, poll_s=10)
    assert seen == [3]
    assert clock.waits == ([3] if reply != "late_success" else [])


@pytest.mark.parametrize("status,expected", [(200, None), (422, InvalidRequestError)])
def test_response_received_at_the_deadline_is_never_replaced_by_a_timeout(clock, status, expected):
    """Un appel non idempotent (chat) traité et facturé par la passerelle ne doit pas
    devenir DeadlineExceededError parce que l'échéance tombe pendant la réponse."""
    calls = []

    def handle(req):
        calls.append(1)
        clock.now += 7  # la réponse arrive après l'échéance de 6 s
        if status == 200:
            return httpx.Response(200, json={"text": "4", "model": "m", "request_id": "r1"})
        return err(422, "invalid_request")

    with GatewayClient("http://gw", KEY, timeout_s=6, transport=httpx.MockTransport(handle)) as c:
        if expected is None:
            assert c.chat("2+2")["text"] == "4"
        else:
            with pytest.raises(expected):
                c.chat("2+2")
    assert calls == [1]


def test_cancel_job_encodes_the_job_identifier():
    paths = []

    def handle(req):
        paths.append(req.url.raw_path)
        return httpx.Response(200, json={"id": "a/b", "status": "cancelled"})

    with client(handle) as c:
        c.cancel_job("a/b?x")
    assert paths == [b"/v1/jobs/a%2Fb%3Fx"]


def test_timeout_config_rejects_nonfinite_values():
    with pytest.raises(ValueError):
        GatewayClient("http://gw", KEY, timeout_s=float("nan"))


@pytest.mark.parametrize(("ending", "code"), [
    (b"", "incomplete_stream"),
    (None, "incomplete_stream"),
    (b"event: done\ndata: {\n\n", "invalid_stream"),
    (b"event: done\n\ndata: {}\n\n", "invalid_stream"),
])
def test_stream_interruption_retains_trace_without_replaying(ending, code):
    calls, closed = [], []

    class BrokenStream(httpx.SyncByteStream):
        def __iter__(self):
            yield b'event: delta\ndata: {"text": "partial"}\n\n'
            if ending is None:
                raise httpx.ReadError("sensitive upstream message")
            yield ending

        def close(self):
            closed.append(True)

    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(200, stream=BrokenStream(), headers={
            "Content-Type": "text/event-stream",
            "X-Request-ID": "server-trace-123",
        })

    with client(handler) as gateway:
        stream = gateway.chat_stream("hello", request_id="caller-trace-123")
        assert next(stream) == {"event": "delta", "data": {"text": "partial"}}
        with pytest.raises(UnavailableError) as failure:
            next(stream)
        assert failure.value.code == code
        assert failure.value.request_id == "server-trace-123"
        assert "sensitive" not in str(failure.value)
        assert calls == ["/v1/chat/stream"]
        assert closed == [True]
