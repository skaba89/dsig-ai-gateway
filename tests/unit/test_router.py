"""V11 — routeur de modèles : registre, disjoncteur, mémoire, repli local, API."""
from __future__ import annotations

import hashlib
import json

import httpx
import pytest
from conftest import V2_KEY, bearer
from fastapi.testclient import TestClient
from gateway import rag
from gateway.auth import digest
from gateway.config import Settings
from gateway.contracts.admin import BreakerState
from gateway.main import create_app
from gateway.router import Breaker, ModelRouter, ModelSpec, NoRoute, load_registry

ADMIN_KEY = "models-" + "a" * 40


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def test_breaker_opens_after_threshold_then_half_opens_and_recovers():
    c = Clock()
    b = Breaker(threshold=3, cooldown_s=30, clock=c)
    b.failure(); b.failure()  # noqa: E702
    assert b.state is BreakerState.CLOSED
    b.failure()
    assert b.state is BreakerState.OPEN and not b.allows()
    c.t += 30
    assert b.state is BreakerState.HALF_OPEN and b.allows()
    b.failure()  # un échec en demi-ouvert rouvre immédiatement
    assert b.state is BreakerState.OPEN
    c.t += 30
    b.success()
    assert b.state is BreakerState.CLOSED and b.failures == 0


def _registry(tmp_path, models):
    p = tmp_path / "models.json"
    p.write_text(json.dumps({"models": models}))
    return p


def _m(name, **kw):
    base = {"name": name, "engine": "ollama", "tasks": ["chat"], "licence": "Apache-2.0",
            "memory_mib": 1000, "enabled": True, "fallback": None, "default_for": []}
    base.update(kw)
    return base


def test_registry_refuses_remote_engines_and_unknown_fallbacks(tmp_path):
    with pytest.raises(ValueError, match="non local"):
        load_registry(_registry(tmp_path, [_m("gpt", engine="openai")]), ("gpt",), "gpt")
    with pytest.raises(ValueError, match="repli inconnu"):
        load_registry(_registry(tmp_path, [_m("a", fallback="b")]), ("a",), "a")


def test_allowed_models_remain_the_final_whitelist(tmp_path):
    specs = load_registry(_registry(tmp_path, [_m("a"), _m("b")]), ("a",), "b")
    assert specs["a"].enabled and not specs["b"].enabled


def test_default_registry_is_local_and_licensed():
    specs = load_registry(None, ("qwen3:0.6b",), "qwen3:0.6b")
    from gateway.router import DEFAULT_REGISTRY
    shipped = load_registry(DEFAULT_REGISTRY, ("qwen3:4b-q4_K_M",), "qwen3:4b-q4_K_M")
    assert set(specs) == {"qwen3:0.6b"}
    assert all(s.engine == "ollama" and s.licence for s in shipped.values())
    assert shipped["qwen3:4b-q4_K_M"].fallback is None
    assert not shipped["qwen3:0.6b"].enabled
    # Le modèle par défaut est qwen3:4b-q4_K_M ; le 0.6B n'est pas disponible sans opt-in.
    router = ModelRouter(None, shipped, "qwen3:4b-q4_K_M", reserve_mib=3072, headroom=lambda: 8000)
    assert router.default_for("chat") == router.default_for("rag_answer") == "qwen3:4b-q4_K_M"
    router._installed = {"qwen3:4b-q4_K_M", "qwen3:0.6b"}
    assert router.candidates("chat", None)[0] == ["qwen3:4b-q4_K_M"]
    assert router.candidates("rag_answer", None)[0] == ["qwen3:4b-q4_K_M"]
    assert router.candidates("chat", "qwen3:0.6b")[1] == {"qwen3:0.6b": "disabled"}
    for _ in range(3):
        router.breakers["qwen3:4b-q4_K_M"].failure()
    candidates, reasons = router.candidates("chat", None)
    assert candidates == [] and reasons == {"qwen3:4b-q4_K_M": "breaker_open"}

    # L'exploitant peut rendre le 0.6B explicitement appelable après qualification.
    qualified = load_registry(DEFAULT_REGISTRY, ("qwen3:4b-q4_K_M", "qwen3:0.6b"), "qwen3:4b-q4_K_M")
    opt_in = ModelRouter(None, qualified, "qwen3:4b-q4_K_M", reserve_mib=3072, headroom=lambda: 8000)
    opt_in._installed = {"qwen3:4b-q4_K_M", "qwen3:0.6b"}
    assert opt_in.candidates("chat", None)[0] == ["qwen3:4b-q4_K_M"]
    assert opt_in.candidates("rag_answer", None)[0] == ["qwen3:4b-q4_K_M"]
    assert opt_in.candidates("chat", "qwen3:0.6b")[0] == ["qwen3:0.6b"]
    only_small = load_registry(DEFAULT_REGISTRY, ("qwen3:0.6b",), "qwen3:0.6b")
    assert ModelRouter(None, only_small, "qwen3:0.6b").default_for("chat") == "qwen3:0.6b"
    assert not shipped["bge-m3"].enabled


def _router(specs, free=8000, ollama=None):
    return ModelRouter(ollama, specs, "small", reserve_mib=1024, headroom=lambda: free)


SPECS = lambda: {  # noqa: E731
    "big": ModelSpec("big", "ollama", ["chat"], "Apache-2.0", 2300, fallback="small",
                     default_for=["chat"]),
    "small": ModelSpec("small", "ollama", ["chat"], "Apache-2.0", 1200),
}


def test_memory_aware_routing_skips_to_lighter_local_model():
    usable, reasons = _router(SPECS(), free=3000).candidates("chat", None)
    # 3000 - 1024 de réserve = 1976 Mio : "big" (2300) est écarté, "small" passe.
    assert usable == ["small"] and reasons == {"big": "insufficient_memory"}
    usable, _ = _router(SPECS(), free=8000).candidates("chat", None)
    assert usable == ["big", "small"]


def test_explicit_model_is_never_substituted():
    usable, reasons = _router(SPECS(), free=3000).candidates("chat", "big")
    assert usable == [] and reasons == {"big": "insufficient_memory"}


def test_loaded_model_needs_no_extra_memory():
    r = _router(SPECS(), free=3000)
    r._loaded = {"big"}
    assert r.candidates("chat", None)[0] == ["big", "small"]


def test_unknown_model_and_unsupported_task():
    r = _router(SPECS())
    with pytest.raises(NoRoute):
        r.candidates("chat", "nope")
    assert r.candidates("embed", None) == ([], {"small": "task_unsupported"})


class PerModelOllama:
    """Faux Ollama : chaque modèle peut être déclaré en panne séparément."""

    def __init__(self, models):
        self.models, self.down, self.calls = set(models), set(), []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": m} for m in self.models]})
        body = json.loads(request.content)
        self.calls.append(body["model"])
        if body["model"] in self.down:
            return httpx.Response(500, json={"error": "boom"})
        return httpx.Response(200, json={"message": {"content": f"ok:{body['model']}"},
                                         "done": True, "prompt_eval_count": 5, "eval_count": 2})


@pytest.fixture
def routed(tmp_path):
    reg = _registry(tmp_path, [
        _m("qwen3:4b-q4_K_M", memory_mib=2300, default_for=["chat"]),
        _m("qwen3:0.6b", memory_mib=1200),
    ])
    keys = tmp_path / "keys.json"
    keys.write_text(json.dumps({"version": 2, "credentials": [
        {"id": "c1", "tenant": "kora-finance", "app": "kora", "scopes": ["chat"], "sha256": digest(V2_KEY)},
        {"id": "ops", "tenant": "dsig-ops", "app": "cockpit", "scopes": ["models:read", "metrics:read"],
         "sha256": digest(ADMIN_KEY)}]}))
    fake = PerModelOllama({"qwen3:4b-q4_K_M", "qwen3:0.6b"})
    settings = Settings(keys_file=keys, model="qwen3:0.6b", allowed_models=("qwen3:0.6b", "qwen3:4b-q4_K_M"),
                        models_file=reg, min_interval_s=0, max_wait_s=1)
    app = create_app(settings, httpx.MockTransport(fake.handler))
    app.state.headroom = lambda: 8000
    with TestClient(app) as c:
        yield c, fake, app


def test_06_is_not_auto_selected_when_primary_fails(routed):
    c, fake, _ = routed
    fake.down.add("qwen3:4b-q4_K_M")
    r = c.post("/v1/chat", json={"prompt": "x"}, headers=bearer(V2_KEY))
    assert r.status_code == 503
    assert fake.calls == ["qwen3:4b-q4_K_M"]


def test_06_is_usable_only_when_explicitly_requested_and_allow_listed(routed):
    c, fake, _ = routed
    r = c.post("/v1/chat", json={"prompt": "x", "model": "qwen3:0.6b"}, headers=bearer(V2_KEY))
    assert r.status_code == 200 and r.json()["model"] == "qwen3:0.6b"
    assert fake.calls == ["qwen3:0.6b"]


def test_breaker_opens_and_router_stops_calling_broken_model(routed):
    c, fake, _ = routed
    fake.down.add("qwen3:4b-q4_K_M")
    for _ in range(3):
        c.post("/v1/chat", json={"prompt": "x"}, headers=bearer(V2_KEY))
    fake.calls.clear()
    assert c.post("/v1/chat", json={"prompt": "x"}, headers=bearer(V2_KEY)).status_code == 503
    assert fake.calls == []  # le disjoncteur ouvert ne bascule pas vers le 0.6B
    inv = c.get("/v1/models", headers=bearer(ADMIN_KEY)).json()
    big = next(m for m in inv["models"] if m["name"] == "qwen3:4b-q4_K_M")
    assert big["breaker"] == "open" and inv["engine_state"] == "up"


def test_pinned_model_failure_is_503_without_substitution(routed):
    c, fake, _ = routed
    fake.down.add("qwen3:4b-q4_K_M")
    r = c.post("/v1/chat", json={"prompt": "x", "model": "qwen3:4b-q4_K_M"}, headers=bearer(V2_KEY))
    assert r.status_code == 503 and fake.calls == ["qwen3:4b-q4_K_M"]


def test_no_route_is_503_with_reasons_and_no_inference(routed):
    c, fake, app = routed
    app.state.router.headroom = lambda: 1500  # 1500 < réserve + mémoire du modèle principal
    r = c.post("/v1/chat", json={"prompt": "x"}, headers=bearer(V2_KEY))
    assert r.status_code == 503 and r.json()["error"]["code"] == "no_model_available"
    assert "insufficient_memory" in r.json()["error"]["message"]
    assert r.headers["Retry-After"] == "30" and fake.calls == []


def test_models_endpoint_requires_scope(routed):
    c, _, _ = routed
    assert c.get("/v1/models").status_code == 401
    assert c.get("/v1/models", headers=bearer(V2_KEY)).status_code == 403
    names = [m["name"] for m in c.get("/v1/models", headers=bearer(ADMIN_KEY)).json()["models"]]
    assert names == ["qwen3:4b-q4_K_M", "qwen3:0.6b"]


def test_rag_prompt_is_versioned():
    # Modifier SYSTEM_PROMPT exige d'incrémenter PROMPT_VERSION puis de mettre à jour cette empreinte.
    assert rag.PROMPT_VERSION == "rag_answer@1"
    assert hashlib.sha256(rag.SYSTEM_PROMPT.encode()).hexdigest() == \
        "407101d9550ee94da0fad3f2ef643593252e79cb7dec0c4a67c010ce537b39e2"
