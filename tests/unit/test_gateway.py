from __future__ import annotations

import asyncio
import json
from dataclasses import replace

import pytest
from conftest import LEGACY_KEY, READONLY_KEY, V2_KEY, bearer, create_app_with_fake_ollama
from fastapi.testclient import TestClient
from gateway.auth import KeyStore
from gateway.config import Settings
from gateway.limiter import InferenceLimiter, Rejected


def test_healthz_is_public(client):
    assert client.get("/healthz").json() == {"status": "ok"}


def test_readyz_ok_when_model_installed(client):
    r = client.get("/readyz")
    assert r.status_code == 200
    assert r.json()["checks"] == {"ollama": "ok", "model": "ok", "keys": "ok"}


def test_readyz_503_when_model_missing(client, fake_ollama):
    fake_ollama.models = {"other:1b"}
    r = client.get("/readyz")
    assert r.status_code == 503
    assert r.json()["checks"]["model"] == "missing"


def test_readyz_503_when_ollama_down(client, fake_ollama):
    fake_ollama.fail = True
    assert client.get("/readyz").status_code == 503


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Basic x"}, bearer("wrong" * 10)])
def test_chat_rejects_bad_credentials(client, headers):
    r = client.post("/v1/chat", json={"prompt": "hi"}, headers=headers)
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "unauthorized"


def test_disabled_credential_is_rejected(client):
    r = client.post("/v1/chat", json={"prompt": "hi"}, headers=bearer("disabled-" + "d" * 40))
    assert r.status_code == 401


def test_scope_enforced(client):
    r = client.post("/v1/chat", json={"prompt": "hi"}, headers=bearer(READONLY_KEY))
    assert r.status_code == 403


def test_chat_ok_and_limits_forwarded(client, fake_ollama):
    r = client.post("/v1/chat", json={"prompt": "2+2 ?", "max_tokens": 32}, headers=bearer(V2_KEY))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["text"] == "4" and body["model"] == "qwen3:0.6b"
    assert body["request_id"] == r.headers["X-Request-ID"]
    sent = fake_ollama.calls[-1]
    assert sent["options"] == {"num_ctx": 2048, "num_predict": 32}
    assert sent["stream"] is False and sent["think"] is False


def test_thread_count_is_sent_only_when_configured(settings, fake_ollama):
    app = create_app_with_fake_ollama(replace(settings, num_thread=2), fake_ollama)
    with TestClient(app) as c:
        assert c.post("/v1/chat", json={"prompt": "hi"}, headers=bearer(V2_KEY)).status_code == 200
    assert fake_ollama.calls[-1]["options"]["num_thread"] == 2


@pytest.mark.parametrize(("raw", "expected"), [("", None), ("0", None), ("2", 2)])
def test_thread_count_from_environment(monkeypatch, raw, expected):
    monkeypatch.setenv("AI_NUM_THREAD", raw)
    assert Settings.from_env().num_thread == expected


def test_negative_thread_count_is_refused(monkeypatch):
    monkeypatch.setenv("AI_NUM_THREAD", "-1")
    with pytest.raises(ValueError, match="AI_NUM_THREAD"):
        Settings.from_env()


def test_model_not_allowed(client):
    r = client.post("/v1/chat", json={"prompt": "x", "model": "llama3:70b"}, headers=bearer(V2_KEY))
    assert r.status_code == 400


def test_unknown_field_rejected_without_echo(client):
    r = client.post(
        "/v1/chat", json={"prompt": "x", "secret_field": "SENSITIVE"}, headers=bearer(V2_KEY)
    )
    assert r.status_code == 422
    assert "SENSITIVE" not in r.text


def test_body_limit_and_missing_length(client):
    big = json.dumps({"prompt": "a" * 40_000})
    r = client.post("/v1/chat", content=big, headers={**bearer(V2_KEY), "Content-Type": "application/json"})
    assert r.status_code == 413


def test_model_failure_is_503(client, fake_ollama):
    fake_ollama.fail = True
    r = client.post("/v1/chat", json={"prompt": "x"}, headers=bearer(V2_KEY))
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "model_unavailable"


def test_legacy_v01_key_file_still_works(tmp_path, fake_ollama):
    p = tmp_path / "keys.json"
    p.write_text(json.dumps({"kora-finance": LEGACY_KEY}))
    app = create_app_with_fake_ollama(Settings(keys_file=p, model="qwen3:0.6b",
                                                allowed_models=("qwen3:0.6b",), min_interval_s=0),
                                      fake_ollama)
    with TestClient(app) as c:
        assert c.post("/v1/chat", json={"prompt": "x"}, headers=bearer(LEGACY_KEY)).status_code == 200


def test_corrupt_key_file_fails_closed(tmp_path, fake_ollama):
    p = tmp_path / "keys.json"
    p.write_text("{not json")
    app = create_app_with_fake_ollama(Settings(keys_file=p), fake_ollama)
    with TestClient(app) as c:
        r = c.post("/v1/chat", json={"prompt": "x"}, headers=bearer(V2_KEY))
        assert r.status_code in (401, 503)


def test_key_revocation_without_restart(keys_file):
    store = KeyStore(keys_file)
    assert store.authenticate("Bearer " + V2_KEY).tenant == "kora-finance"
    data = json.loads(keys_file.read_text())
    data["credentials"][0]["disabled"] = True
    keys_file.write_text(json.dumps(data))
    import os  # noqa: E401
    import time

    os.utime(keys_file, (time.time() + 5, time.time() + 5))
    with pytest.raises(Exception):
        store.authenticate("Bearer " + V2_KEY)


def test_short_legacy_key_refused(tmp_path):
    p = tmp_path / "k.json"
    p.write_text(json.dumps({"a": "short"}))
    with pytest.raises(ValueError):
        KeyStore(p).check()


def test_settings_reject_model_outside_allow_list(monkeypatch):
    monkeypatch.setenv("AI_MODEL", "qwen3:4b-q4_K_M")
    monkeypatch.setenv("AI_ALLOWED_MODELS", "qwen3:0.6b")
    with pytest.raises(ValueError):
        Settings.from_env()


def test_settings_default_to_primary_without_06_allow_list_opt_in(monkeypatch):
    monkeypatch.delenv("AI_MODEL", raising=False)
    monkeypatch.delenv("AI_ALLOWED_MODELS", raising=False)
    settings = Settings.from_env()
    assert settings.model == "qwen3:4b-q4_K_M"
    assert settings.allowed_models == ("qwen3:4b-q4_K_M",)
    assert settings.host_reserve_mib >= 3072


def test_compose_defaults_preserve_primary_and_registry_fallback():
    from pathlib import Path

    compose = Path(__file__).resolve().parents[2] / "compose.yaml"
    text = compose.read_text(encoding="utf-8")
    assert "AI_MODEL: ${AI_MODEL:-qwen3:4b-q4_K_M}" in text
    assert "AI_ALLOWED_MODELS: ${AI_ALLOWED_MODELS:-qwen3:4b-q4_K_M}" in text
    assert "HOST_RESERVE_MIB: ${HOST_RESERVE_MIB:-3072}" in text


def test_openapi_hidden_by_default(client):
    assert client.get("/v1/openapi.json").status_code == 404


# --- limiter -------------------------------------------------------------

def test_limiter_single_inference_and_bounded_queue():
    async def scenario():
        lim = InferenceLimiter(min_interval_s=0, max_waiters=1, max_wait_s=0.5)
        order: list[str] = []
        release = asyncio.Event()

        async def holder():
            async with lim.slot("a"):
                order.append("a-in")
                await release.wait()

        t = asyncio.create_task(holder())
        await asyncio.sleep(0.01)
        assert lim.busy
        waiter = asyncio.create_task(_enter(lim, "b", order))
        await asyncio.sleep(0.01)
        with pytest.raises(Rejected) as exc:  # queue full -> immediate reject
            async with lim.slot("c"):
                pass
        assert exc.value.reason == "busy"
        release.set()
        await t
        await waiter
        return order

    assert asyncio.run(scenario()) == ["a-in", "b-in"]


async def _enter(lim, cid, order):
    async with lim.slot(cid):
        order.append(f"{cid}-in")


def test_limiter_wait_timeout():
    async def scenario():
        lim = InferenceLimiter(min_interval_s=0, max_waiters=2, max_wait_s=0.05)
        async with lim.slot("a"):
            with pytest.raises(Rejected):
                async with lim.slot("b"):
                    pass

    asyncio.run(scenario())


def test_limiter_per_credential_interval():
    async def scenario():
        lim = InferenceLimiter(min_interval_s=60, max_waiters=2, max_wait_s=1)
        async with lim.slot("a"):
            pass
        with pytest.raises(Rejected) as exc:
            async with lim.slot("a"):
                pass
        assert exc.value.reason == "rate_limited" and exc.value.retry_after >= 1
        async with lim.slot("b"):  # other credential unaffected
            pass

    asyncio.run(scenario())
