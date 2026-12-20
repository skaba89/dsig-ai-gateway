"""V16 : les SaaS DSIG continuent de fonctionner sans la passerelle.

Drapeaux désactivés par défaut, application suspendue jamais appelée, données
synthétiques exigées pour GuineaCare et Gestion Scolaire Pro, coupe-circuit,
aucune exception remontée à l'application.
"""
from __future__ import annotations

import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import fakeredis
import httpx
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sdk" / "python"))
from dsig_gateway import DeadlineExceededError, GatewayClient  # noqa: E402
from dsig_gateway.integrations import CATALOG, GatewayFeature, app_status  # noqa: E402
from dsig_gateway.integrations.guinea_tender import GuineaTenderAI, collection_for  # noqa: E402
from dsig_gateway.integrations.kora_finance import KoraFinanceAI  # noqa: E402
from gateway.auth import digest  # noqa: E402
from gateway.config import Settings  # noqa: E402
from gateway.main import create_app  # noqa: E402

KEY = "k" * 48


@pytest.fixture(autouse=True)
def no_flags(monkeypatch):
    for entry in CATALOG.values():
        if entry["flag"]:
            monkeypatch.delenv(entry["flag"], raising=False)
    monkeypatch.delenv("DSIG_AI_SYNTHETIC_DATA", raising=False)


class Counting:
    def __init__(self, handler):
        self.calls, self.handler = 0, handler

    def __call__(self, req):
        self.calls += 1
        return self.handler(req)


def feature(app, handler, clock=None, **kw):
    transport = Counting(handler)
    f = GatewayFeature(app, lambda: GatewayClient("http://gw", KEY, transport=httpx.MockTransport(transport),
                                                  max_retries=0), clock=clock or (lambda: 0.0), **kw)
    return f, transport


def down(req):
    raise httpx.ConnectError("passerelle arrêtée", request=req)


def test_every_flag_is_off_by_default_and_nothing_is_called():
    for app in CATALOG:
        f, t = feature(app, lambda req: httpx.Response(200, json={"text": "x", "model": "m"}))
        out = f.run("test", lambda gw: gw.chat("x")["text"], fallback="parcours manuel")
        assert (out.ok, out.value) == (False, "parcours manuel")
        assert out.reason in ("disabled", "suspended") and t.calls == 0, app


def test_suspended_app_never_calls_even_if_someone_sets_a_flag(monkeypatch):
    assert CATALOG["guinee-logistique"]["status"] == "suspended"
    monkeypatch.setenv("DSIG_AI_GUINEE_LOGISTIQUE", "1")
    f, t = feature("guinee-logistique", lambda req: httpx.Response(200, json={}))
    assert f.run("x", lambda gw: gw.models()).reason == "suspended" and t.calls == 0


@pytest.mark.parametrize("app", ["guineacare", "gestion-scolaire-pro"])
def test_sensitive_apps_require_declared_synthetic_environment(monkeypatch, app):
    monkeypatch.setenv(CATALOG[app]["flag"], "1")
    assert app_status(app) == "synthetic_required"
    f, t = feature(app, lambda req: httpx.Response(200, json={"text": "ok", "model": "m"}))
    assert f.run("x", lambda gw: gw.chat("x")).reason == "synthetic_required" and t.calls == 0
    monkeypatch.setenv("DSIG_AI_SYNTHETIC_DATA", "1")
    assert f.run("x", lambda gw: gw.chat("x")["text"]).value == "ok"


def test_gateway_down_degrades_then_circuit_opens_then_half_opens(monkeypatch):
    monkeypatch.setenv("DSIG_AI_KORA_FINANCE", "1")
    now = [0.0]
    f, t = feature("kora-finance", down, clock=lambda: now[0], failure_threshold=3, open_seconds=60)
    for _ in range(3):
        out = f.run("x", lambda gw: gw.models(), fallback={})
        assert (out.ok, out.reason, out.value) == (False, "unavailable", {})
    assert t.calls == 3
    assert f.run("x", lambda gw: gw.models()).reason == "circuit_open" and t.calls == 3  # plus aucun appel
    now[0] = 61
    assert f.run("x", lambda gw: gw.models()).reason == "unavailable" and t.calls == 4   # un seul essai
    assert f.run("x", lambda gw: gw.models()).reason == "circuit_open" and t.calls == 4  # rouvert aussitôt


def test_only_one_circuit_probe_during_concurrent_recovery(monkeypatch):
    monkeypatch.setenv("DSIG_AI_KORA_FINANCE", "1")
    now = [0.0]
    f, transport = feature("kora-finance", down, clock=lambda: now[0], failure_threshold=1, open_seconds=60)
    assert f.run("x", lambda gw: gw.models()).reason == "unavailable"
    now[0] = 61
    started, release = Event(), Event()

    def probe(_gateway):
        started.set()
        assert release.wait(5)
        return {"models": []}

    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(f.run, "x", probe)
        try:
            assert started.wait(5)
            assert f.run("x", lambda gw: gw.models()).reason == "circuit_open"
            assert transport.calls == 1
        finally:
            release.set()
        assert result.result(timeout=5).ok
    assert f.run("x", lambda _gw: {"models": []}).ok


def test_deadline_and_sensitive_response_fields_do_not_escape_diagnostics(monkeypatch, caplog):
    monkeypatch.setenv("DSIG_AI_KORA_FINANCE", "1")
    canary = "SECRET-RESPONSE-CANARY"
    payload = {"error": {"code": canary, "request_id": canary, "message": canary}}
    f, _ = feature("kora-finance", lambda req: httpx.Response(503, json=payload))

    assert f.run("x", lambda gw: gw.models()).reason == "unavailable"

    def expire(_gateway):
        raise DeadlineExceededError(canary)

    assert f.run("x", expire, fallback={}).value == {}
    assert canary not in caplog.text


def test_quota_exhaustion_is_not_a_failure_and_keeps_circuit_closed(monkeypatch):
    monkeypatch.setenv("DSIG_AI_MAKITIPLUS", "1")
    quota = {"error": {"code": "quota_exceeded", "message": "m", "request_id": "r1"}}
    f, t = feature("makitiplus", lambda req: httpx.Response(429, headers={"Retry-After": "60"}, json=quota))
    for _ in range(5):
        out = f.run("x", lambda gw: gw.chat("x"))
        assert (out.reason, out.request_id) == ("quota_exceeded", "r1")
    assert t.calls == 5


def test_missing_key_or_rejected_key_is_reported_not_raised(monkeypatch):
    monkeypatch.setenv("DSIG_AI_GEOVISION", "1")
    monkeypatch.delenv("DSIG_GATEWAY_URL", raising=False)
    f = GatewayFeature("geovision", GatewayClient.from_env)
    assert f.run("x", lambda gw: gw.models()).reason == "unavailable"
    f2, _ = feature("geovision", lambda req: httpx.Response(401, json={"error": {"code": "unauthorized"}}))
    assert f2.run("x", lambda gw: gw.models()).reason == "misconfigured"


def test_unknown_app_is_a_programming_error():
    with pytest.raises(KeyError):
        GatewayFeature("application-inconnue", lambda: None)  # type: ignore[arg-type,return-value]


def test_catalog_and_documentation_agree():
    doc = (ROOT / "docs/INTEGRATIONS.md").read_text("utf-8")
    slugs = set(re.findall(r"^\| [^|]+ \| `([a-z0-9-]+)` \|", doc, re.M))
    assert slugs == set(CATALOG)
    for slug, entry in CATALOG.items():
        line = next(x for x in doc.splitlines() if f"`{slug}`" in x)
        assert ("SUSPENDUE" in line) == (entry["status"] == "suspended"), slug
        assert ("synthétiques" in line) == (entry["status"] == "synthetic_only"), slug
    assert {s for s, e in CATALOG.items() if e["priority"]} == {"kora-finance", "guinea-tender-ia"}


# --- Kora Finance contre la passerelle réelle (Ollama simulé, Valkey via fakeredis) ---

@pytest.fixture
def real_gateway(tmp_path, fake_ollama, monkeypatch):
    monkeypatch.setenv("DSIG_AI_KORA_FINANCE", "1")
    keys = tmp_path / "keys.json"
    keys.write_text(json.dumps({"version": 2, "credentials": [
        {"id": "c-kora", "tenant": "kora-finance", "app": "kora-backend",
         "scopes": ["jobs:read", "jobs:write", "documents:write"], "sha256": digest(KEY)}]}))
    app = create_app(Settings(keys_file=keys, min_interval_s=0, max_wait_s=1, quotas_enabled=True),
                     httpx.MockTransport(fake_ollama.handler), redis_client=fakeredis.FakeRedis())
    with TestClient(app) as tc:
        yield tc


def test_kora_anomaly_scan_is_idempotent_per_batch_against_real_gateway(real_gateway):
    ai = KoraFinanceAI(GatewayFeature("kora-finance", lambda: GatewayClient(
        "http://testserver", KEY, http_client=real_gateway, max_retries=0)))
    rows = [{"montant": float(i), "heure": float(i % 24)} for i in range(25)]
    a = ai.submit_anomaly_scan("2026-12-lot-001", rows)
    b = ai.submit_anomaly_scan("2026-12-lot-001", rows)
    assert a.ok and b.ok and a.value == b.value
    job = ai.anomaly_result(a.value)
    assert job.ok and job.value["type"] == "ml_anomaly" and job.value["status"] == "queued"


@pytest.mark.parametrize("rows", [
    [{"montant": 1.0}] * 5,                                    # trop peu de lignes pour le modèle
    [{"montant": float("nan")}] * 25,                          # valeur non finie
    [{"montant": "12"}] * 25,                                  # texte au lieu d'un nombre
])
def test_kora_invalid_batches_never_reach_the_queue(monkeypatch, rows):
    monkeypatch.setenv("DSIG_AI_KORA_FINANCE", "1")
    f, t = feature("kora-finance", lambda req: httpx.Response(202, json={"id": "j"}))
    assert KoraFinanceAI(f).submit_anomaly_scan("lot", rows).reason == "invalid_input" and t.calls == 0


# --- Guinea Tender IA : réponses citées uniquement ---

def rag(answer):
    return lambda req: httpx.Response(200, json=answer)


def test_tender_answers_without_citations_are_not_usable(monkeypatch):
    monkeypatch.setenv("DSIG_AI_GUINEA_TENDER_IA", "1")
    cited = {"answer": "Le 15 janvier.", "insufficient_information": False, "grounded": True, "citations": [
        {"document_id": "d", "chunk_id": "c", "score": 0.8, "excerpt": "date limite : 15 janvier"}]}
    f, _ = feature("guinea-tender-ia", rag(cited))
    assert GuineaTenderAI(f).ask("AO-2026/014", "Date limite ?").ok
    for bad in ({**cited, "citations": []}, {**cited, "insufficient_information": True}):
        f, _ = feature("guinea-tender-ia", rag(bad))
        assert GuineaTenderAI(f).ask("AO-2026/014", "Date limite ?").reason == "insufficient_information"
    # Un contenu sans preuve positive de grounding ne doit jamais être exploitable.
    for unverified in (
        {**cited, "grounded": False, "grounding_issues": ["unsupported_number:16"]},
        {**cited, "grounded": None},
        {key: value for key, value in cited.items() if key != "grounded"},
    ):
        f, _ = feature("guinea-tender-ia", rag(unverified))
        assert GuineaTenderAI(f).ask("AO-2026/014", "Date limite ?").reason == "unverified_answer"


def test_tender_collection_names_match_gateway_pattern():
    pattern = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")
    for tid in ("AO-2026/014", "DAO N° 12 — Conakry", "x" * 200):
        assert pattern.match(collection_for(tid)), tid
    assert collection_for("AO-2026/014") == "dao-ao-2026-014"
    with pytest.raises(ValueError):
        collection_for("///")


def test_tender_rejects_inconsistent_grounding(monkeypatch):
    monkeypatch.setenv("DSIG_AI_GUINEA_TENDER_IA", "1")
    answer = {"answer": "Le 15 janvier.", "insufficient_information": False, "grounded": True,
              "grounding_issues": ["suspect_source:1"], "citations": [
                  {"document_id": "d", "chunk_id": "c", "score": 0.8, "excerpt": "date limite : 15 janvier"}]}
    f, _ = feature("guinea-tender-ia", rag(answer))
    assert GuineaTenderAI(f).ask("AO-2026/014", "Date limite ?").reason == "unverified_answer"
