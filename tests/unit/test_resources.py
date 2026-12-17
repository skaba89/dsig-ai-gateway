from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from conftest import V2_KEY, bearer
from fastapi.testclient import TestClient
from gateway.config import Settings
from gateway.limiter import InferenceLimiter, Rejected
from gateway.main import create_app
from gateway.resources import MIB, EngineMemory, EngineMemoryProbe


def memory(scope: Path, limit: int | None, used: int) -> None:
    scope.mkdir(parents=True, exist_ok=True)
    (scope / "memory.max").write_text("max" if limit is None else str(limit * MIB), encoding="ascii")
    (scope / "memory.current").write_text(str(used * MIB), encoding="ascii")


def test_cgroup_budget_uses_available_bytes_at_each_level(tmp_path):
    root = tmp_path / "cgroups"
    memory(root, 8192, 3000)
    memory(root / "ollama", None, 1000)
    memory(root / "ollama" / "service", 4096, 1000)
    probe = EngineMemoryProbe(root, Path("ollama/service"))
    assert probe() == EngineMemory(4096, 3096)
    memory(root, 8192, 8000)
    assert probe() == EngineMemory(4096, 192)
    memory(root, 8192, 9000)
    assert probe() == EngineMemory(4096, 0)
    (root / "memory.current").write_text("unknown", encoding="ascii")
    assert probe() is None


def test_kernel_cgroup_root_has_no_memory_max(tmp_path):
    root = tmp_path / "cgroups"
    scope = root / "ollama"
    memory(scope, 2048, 1024)
    (root / "cgroup.controllers").write_text("cpu memory", encoding="ascii")
    probe = EngineMemoryProbe(root, Path("ollama"))
    assert probe() == EngineMemory(2048, 1024)
    (root / "cgroup.type").write_text("domain", encoding="ascii")
    assert probe() is None


def test_resource_settings_keep_reserve_and_match_authenticated_application(monkeypatch):
    monkeypatch.setenv("INFERENCE_APP_PRIORITIES", '{"kora-finance/kora-backend":7}')
    assert Settings.from_env().inference_app_priorities == {"kora-finance/kora-backend": 7}
    assert Settings.from_env().host_reserve_mib >= 3072
    monkeypatch.setenv("INFERENCE_APP_PRIORITIES", '{"kora-finance/kora-backend":true}')
    with pytest.raises(ValueError, match="integer priorities"):
        Settings.from_env()
    monkeypatch.setenv("HOST_RESERVE_MIB", "3071")
    with pytest.raises(ValueError, match="at least 3072"):
        Settings.from_env()


@pytest.mark.asyncio
async def test_priority_fifo_and_saturation():
    limiter = InferenceLimiter(0, 3, 1, {"tenant/urgent": 9})
    order = []

    async def work(name: str, application: str) -> None:
        async with limiter.slot(name, application=application):
            order.append(name)

    async with limiter.slot("running"):
        tasks = [asyncio.create_task(work(name, app)) for name, app in (
            ("normal", "tenant/standard"), ("urgent-1", "tenant/urgent"), ("urgent-2", "tenant/urgent")
        )]
        await asyncio.sleep(0)
        with pytest.raises(Rejected, match="busy"):
            await work("saturated", "tenant/urgent")
    await asyncio.gather(*tasks)
    assert order == ["urgent-1", "urgent-2", "normal"]
    await work("recovery", "tenant/standard")
    assert order[-1] == "recovery"
    assert not limiter.busy


@pytest.mark.asyncio
async def test_cancellation_after_handoff_releases_the_next_waiter():
    limiter = InferenceLimiter(0, 2, 1)

    async def work(name: str) -> None:
        async with limiter.slot(name):
            pass

    async with limiter.slot("running"):
        cancelled = asyncio.create_task(work("cancelled"))
        next_task = asyncio.create_task(work("next"))
        await asyncio.sleep(0)
    cancelled.cancel()
    with pytest.raises(asyncio.CancelledError):
        await cancelled
    await next_task
    assert not limiter.busy


def test_chat_refuses_and_recovers_with_engine_budget_and_current_residency(settings, fake_ollama, tmp_path):
    root = tmp_path / "cgroups"
    scope = root / "ollama"
    memory(root, None, 0)
    memory(scope, 2048, 1024)
    configured = replace(settings, engine_memory_probe=EngineMemoryProbe(root, Path("ollama")))
    running: list[dict] = []

    def handle(request):
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": running})
        return fake_ollama.handler(request)

    app = create_app(configured, httpx.MockTransport(handle))
    headroom = 7000
    app.state.headroom = lambda: headroom
    with TestClient(app) as client:
        def chat():
            return client.post("/v1/chat", json={"prompt": "Bonjour"}, headers=bearer(V2_KEY))

        assert "insufficient_engine_memory" in chat().json()["error"]["message"]
        assert fake_ollama.calls == []
        memory(scope, 2048, 128)
        assert chat().status_code == 200
        memory(scope, 2048, 1800)
        running[:] = [{"name": "qwen3:0.6b"}]
        assert chat().status_code == 200
        headroom = 3071
        assert "insufficient_memory" in chat().json()["error"]["message"]
        headroom = 7000
        running.clear()
        assert "insufficient_engine_memory" in chat().json()["error"]["message"]
        (scope / "memory.max").unlink()
        assert "memory_observation_unavailable" in chat().json()["error"]["message"]
        assert len(fake_ollama.calls) == 2


def test_resident_model_is_recognised_after_a_gateway_restart(settings, fake_ollama):
    """Passerelle neuve, modele deja charge par Ollama : il ne demande plus de memoire."""
    running = [{"name": "qwen3:0.6b"}]

    def handle(request):
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": running})
        return fake_ollama.handler(request)

    def first_chat():
        app = create_app(settings, httpx.MockTransport(handle))
        app.state.headroom = lambda: settings.host_reserve_mib + 100  # reserve tenue, pas de place pour un modele
        with TestClient(app) as client:
            return client.post("/v1/chat", json={"prompt": "Bonjour"}, headers=bearer(V2_KEY))

    assert first_chat().status_code == 200
    running.clear()
    refused = first_chat()
    assert refused.status_code == 503 and "insufficient_memory" in refused.json()["error"]["message"]
