#!/usr/bin/env python3
"""Q07 - Qualification metier sur jeux synthetiques.

Taches :
  invoices    extraction structuree de factures (LLM, JSON) - exactitude par champ
  tenders     analyse d'appels d'offres (LLM) - exactitude des reponses
  rag         recherche documentaire (bge-m3) - rappel@1/@3, MRR
  expenses    classification des depenses (LLM) - exactitude, F1 macro
  forecast    previsions - MAE/MAPE vs naif saisonnier (dsig_ml si importable)
  anomalies   detection d'anomalies - precision/rappel (dsig_ml si importable)
  french      reponses en francais - rubrique reproductible
  ocr         OCR de factures PDF via la passerelle Enterprise (/v1/documents/extract) - CER

  business_eval.py --tasks invoices,expenses,rag --llm qwen3:0.6b --out f.json
  business_eval.py --tasks forecast,anomalies --out f.json      # sans Ollama

La reserve memoire de 3 Gio est surveillee pendant toute l'evaluation.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bench_models as bm  # noqa: E402
import business_metrics as m  # noqa: E402
import qlib  # noqa: E402

DATA = Path(__file__).resolve().parents[2] / "tests" / "qualification" / "datasets"
INVOICE_FIELDS = ["numero", "date", "fournisseur", "total_ht", "tva", "total_ttc", "devise"]


def load(name: str) -> list[dict[str, Any]]:
    return [json.loads(x) for x in (DATA / f"{name}.jsonl").read_text().splitlines() if x.strip()]


class Ctx:
    def __init__(self, a: argparse.Namespace):
        self.a = a
        self._ol: qlib.Ollama | None = None
        self.sampler: bm.Sampler | None = None
        self.think: bool | None = False

    @property
    def ol(self) -> qlib.Ollama:
        if self._ol is None:
            self._ol = qlib.Ollama(qlib.discover_ollama_url(self.a.ollama_url))
            c = qlib.find_ai_container("ollama")
            self.sampler = bm.Sampler(qlib.cgroup_dir(c.id) if c else None, self.a.reserve_mib)
            self.sampler.start()
            self.think = bm.detect_think_support(self._ol, self.a.llm)
        return self._ol

    def ask(self, prompt: str, n: int = 200) -> tuple[str, float]:
        if self.sampler:
            bm.guard(self.sampler)
        g = bm.generate(self.ol, self.a.llm, prompt, n, self.think)
        return bm.strip_think(g["text"])[0], g["wall_s"]


def _limit(rows: list, a: argparse.Namespace) -> list:
    return rows[: a.limit] if a.limit else rows


def _num(v: Any) -> float | None:
    try:
        return float(re.sub(r"[^\d.\-]", "", str(v).replace(",", ".")))
    except ValueError:
        return None


def _json(text: str) -> dict[str, Any]:
    mt = re.search(r"\{.*\}", text, re.S)
    if not mt:
        return {}
    try:
        return json.loads(mt.group(0))
    except json.JSONDecodeError:
        return {}


def task_invoices(c: Ctx) -> dict[str, Any]:
    rows = _limit(load("invoices"), c.a)
    per_field = dict.fromkeys(INVOICE_FIELDS, 0)
    lat, samples = [], []
    for r in rows:
        prompt = (
            "Extrais les informations de cette facture en JSON strict avec les cles : numero, date "
            "(format AAAA-MM-JJ), fournisseur, total_ht, tva, total_ttc (nombres entiers sans espace) "
            "et devise. Reponds uniquement par le JSON.\n\n" + r["text"]
        )
        out, s = c.ask(prompt, 220)
        lat.append(s)
        got, exp = _json(out), r["expected"]
        for f in INVOICE_FIELDS:
            if f in ("total_ht", "tva", "total_ttc"):
                ok = _num(got.get(f)) == exp[f]
            else:
                ok = bm.norm(str(exp[f])) in bm.norm(str(got.get(f, "")))
            per_field[f] += ok
        samples.append({"id": r["id"], "json_valid": bool(got)})
    n = len(rows)
    return {
        "n": n,
        "field_accuracy": {f: round(v / n, 3) for f, v in per_field.items()},
        "overall": round(sum(per_field.values()) / (n * len(INVOICE_FIELDS)), 3),
        "json_valid_rate": round(sum(x["json_valid"] for x in samples) / n, 3),
        "latency_s": qlib.summarize(lat),
    }


def task_tenders(c: Ctx) -> dict[str, Any]:
    ok = tot = 0
    lat = []
    for r in _limit(load("tenders"), c.a):
        for q in r["questions"]:
            out, s = c.ask(f"Document :\n{r['text']}\n\nQuestion : {q['q']} Reponds brievement.", 60)
            lat.append(s)
            tot += 1
            if q["check"] == "number":
                ok += any(abs(v - q["expected"]) < 1e-6 for v in bm._numbers(out))
            else:
                ok += bm.norm(str(q["expected"])) in bm.norm(out).replace(" ", "") or bm.norm(
                    str(q["expected"])
                ) in bm.norm(out)
    return {"n": tot, "accuracy": round(ok / tot, 3) if tot else None, "latency_s": qlib.summarize(lat)}


def task_expenses(c: Ctx) -> dict[str, Any]:
    rows = _limit(load("expenses"), c.a)
    cats = sorted({r["expected"] for r in load("expenses")})
    y, p, lat = [], [], []
    for r in rows:
        out, s = c.ask(
            f'Classe la depense "{r["libelle"]}" dans UNE categorie parmi : {", ".join(cats)}. '
            "Reponds uniquement par le nom de la categorie.",
            12,
        )
        lat.append(s)
        guess = next((k for k in cats if k in bm.norm(out)), "inconnu")
        y.append(r["expected"])
        p.append(guess)
    return {
        "n": len(rows),
        "accuracy": round(m.accuracy(y, p), 3),
        "macro_f1": m.macro_f1(y, p),
        "latency_s": qlib.summarize(lat),
    }


def task_rag(c: Ctx) -> dict[str, Any]:
    docs, qs = load("rag_corpus"), load("rag_questions")
    c.ol  # noqa: B018 - initialise la surveillance
    t = time.monotonic()
    dv = c.ol.post("/api/embed", {"model": c.a.embed, "input": [f"{d['title']}. {d['text']}" for d in docs]})
    t_index = time.monotonic() - t
    t = time.monotonic()
    qv = c.ol.post("/api/embed", {"model": c.a.embed, "input": [q["question"] for q in qs]})
    t_query = time.monotonic() - t
    ranked = []
    for v in qv["embeddings"]:
        scores = sorted(
            ((bm.cosine(v, d), docs[i]["id"]) for i, d in enumerate(dv["embeddings"])), reverse=True
        )
        ranked.append([doc_id for _, doc_id in scores])
    exp = [q["expected_doc"] for q in qs]
    return {
        "n_docs": len(docs),
        "n_questions": len(qs),
        "recall_at_1": round(m.recall_at_k(ranked, exp, 1), 3),
        "recall_at_3": round(m.recall_at_k(ranked, exp, 3), 3),
        "mrr": round(m.mrr(ranked, exp), 3),
        "index_s": round(t_index, 3),
        "query_batch_s": round(t_query, 3),
        "embed_model": c.a.embed,
    }


def _dsig_ml():
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ml"))
        from dsig_ml import models  # noqa: PLC0415

        return models
    except ImportError:
        return None


def task_forecast(c: Ctx) -> dict[str, Any]:
    ml = _dsig_ml()
    out = []
    for s in load("forecast"):
        naive = m.seasonal_naive(s["train"], s["horizon"], s["season_length"])
        row = {
            "id": s["id"],
            "naive_mae": round(m.mae(s["expected"], naive), 3),
            "naive_mape": round(m.mape(s["expected"], naive), 4),
        }
        if ml:
            f = ml.forecast(s["train"], s["horizon"], season_length=s["season_length"])
            pred = f.get("forecast", [])
            if len(pred) == s["horizon"]:
                row |= {
                    "dsig_ml_mae": round(m.mae(s["expected"], pred), 3),
                    "dsig_ml_algorithm": f.get("algorithm"),
                }
        out.append(row)
    return {
        "engine": "dsig_ml + naif" if ml else "naif saisonnier seul (dsig_ml non installe)",
        "series": out,
    }


def task_anomalies(c: Ctx) -> dict[str, Any]:
    ml = _dsig_ml()
    out = []
    for s in load("anomalies"):
        found = m.robust_z_anomalies(s["values"])
        row = {
            "id": s["id"],
            "expected": len(s["expected"]),
            "robust_z": m.detection_scores(s["expected"], found),
        }
        if ml:
            import pandas as pd  # noqa: PLC0415 - dependance de l'image ML uniquement

            r = ml.detect_anomalies(pd.DataFrame({"v": s["values"]}), contamination=0.03)
            row["dsig_ml_isolation_forest"] = m.detection_scores(
                s["expected"], [a["row"] for a in r["anomalies"]]
            )
        out.append(row)
    return {
        "engine": "z-score robuste" + (" + dsig_ml IsolationForest" if ml else " (dsig_ml non installe)"),
        "series": out,
    }


def task_french(c: Ctx) -> dict[str, Any]:
    res = []
    for r in load("french"):
        out, s = c.ask(r["prompt"], 220)
        q = bm.french_quality(out)
        inc = any(bm.norm(w) in bm.norm(out) for w in r["must_include_any"])
        res.append(
            {"id": r["id"], "fr_score": q["score"], "on_topic": inc, "latency_s": s, "answer": out[:400]}
        )
    return {
        "n": len(res),
        "french_mean": round(sum(x["fr_score"] for x in res) / len(res), 3),
        "on_topic_rate": round(sum(x["on_topic"] for x in res) / len(res), 3),
        "detail": res,
    }


def task_ocr(c: Ctx) -> dict[str, Any]:
    if not (c.a.gateway_url and c.a.gateway_key_env):
        return {"skipped": "OCR via passerelle Enterprise : --gateway-url et --gateway-key-env requis"}
    pdf_dir = Path(c.a.pdf_dir)
    if not pdf_dir.exists():
        return {"skipped": f"documents absents : make_datasets.py --render-pdf --pdf-out {pdf_dir}"}
    key = os.environ[c.a.gateway_key_env]
    cers, lat = [], []
    mode = "png (OCR Tesseract)" if (pdf_dir / "inv-000.png").exists() else "pdf (couche texte)"
    for inv in _limit(load("invoices"), c.a):
        p = pdf_dir / f"{inv['id']}.png"
        if not p.exists():
            p = pdf_dir / f"{inv['id']}.pdf"
        boundary = "dsigqualif" + inv["id"]
        ctype = "image/png" if p.suffix == ".png" else "application/pdf"
        body = (
            (
                f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{p.name}"\r\n'
                f"Content-Type: {ctype}\r\n\r\n"
            ).encode()
            + p.read_bytes()
            + f"\r\n--{boundary}--\r\n".encode()
        )
        req = urllib.request.Request(  # noqa: S310 - URL locale fournie par l'exploitant
            c.a.gateway_url.rstrip("/") + "/v1/documents/extract",
            data=body,
            headers={
                "Authorization": "Bearer " + key,
                "Content-Type": f"multipart/form-data; boundary={boundary}",
            },
        )
        t = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=300) as r:  # noqa: S310
                text = "\n".join(pg.get("text", "") for pg in json.load(r).get("pages", []))
        except urllib.error.HTTPError as e:
            return {"error": f"HTTP {e.code}", "detail": e.read()[:200].decode(errors="replace")}
        lat.append(time.monotonic() - t)
        cers.append(m.cer(inv["text"], text))
    return {"n": len(cers), "mode": mode, "cer": qlib.summarize(cers), "latency_s": qlib.summarize(lat)}


TASKS = {
    "invoices": task_invoices,
    "tenders": task_tenders,
    "rag": task_rag,
    "expenses": task_expenses,
    "forecast": task_forecast,
    "anomalies": task_anomalies,
    "french": task_french,
    "ocr": task_ocr,
}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tasks", default=",".join(TASKS))
    ap.add_argument("--llm", default="qwen3:0.6b")
    ap.add_argument("--embed", default="bge-m3:latest")
    ap.add_argument("--limit", type=int, default=0, help="nombre maximal d'exemples par tache")
    ap.add_argument("--reserve-mib", type=int, default=3072)
    ap.add_argument("--ollama-url")
    ap.add_argument("--gateway-url")
    ap.add_argument(
        "--gateway-key-env", help="variable d'environnement contenant la cle (jamais en argument)"
    )
    ap.add_argument("--pdf-dir", default="state/qualification/pdf")
    ap.add_argument("--out", default=f"state/qualification/business-{qlib.stamp()}.json")
    a = ap.parse_args(argv)
    if a.llm in bm.REFUSED:
        ap.error(f"{a.llm} : {bm.REFUSED[a.llm]}")
    c = Ctx(a)
    results: dict[str, Any] = {}
    incident = None
    for name in [t.strip() for t in a.tasks.split(",") if t.strip()]:
        print(f"[TASK] {name}", flush=True)
        try:
            results[name] = TASKS[name](c)
        except bm.ReserveBreach as e:
            incident = {"task": name, "reason": str(e)}
            break
        except (qlib.OllamaError, OSError, RuntimeError) as e:
            results[name] = {"error": f"{type(e).__name__}: {e}"}
    if c.sampler:
        c.sampler.stop_evt.set()
        try:
            c.ol.unload_all()
        except (OSError, qlib.OllamaError, TimeoutError):
            pass
    p = qlib.write_evidence(
        a.out,
        "business-qualification",
        {
            "llm": a.llm,
            "embed": a.embed,
            "limit": a.limit,
            "results": results,
            "incident": incident,
            "datasets": "synthetiques (make_datasets.py, graine fixe)",
        },
    )
    print(p)
    if incident:
        return 2
    return 1 if any("error" in r for r in results.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
