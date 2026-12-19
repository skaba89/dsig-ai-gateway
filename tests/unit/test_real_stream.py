import asyncio
import json
from contextlib import aclosing

import httpx
import pytest
from conftest import READONLY_KEY, V2_KEY, bearer
from fastapi.testclient import TestClient
from gateway.llm import ModelUnavailable, OllamaClient
from gateway.main import create_app


class ControlledStream(httpx.AsyncByteStream):
    def __init__(self, *, incomplete=False):
        self.release = asyncio.Event()
        self.closed = False
        self.incomplete = incomplete

    async def __aiter__(self):
        yield b'{"message":{"content":"Bonjour ","thinking":"private"},"done":false}\n'
        await self.release.wait()
        if not self.incomplete:
            yield b'{"message":{"content":"DSIG"},"done":false}\n'
            yield (b'{"message":{"content":""},"done":true,"done_reason":"stop",'
                   b'"prompt_eval_count":3,"eval_count":2,"load_duration":1000000000,'
                   b'"eval_duration":500000000}\n')

    async def aclose(self):
        self.closed = True


def handler(source):
    def reply(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen3:0.6b"}]})
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": []})
        body = json.loads(request.content)
        assert body["stream"] is True
        assert body["think"] is False
        return httpx.Response(200, stream=source)
    return reply


@pytest.mark.asyncio
async def test_real_upstream_first_chunk_before_completion_and_close():
    source = ControlledStream()
    client = OllamaClient("http://ollama", 5, 2048, httpx.MockTransport(handler(source)))
    async with aclosing(client.stream_chat("qwen3:0.6b", [{"role": "user", "content": "Hi"}], 10)) as stream:
        first = await asyncio.wait_for(anext(stream), 1)
        assert first.text == "Bonjour "
        assert not source.release.is_set()
    assert source.closed
    await client.aclose()


@pytest.mark.asyncio
async def test_incomplete_stream_is_not_done():
    source = ControlledStream(incomplete=True)
    source.release.set()
    client = OllamaClient("http://ollama", 5, 2048, httpx.MockTransport(handler(source)))
    with pytest.raises(ModelUnavailable):
        async for _ in client.stream_chat("qwen3:0.6b", [], 10):
            pass
    assert source.closed
    await client.aclose()


def test_endpoint_auth_terminal_and_metrics(settings):
    source = ControlledStream()
    source.release.set()
    app = create_app(settings, httpx.MockTransport(handler(source)))
    app.state.headroom = lambda: 10_000
    with TestClient(app) as client:
        body = {"prompt": "Bonjour", "max_tokens": 10}
        assert client.post("/v1/chat/stream", json=body).status_code == 401
        assert client.post("/v1/chat/stream", json=body, headers=bearer(READONLY_KEY)).status_code == 403
        response = client.post("/v1/chat/stream", json=body, headers=bearer(V2_KEY))
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert response.headers["x-accel-buffering"] == "no"
        assert 'event: delta\ndata: {"text": "Bonjour "}' in response.text
        assert 'event: delta\ndata: {"text": "DSIG"}' in response.text
        assert response.text.count("event: done") == 1
        assert '"finish_reason": "stop"' in response.text
        assert '"completion_tokens": 2' in response.text
        assert "private" not in response.text
        assert "event: error" not in response.text
        assert not app.state.limiter.busy
        assert source.closed


def test_incomplete_endpoint_never_emits_success(settings):
    source = ControlledStream(incomplete=True)
    source.release.set()
    app = create_app(settings, httpx.MockTransport(handler(source)))
    app.state.headroom = lambda: 10_000
    with TestClient(app) as client:
        response = client.post("/v1/chat/stream", json={"prompt": "Bonjour"}, headers=bearer(V2_KEY))
        assert "event: delta" in response.text
        assert 'event: error\ndata: {"code": "model_unavailable"}' in response.text
        assert "event: done" not in response.text
        assert not app.state.limiter.busy


def test_timeout_releases_admission(settings):
    from dataclasses import replace

    source = ControlledStream()
    app = create_app(replace(settings, request_timeout_s=0.05), httpx.MockTransport(handler(source)))
    app.state.headroom = lambda: 10_000
    with TestClient(app) as client:
        response = client.post("/v1/chat/stream", json={"prompt": "Bonjour"}, headers=bearer(V2_KEY))
        assert "event: delta" in response.text
        assert 'event: error\ndata: {"code": "timeout"}' in response.text
        assert "event: done" not in response.text
        assert not app.state.limiter.busy
        assert source.closed


@pytest.mark.asyncio
async def test_partial_content_quota_is_not_refunded():
    import fakeredis
    from gateway.contracts import Principal
    from gateway.quotas import PlanBook, ValkeyQuotas
    from test_quotas import PLANS

    quotas = ValkeyQuotas(fakeredis.FakeRedis(), PlanBook(PLANS))
    principal = Principal(credential_id="partial", tenant="kora-finance", app="kora-backend")
    with pytest.raises(asyncio.CancelledError):
        async with quotas.guard(principal, "chat", estimate_tokens=12) as res:
            res.tokens = 12
            res.charge_on_failure = True
            raise asyncio.CancelledError
    used = {item.counter: item.used for item in quotas.usage(principal).limits}
    assert used["requests_per_day"] == 1
    assert used["tokens_per_month"] == 12
    assert used["concurrency"] == 0


def test_tcp_first_token_before_upstream_release_and_disconnect(settings):
    """Real local ASGI HTTP transport; only Ollama is simulated."""
    import socket
    import threading
    import time

    import uvicorn

    source = ControlledStream()
    app = create_app(settings, httpx.MockTransport(handler(source)))
    app.state.headroom = lambda: 10_000
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    host, port = sock.getsockname()
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="on"))
    worker = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
    worker.start()
    try:
        until = time.monotonic() + 5
        while not server.started and time.monotonic() < until:
            time.sleep(0.01)
        assert server.started
        with httpx.Client(base_url=f"http://{host}:{port}", timeout=3, trust_env=False) as client:
            with client.stream("POST", "/v1/chat/stream", json={"prompt": "Bonjour"},
                               headers=bearer(V2_KEY)) as response:
                lines = response.iter_lines()
                assert next(lines) == "event: delta"
                assert 'Bonjour ' in next(lines)
                assert not source.release.is_set()
                assert app.state.limiter.busy
            # Closing the browser-side HTTP request must stop the upstream reader.
            until = time.monotonic() + 3
            while not source.closed and time.monotonic() < until:
                time.sleep(0.01)
            assert source.closed
            assert not app.state.limiter.busy
    finally:
        server.should_exit = True
        worker.join(timeout=5)
        sock.close()
