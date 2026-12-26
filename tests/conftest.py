from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from gateway.auth import digest  # noqa: E402
from gateway.config import Settings  # noqa: E402
from gateway.main import create_app  # noqa: E402

LEGACY_KEY = "legacy-" + "k" * 40
V2_KEY = "v2-" + "z" * 44
READONLY_KEY = "ro-" + "r" * 44


class FakeOllama:
    """Test double for Ollama. It proves the gateway's behaviour, never the model's."""

    def __init__(self) -> None:
        # Test inventory includes both model families; each Gateway Settings
        # fixture still controls which model the router is allowed to select.
        self.models = {"qwen3:0.6b", "qwen3:4b-q4_K_M"}
        self.fail = False
        self.calls: list[dict] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if self.fail:
            return httpx.Response(500, json={"error": "boom"})
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": m} for m in self.models]})
        if request.url.path == "/api/chat":
            body = json.loads(request.content)
            self.calls.append(body)
            return httpx.Response(
                200,
                json={
                    "message": {"role": "assistant", "content": "4"},
                    "done": True, "prompt_eval_count": 12,
                    "eval_count": 1,
                },
            )
        return httpx.Response(404)


def create_app_with_fake_ollama(settings: Settings, fake: FakeOllama, *, redis_client=None) -> FastAPI:
    app = create_app(settings, httpx.MockTransport(fake.handler), redis_client=redis_client)
    # The model is simulated, so admission tests supply their own memory probe.
    app.state.headroom = lambda: 10_000
    return app


@pytest.fixture
def keys_file(tmp_path: Path) -> Path:
    p = tmp_path / "keys.json"
    p.write_text(
        json.dumps(
            {
                "version": 2,
                "credentials": [
                    {"id": "cred-kora", "tenant": "kora-finance", "app": "kora-backend",
                     "scopes": ["chat"], "sha256": digest(V2_KEY)},
                    {"id": "cred-ro", "tenant": "guinea-tender-ia", "app": "gt-backend",
                     "scopes": ["rag:read"], "sha256": digest(READONLY_KEY)},
                    {"id": "cred-off", "tenant": "minefleet-360", "app": "mf", "scopes": ["chat"],
                     "sha256": digest("disabled-" + "d" * 40), "disabled": True},
                ],
            }
        )
    )
    return p


@pytest.fixture
def fake_ollama() -> FakeOllama:
    return FakeOllama()


@pytest.fixture
def settings(keys_file: Path) -> Settings:
    # Keep tests that exercise the small model explicit instead of inheriting
    # the production default (1.7B).
    return Settings(keys_file=keys_file, model="qwen3:0.6b", allowed_models=("qwen3:0.6b",),
                    min_interval_s=0, max_wait_s=1)


@pytest.fixture
def client(settings: Settings, fake_ollama: FakeOllama):
    app = create_app_with_fake_ollama(settings, fake_ollama)
    with TestClient(app) as c:
        yield c


def bearer(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}
