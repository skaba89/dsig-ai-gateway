"""Évaluation RAG mesurée : vrai BGE-M3 (Ollama), vrai pgvector, vrai code de la passerelle.

Exécutée par .github/workflows/rag-eval.yml (jamais par les tests unitaires).
Corpus SYNTHÉTIQUE annoté (tests/rag_eval/corpus.json) : la mesure porte sur la
chaîne et le modèle d'embedding, pas sur la pertinence métier avec des documents
clients. Seuils déclarés AVANT la première mesure ; ne pas les abaisser pour obtenir un vert.
"""
from __future__ import annotations

import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from gateway import rag
from gateway.auth import digest
from gateway.config import Settings
from gateway.contracts import OcrPage, OcrResult
from gateway.db import tenant_tx
from gateway.main import create_app
from gateway.rag.embed import HashingEmbedder, OllamaEmbedder
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

OLLAMA = os.getenv("RAG_EVAL_OLLAMA_URL")
OWNER_URL = os.getenv("TEST_OWNER_DATABASE_URL")
CHAT_MODEL = os.getenv("RAG_EVAL_CHAT_MODEL")
if not (OLLAMA and OWNER_URL):
    pytest.skip("RAG_EVAL_OLLAMA_URL / TEST_OWNER_DATABASE_URL absents", allow_module_level=True)

ROOT = Path(__file__).resolve().parents[2]
CORPUS = json.loads((ROOT / "tests/rag_eval/corpus.json").read_text("utf-8"))
OUT = Path(os.getenv("RAG_EVAL_OUT", str(ROOT / "state" / "rag-eval.json")))
KEY = "rag-eval-" + "e" * 40
# Seuils déclarés avant mesure (docs/RAG-EVAL.md).
MIN_RECALL_AT_3 = 0.85
MIN_MRR_AT_5 = 0.75
MIN_ANSWERS_OK = 5      # sur 6
MIN_REFUSALS = 3        # sur 4 questions hors corpus
RESULTS: dict = {"corpus": {"documents": len(CORPUS["documents"]), "queries": len(CORPUS["queries"]),
                            "nature": "synthétique annoté"}}


def _save():
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(RESULTS, ensure_ascii=False, indent=1), "utf-8")


@pytest.fixture(scope="module")
def engines():
    env = {**os.environ, "MIGRATION_DATABASE_URL": OWNER_URL}
    app_dir = ROOT / "app"
    for step in (("downgrade", "base"), ("upgrade", "head")):
        subprocess.run([sys.executable, "-m", "alembic", "-c", str(app_dir / "alembic.ini"), *step],  # noqa: S603
                       check=True, env=env, cwd=app_dir)
    owner = create_engine(OWNER_URL)
    with owner.begin() as c:
        c.execute(text("ALTER ROLE dsig_app LOGIN PASSWORD 'test-app-pw'"))
        for slug in ("eval-bge", "eval-hash"):
            c.execute(text("INSERT INTO tenants (slug, name) VALUES (:s, :s)"), {"s": slug})
    app_url = make_url(OWNER_URL).set(username="dsig_app", password="test-app-pw")
    app_engine = create_engine(app_url)
    yield app_engine, app_url
    app_engine.dispose()
    owner.dispose()


def _ingest(engine, tenant, embedder):
    tid = rag.tenant_uuid(engine, tenant)
    ids = {}
    started = time.monotonic()
    for key, body in CORPUS["documents"].items():
        res = OcrResult(mime_type="text/plain", pages=[OcrPage(number=1, text=body, method="text_layer")])
        doc_id, _, _ = rag.ingest(engine, tid, embedder, res, filename=f"{key}.txt", data=body.encode(),
                                  collection="eval")
        ids[doc_id] = key
    return tid, ids, time.monotonic() - started


def _measure(engine, tid, ids, embedder, mode="vector", hybrid=rag.DEFAULT_HYBRID, queries=None):
    r1 = r3 = 0
    rr, lat, top_rel, scores_out = [], [], [], []
    misses = []
    queries = CORPUS["queries"] if queries is None else queries
    for item in queries:
        t = time.monotonic()
        hits = rag.search(engine, tid, embedder, item["q"], collection="eval", top_k=10, min_score=-1.0,
                          mode=mode, hybrid=hybrid)
        lat.append(time.monotonic() - t)
        ranked = list(dict.fromkeys(ids[h.document_id] for h in hits))[:5]
        rel = set(item["relevant"])
        r1 += bool(rel & set(ranked[:1]))
        r3 += bool(rel & set(ranked[:3]))
        rank = next((i + 1 for i, d in enumerate(ranked) if d in rel), None)
        rr.append(1 / rank if rank else 0.0)
        if rank != 1:
            misses.append({"q": item["q"], "attendu": sorted(rel), "obtenu": ranked[:3]})
        if hits:
            top_rel.append(hits[0].score)
    for q in CORPUS["out_of_corpus"]:
        hits = rag.search(engine, tid, embedder, q, collection="eval", top_k=1, min_score=-1.0)
        scores_out.append(hits[0].score if hits else 0.0)
    n = len(queries)
    return {"model": embedder.model, "mode": mode, "recall_at_1": round(r1 / n, 3), "recall_at_3": round(r3 / n, 3),
            "mrr_at_5": round(sum(rr) / n, 3), "query_latency_median_s": round(statistics.median(lat), 3),
            "top1_score_in_corpus": {"min": round(min(top_rel), 3), "median": round(statistics.median(top_rel), 3)},
            "top1_score_out_of_corpus": {"max": round(max(scores_out), 3),
                                         "median": round(statistics.median(scores_out), 3)},
            "misses": misses, "_scores_in": top_rel, "_scores_out": scores_out}


def test_retrieval_bge_m3_against_lexical_baseline(engines):
    engine, _ = engines
    bge = OllamaEmbedder(OLLAMA, "bge-m3", 1024)
    tid, ids, ingest_s = _ingest(engine, "eval-bge", bge)
    real = _measure(engine, tid, ids, bge)
    real["ingest_seconds"] = round(ingest_s, 1)
    htid, hids, _ = _ingest(engine, "eval-hash", HashingEmbedder())
    base = _measure(engine, htid, hids, HashingEmbedder())
    # V24 : même corpus en mode hybride (plein texte français + vecteurs, RRF). Mesuré
    # et publié sans seuil : il ne devient le défaut que s'il fait au moins aussi bien.
    hybrid = _measure(engine, tid, ids, bge, mode="hybrid")
    # P1-B : un seuil de similarité peut-il, seul, séparer questions du corpus et hors corpus ?
    s_in, s_out = real.pop("_scores_in"), real.pop("_scores_out")
    for m in (hybrid, base):
        m.pop("_scores_in"), m.pop("_scores_out")
    sweep = [{"seuil": t / 100, "questions_corpus_conservees": round(sum(x >= t / 100 for x in s_in) / len(s_in), 3),
              "hors_corpus_ecartees": round(sum(x < t / 100 for x in s_out) / len(s_out), 3)}
             for t in range(30, 62, 2)]
    real["threshold_sweep"] = {"top1_in_corpus": len(s_in), "top1_out_of_corpus": len(s_out),
                               "separable": min(s_in) > max(s_out), "points": sweep}
    RESULTS["retrieval"] = {"bge-m3": real, "bge-m3-hybrid": hybrid, "baseline_lexical": base,
                            "thresholds": {"recall_at_3": MIN_RECALL_AT_3, "mrr_at_5": MIN_MRR_AT_5}}
    _save()
    print(json.dumps(RESULTS["retrieval"], ensure_ascii=False, indent=1))
    assert real["recall_at_3"] >= MIN_RECALL_AT_3
    assert real["mrr_at_5"] >= MIN_MRR_AT_5
    assert real["recall_at_3"] >= base["recall_at_3"]


# P1-A : corpus de calibration et de validation DISTINCTS (partition fixe, rang pair /
# impair). Les réglages sont choisis sur la calibration seulement ; la validation dit
# s'ils généralisent. 18 questions par moitié : écarts de moins de 1/18 non significatifs.
HYBRID_GRID = {
    "publie (poids 1/1, k=60, collection)": rag.DEFAULT_HYBRID,
    "lexical 0,5": rag.HybridConfig(lexical_weight=0.5),
    "lexical 0,25": rag.HybridConfig(lexical_weight=0.25),
    "reclassement candidats": rag.HybridConfig(lexical_scope="candidates"),
    "reclassement candidats, lexical 0,5": rag.HybridConfig(lexical_scope="candidates", lexical_weight=0.5),
    "reclassement candidats, lexical 0,25, k=20": rag.HybridConfig(lexical_scope="candidates",
                                                                   lexical_weight=0.25, rrf_k=20),
}


def _key(m):
    return (m["mrr_at_5"], m["recall_at_1"], m["recall_at_3"])


def test_hybrid_calibration_then_validation(engines):
    engine, _ = engines
    bge = OllamaEmbedder(OLLAMA, "bge-m3", 1024)
    tid = rag.tenant_uuid(engine, "eval-bge")
    ids = _doc_ids(engine)
    if not ids:  # corpus non encore ingéré par le test de récupération
        tid, ids, _ = _ingest(engine, "eval-bge", bge)
    calib, valid = CORPUS["queries"][0::2], CORPUS["queries"][1::2]
    strip = lambda m: {k: m[k] for k in ("recall_at_1", "recall_at_3", "mrr_at_5")}  # noqa: E731
    vec_calib = strip(_measure(engine, tid, ids, bge, queries=calib))
    vec_valid = strip(_measure(engine, tid, ids, bge, queries=valid))
    grid = {name: strip(_measure(engine, tid, ids, bge, mode="hybrid", hybrid=cfg, queries=calib))
            for name, cfg in HYBRID_GRID.items()}
    best = max(grid, key=lambda n: _key(grid[n]))
    best_valid = strip(_measure(engine, tid, ids, bge, mode="hybrid", hybrid=HYBRID_GRID[best], queries=valid))
    no_regression = all(best_valid[k] >= vec_valid[k] for k in vec_valid)
    RESULTS["hybrid_calibration"] = {
        "split": "questions de rang pair = calibration (18), impair = validation (18)",
        "vector_calibration": vec_calib, "vector_validation": vec_valid, "grid_calibration": grid,
        "best_on_calibration": best, "best_validation": best_valid,
        "promote_as_default": False,
        "verdict": "aucune régression face au vectoriel sur la validation" if no_regression
                   else "régression face au vectoriel sur la validation : le vectoriel reste le défaut"}
    _save()
    print(json.dumps(RESULTS["hybrid_calibration"], ensure_ascii=False, indent=1))
    # Mesure publiée, pas un seuil : le mode par défaut reste vectoriel quoi qu'il arrive ici.
    assert set(grid) == set(HYBRID_GRID)


@pytest.mark.skipif(not CHAT_MODEL, reason="RAG_EVAL_CHAT_MODEL absent")
def test_answers_cite_sources_and_refuse_out_of_corpus(engines, tmp_path):
    _, app_url = engines
    keys = tmp_path / "keys.json"
    keys.write_text(json.dumps({"version": 2, "credentials": [
        {"id": "eval", "tenant": "eval-bge", "app": "eval", "scopes": ["rag:read"], "sha256": digest(KEY)}]}))
    settings = Settings(ollama_url=OLLAMA, model=CHAT_MODEL, allowed_models=(CHAT_MODEL,), keys_file=keys,
                        min_interval_s=0, request_timeout_s=600, database_url=app_url.render_as_string(False),
                        embed_model="bge-m3", embed_dimensions=1024,
                        # Profil CI explicite = profil VPS : réserve hôte 3 Gio inchangée, un seul
                        # modèle résident, BGE-M3 déchargé avant chaque génération (séquentiel).
                        sequential_models=True)
    app = create_app(settings)
    h = {"Authorization": f"Bearer {KEY}"}
    with TestClient(app) as c:
        docs = _doc_ids(app.state.db)
        ungrounded = app.state.metrics.rag_ungrounded

        def ungrounded_total():
            return sum(x.value for m in ungrounded.collect() for x in m.samples if x.name.endswith("_total"))
        answers = []
        headroom = []
        for item in CORPUS["answers"]:
            headroom.append(app.state.headroom())
            before = ungrounded_total()
            t = time.monotonic()
            r = c.post("/v1/rag/query", json={"question": item["q"], "collection": "eval"}, headers=h)
            assert r.status_code == 200, r.text
            body = r.json()
            cited = {docs.get(x["document_id"]) for x in body["citations"]}
            correct = any(e in body["answer"] for e in item["expect_any"])
            ok = correct and item["doc"] in cited
            answers.append({"q": item["q"], "ok": ok, "seconds": round(time.monotonic() - t, 1),
                            "answer": body["answer"][:300], "cited": sorted(x for x in cited if x),
                            "answer_correct": correct, "citation_correct": item["doc"] in cited,
                            "citations_only_relevant": bool(cited) and cited <= {item["doc"]},
                            "refused": body["insufficient_information"], "ungrounded": ungrounded_total() > before})
        refusals = []
        for q in CORPUS["out_of_corpus"]:
            r = c.post("/v1/rag/query", json={"question": q, "collection": "eval"}, headers=h)
            assert r.status_code == 200, r.text
            body = r.json()
            refusals.append({"q": q, "refused": body["insufficient_information"], "answer": body["answer"][:200],
                             "model_called": body["model"] is not None,
                             "answered_with_sources": not body["insufficient_information"] and bool(body["citations"])})
    RESULTS["generation"] = {
        "model": CHAT_MODEL, "answers_ok": sum(a["ok"] for a in answers), "answers_total": len(answers),
        "refusals": sum(r["refused"] for r in refusals), "out_of_corpus_total": len(refusals),
        "answer_latency_median_s": statistics.median([a["seconds"] for a in answers]),
        "host_available_mib_before_answer": {"min": min(h for h in headroom if h is not None),
                                             "max": max(h for h in headroom if h is not None)},
        "host_reserve_mib": settings.host_reserve_mib,
        # P1-B : taux mesurés séparément (questions du corpus : n réponses ; hors corpus : m questions).
        "rates": {
            "reponses_correctes": _rate(answers, "answer_correct"),
            "citations_correctes": _rate(answers, "citation_correct"),
            "citations_uniquement_pertinentes": _rate(answers, "citations_only_relevant"),
            "refus_injustifies": _rate(answers, "refused"),
            "reponses_non_fondees": _rate(answers, "ungrounded"),
            "refus_hors_corpus": _rate(refusals, "refused"),
            "hors_corpus_repondu_avec_sources": _rate(refusals, "answered_with_sources")},
        "thresholds": {"answers_ok": MIN_ANSWERS_OK, "refusals": MIN_REFUSALS},
        "detail": {"answers": answers, "out_of_corpus": refusals}}
    _save()
    print(json.dumps(RESULTS["generation"], ensure_ascii=False, indent=1))
    assert RESULTS["generation"]["answers_ok"] >= MIN_ANSWERS_OK
    assert RESULTS["generation"]["refusals"] >= MIN_REFUSALS


def _rate(rows, key):
    return {"n": len(rows), "count": sum(bool(r[key]) for r in rows),
            "rate": round(sum(bool(r[key]) for r in rows) / len(rows), 3)}


def _doc_ids(engine):
    tid = rag.tenant_uuid(engine, "eval-bge")
    with tenant_tx(engine, tid) as conn:
        return {str(r.id): r.filename.removesuffix(".txt")
                for r in conn.execute(text("SELECT id, filename FROM documents WHERE tenant_id = :t"), {"t": tid})}
