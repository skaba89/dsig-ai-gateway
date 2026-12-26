"""P0 — chargement séquentiel embedding → génération, sous contrôle mémoire du routeur.

Doublures d'Ollama et de la sonde mémoire : ces tests prouvent le comportement de
la passerelle (ordre des appels, décisions du routeur, 503 contrôlé), jamais la
qualité d'un modèle. La génération réelle est mesurée par ``tests/rag_eval``.
"""
from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import replace
from threading import Event

import httpx
import pytest
from conftest import READONLY_KEY, V2_KEY, bearer
from fastapi.testclient import TestClient
from gateway import rag
from gateway.documents.validate import Rejected
from gateway.main import create_app
from gateway.rag.embed import OllamaEmbedder

RESERVE = 3072  # réserve hôte par défaut, jamais abaissée ici
BGE = "bge-m3:latest"


class Engine:
    """Ollama simulé avec résidence des modèles et mémoire hôte liée à cette résidence."""

    def __init__(self, unload_works: bool = True, free_with_embedding: int = 4000) -> None:
        self.resident: set[str] = {BGE}
        self.free_with_embedding = free_with_embedding
        self.unload_works = unload_works
        self.calls: list[str] = []
        self.embed_payloads: list[dict] = []
        self.chat_models: list[str] = []

    def headroom(self) -> int:
        # BGE-M3 résident : 4 000 Mio libres par défaut (< 3 072 + 4 096) ; déchargé : 8 200 Mio.
        return self.free_with_embedding if BGE in self.resident else 8200

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append(path)
        if path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen3:4b-q4_K_M"}, {"name": "qwen3:0.6b"}]})
        if path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": m} for m in sorted(self.resident)]})
        if path == "/api/generate":
            body = json.loads(request.content)
            assert body == {"model": "bge-m3", "keep_alive": 0}  # déchargement, jamais une génération
            if self.unload_works:
                self.resident.discard(BGE)
            return httpx.Response(200, json={"done": True, "done_reason": "unload"})
        if path == "/api/embed":
            body = json.loads(request.content)
            self.embed_payloads.append(body)
            if body.get("keep_alive") != "0":
                self.resident.add(BGE)
            return httpx.Response(200, json={"embeddings": [[1.0, 0.0, 0.0, 0.0] for _ in body["input"]]})
        if path == "/api/chat":
            model = json.loads(request.content)["model"]
            self.chat_models.append(model)
            self.resident = {model}
            return httpx.Response(200, json={"message": {"role": "assistant", "content": "Délai : 30 jours [1]."},
                                             "done": True, "prompt_eval_count": 40, "eval_count": 8})
        return httpx.Response(404)


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += s


def _embedder(engine: Engine, keep_alive: str | None = "0") -> OllamaEmbedder:
    clock = FakeClock()
    return OllamaEmbedder("http://ollama", "bge-m3", 4, transport=httpx.MockTransport(engine.handler),
                          keep_alive=keep_alive, clock=clock, sleep=clock.sleep)


# --- moteur d'embedding ---------------------------------------------------------

def test_sequential_profile_asks_ollama_not_to_keep_embedding_resident():
    engine = Engine()
    _embedder(engine).embed(["a"])
    _embedder(engine, keep_alive=None).embed(["b"])
    assert engine.embed_payloads[0]["keep_alive"] == "0"
    assert "keep_alive" not in engine.embed_payloads[1]  # profil par défaut inchangé


def test_release_unloads_then_confirms_absence_from_api_ps():
    engine = Engine()
    assert _embedder(engine).release() is True
    assert engine.calls == ["/api/ps", "/api/generate", "/api/ps"]
    assert BGE not in engine.resident


def test_release_is_noop_when_not_resident():
    engine = Engine()
    engine.resident.clear()
    assert _embedder(engine).release() is True
    assert engine.calls == ["/api/ps"]


def test_release_is_bounded_and_reports_failure_without_raising():
    engine = Engine(unload_works=False)
    assert _embedder(engine).release(timeout_s=1.0) is False
    assert engine.calls.count("/api/generate") == 1


def test_release_spends_one_budget_across_observation_and_unload():
    engine = Engine()
    clock = FakeClock()
    timeouts = []

    def handle(request):
        timeouts.append(request.extensions["timeout"]["read"])
        clock.sleep(0.6)
        return engine.handler(request)

    embedder = OllamaEmbedder("http://ollama", "bge-m3", 4, transport=httpx.MockTransport(handle),
                              clock=clock, sleep=clock.sleep)
    assert embedder.release(timeout_s=1) is False
    assert timeouts == pytest.approx([1.0, 0.4])
    assert engine.calls == ["/api/ps", "/api/generate"]


def test_release_reports_failure_when_engine_unreachable():
    def down(request):
        raise httpx.ConnectError("down")
    emb = OllamaEmbedder("http://ollama", "bge-m3", 4, transport=httpx.MockTransport(down), keep_alive="0")
    assert emb.release() is False


# --- parcours HTTP /v1/rag/query --------------------------------------------------

@pytest.fixture
def rag_app(settings, monkeypatch):
    def build(engine: Engine, *, sequential: bool, allowed=("qwen3:4b-q4_K_M",), max_waiters=4):
        s = replace(settings, model="qwen3:4b-q4_K_M", allowed_models=allowed, sequential_models=sequential,
                    max_waiters=max_waiters)
        app = create_app(s, ollama_transport=httpx.MockTransport(engine.handler))
        assert app.state.settings.host_reserve_mib >= RESERVE
        app.state.headroom = engine.headroom
        app.state.db = object()
        app.state.embedder = _embedder(engine, keep_alive="0" if sequential else None)
        hit = rag.Hit(document_id=str(uuid.uuid4()), chunk_id=str(uuid.uuid4()), page=1,
                      content="Le délai de paiement est de 30 jours.", score=0.9)
        monkeypatch.setattr(rag, "tenant_uuid", lambda engine_, slug: uuid.uuid4())
        monkeypatch.setattr(rag, "search", lambda *a, **k: [hit])
        return app
    return build


def _query(app):
    with TestClient(app) as c:
        return c.post("/v1/rag/query", json={"question": "Quel est le délai ?", "collection": "eval"},
                      headers=bearer(READONLY_KEY))


def test_scanned_pdf_ocr_rejection_never_persists_a_ready_document(rag_app, monkeypatch):
    app = rag_app(Engine(), sequential=False)
    keys_file = app.state.settings.keys_file
    keys = json.loads(keys_file.read_text())
    keys["credentials"][0]["scopes"].append("rag:write")
    keys_file.write_text(json.dumps(keys))

    def reject_scan(*_args, **_kwargs):
        raise Rejected("ocr_unavailable")

    monkeypatch.setattr("gateway.routers.rag.extract_isolated", reject_scan)
    monkeypatch.setattr(rag, "ingest", lambda *_args, **_kwargs: pytest.fail("document persisted"))
    with TestClient(app) as client:
        response = client.post("/v1/rag/documents", files={"file": ("scan.pdf", b"%PDF-1.7", "application/pdf")},
                               headers=bearer(V2_KEY))

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "ocr_unavailable"


def test_sequential_profile_releases_embedding_before_generation_and_answers(rag_app):
    engine = Engine()
    r = _query(rag_app(engine, sequential=True))
    assert r.status_code == 200, r.text
    assert r.json()["model"] == "qwen3:4b-q4_K_M" and r.json()["citations"]
    unload, chat = engine.calls.index("/api/generate"), engine.calls.index("/api/chat")
    assert unload < chat  # déchargement de l'embedding AVANT la génération


@pytest.mark.asyncio
async def test_active_chat_blocks_both_embedding_paths_before_they_call_ollama(rag_app, monkeypatch):
    engine = Engine()
    engine.resident.clear()
    app = rag_app(engine, sequential=True, max_waiters=0)
    keys_file = app.state.settings.keys_file
    keys = json.loads(keys_file.read_text())
    keys["credentials"][0]["scopes"].append("rag:write")
    keys_file.write_text(json.dumps(keys))
    monkeypatch.setattr("gateway.routers.rag.extract_isolated", lambda *args: object())

    def embed(*args, **kwargs):
        app.state.embedder.embed(["document"])
        pytest.fail("L'embedding ne doit pas démarrer pendant le chat")

    monkeypatch.setattr(rag, "search", embed)
    monkeypatch.setattr(rag, "ingest", embed)
    started, resume = asyncio.Event(), asyncio.Event()
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        original = app.state.router.complete

        async def hold_chat(*args, **kwargs):
            started.set()
            await resume.wait()
            return await original(*args, **kwargs)

        monkeypatch.setattr(app.state.router, "complete", hold_chat)
        chat = asyncio.create_task(client.post("/v1/chat", json={"prompt": "Bonjour"}, headers=bearer(V2_KEY)))
        try:
            await asyncio.wait_for(started.wait(), 3)
            query = await client.post("/v1/rag/query", json={"question": "Quel est le délai ?"},
                                      headers=bearer(READONLY_KEY))
            ingest = await client.post("/v1/rag/documents", files={"file": ("d.txt", b"texte")},
                                       headers=bearer(V2_KEY))
            assert query.status_code == ingest.status_code == 429
            assert "/api/embed" not in engine.calls
        finally:
            resume.set()
            result = await chat
        assert result.status_code == 200


@pytest.mark.asyncio
async def test_rag_slot_is_held_from_embedding_before_generation(rag_app, monkeypatch):
    engine = Engine()
    app = rag_app(engine, sequential=True, max_waiters=0)
    original = rag.search
    embedding_started, resume = Event(), Event()

    def hold_search(*args, **kwargs):
        app.state.embedder.embed(["texte"])
        embedding_started.set()
        assert resume.wait(3)
        return original(*args, **kwargs)

    monkeypatch.setattr(rag, "search", hold_search)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        query = asyncio.create_task(client.post("/v1/rag/query", json={"question": "Quel est le délai ?"},
                                               headers=bearer(READONLY_KEY)))
        try:
            assert await asyncio.to_thread(embedding_started.wait, 2)
            chat = await client.post("/v1/chat", json={"prompt": "Bonjour"}, headers=bearer(V2_KEY))
            assert chat.status_code == 429
            assert engine.chat_models == []
        finally:
            resume.set()
            result = await query
        assert result.status_code == 200


def test_without_sequential_profile_resident_embedding_yields_controlled_503(rag_app):
    """Reproduit l'échec de la CI : BGE-M3 résident, mémoire insuffisante, aucun repli autorisé."""
    engine = Engine()
    r = _query(rag_app(engine, sequential=False))
    assert r.status_code == 503
    err = r.json()["error"]
    assert err["code"] == "no_model_available"
    assert "qwen3:4b-q4_K_M=insufficient_memory" in err["message"]
    assert r.headers["Retry-After"] == "30"
    assert engine.chat_models == []  # aucune génération tentée


def test_failed_release_keeps_memory_protection_and_never_generates(rag_app):
    engine = Engine(unload_works=False)
    r = _query(rag_app(engine, sequential=True))
    assert r.status_code == 503 and "insufficient_memory" in r.json()["error"]["message"]
    assert engine.chat_models == []


def test_allowed_06_is_not_auto_selected_when_primary_does_not_fit(rag_app):
    engine = Engine(free_with_embedding=4000)
    r = _query(rag_app(engine, sequential=False, allowed=("qwen3:4b-q4_K_M", "qwen3:0.6b")))
    assert r.status_code == 503
    assert "qwen3:4b-q4_K_M=insufficient_memory" in r.json()["error"]["message"]
    assert "qwen3:0.6b" not in r.json()["error"]["message"]
    assert engine.chat_models == []


def test_06_is_not_part_of_default_rag_route(rag_app):
    engine = Engine()
    r = _query(rag_app(engine, sequential=False, allowed=("qwen3:4b-q4_K_M",)))
    assert "qwen3:0.6b" not in r.json()["error"]["message"]


def test_allowed_06_is_not_rag_fallback_when_primary_memory_is_short(rag_app):
    engine = Engine(free_with_embedding=4800)
    r = _query(rag_app(engine, sequential=False, allowed=("qwen3:4b-q4_K_M", "qwen3:0.6b")))
    # 0.6B est installé, autorisé et tient dans la mémoire, mais aucun repli auto n'existe.
    assert r.status_code == 503
    assert "qwen3:4b-q4_K_M=insufficient_memory" in r.json()["error"]["message"]
    assert engine.chat_models == []


# --- P1-A : réglages hybrides (le défaut publié reste identique) ----------------------

def test_hybrid_default_reproduces_published_fusion_and_bounds_are_enforced():
    d = rag.DEFAULT_HYBRID
    assert (d.vector_weight, d.lexical_weight, d.rrf_k, d.lexical_scope, d.min_candidates) == (1.0, 1.0, 60, "collection", 20)
    for bad in ({"lexical_scope": "web"}, {"lexical_weight": 2}, {"rrf_k": 0}, {"vector_weight": -1}):
        with pytest.raises(ValueError):
            rag.HybridConfig(**bad)
    sql = str(rag._HYBRID_SQL[(1024, "candidates")])
    assert "c.id IN (SELECT id FROM cand)" in sql and ":wl" in sql
    assert "c.id IN (SELECT id FROM cand) " not in str(rag._HYBRID_SQL[(1024, "collection")]).split("l AS")[1].split("SELECT c.document_id")[0]


def test_rag_embedding_failure_returns_controlled_503(rag_app, monkeypatch):
    from gateway.rag.embed import EmbeddingUnavailable

    app = rag_app(Engine(), sequential=True)

    def fail(*args, **kwargs):
        raise EmbeddingUnavailable("private upstream error")

    monkeypatch.setattr(rag, "search", fail)
    response = _query(app)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "embedding_unavailable"
    assert "private upstream error" not in response.text
