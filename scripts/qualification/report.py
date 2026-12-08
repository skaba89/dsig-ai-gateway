#!/usr/bin/env python3
"""Q08 - Rapports de qualification, maturite et GO/NO-GO a partir des PREUVES.

  report.py --evidence state/qualification [--evidence autre/dir] --out docs/qualification/RESULTATS.md

Regles :
* un objectif ne monte que si une preuve le justifie ; sans preuve, il reste au
  niveau declare dans docs/MATURITY.md (score initial 51/100) ;
* un critere GO/NO-GO sans preuve est NON MESURE, donc bloquant ;
* aucun chiffre n'est produit sans fichier source, cite dans le rapport.
"""

from __future__ import annotations

import argparse
import json
import statistics
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Niveaux declares (docs/MATURITY.md, 2026-12-08) : 12 objectifs, 610/12 = 51.
BASELINE: dict[str, int] = {
    "Socle Ultra-Lite": 70,
    "Inference locale Qwen3 0.6B": 10,
    "V03 PostgreSQL, RLS, migrations": 70,
    "V04 File, worker, cache": 70,
    "V05 Documents / OCR": 60,
    "V06 RAG": 55,
    "V07/V10 ML": 50,
    "V08/V09 Voix, vision": 25,
    "Securite / DevSecOps": 70,
    "Integrations DSIG": 30,
    "Exploitation (sauvegarde, rollback, restauration)": 35,
    "Licences commerciales": 65,
}

# Seuils proposes (a valider par la DSIG) pour l'activation de l'IA sur le VPS.
CRIT = {
    "accuracy_min": 0.6,
    "gen_tps_min": 5.0,
    "case_p95_max_s": 30.0,
    "embed_semantic_min": 7,
    "rag_recall3_min": 0.8,
    "reserve_mib": 3072,
}


@dataclass
class Evidence:
    path: Path
    doc: dict[str, Any]


def load_evidence(dirs: list[Path]) -> dict[str, list[Evidence]]:
    found: dict[str, list[Evidence]] = {}
    for d in dirs:
        if not d.exists():
            continue
        for p in sorted(d.rglob("*.json")):
            try:
                doc = json.loads(p.read_text())
            except (json.JSONDecodeError, UnicodeDecodeError):
                continue
            if isinstance(doc, dict) and "kind" in doc:
                found.setdefault(doc["kind"], []).append(Evidence(p, doc))
    for v in found.values():
        v.sort(key=lambda e: e.doc.get("generated_at", ""))
    return found


def latest(ev: dict[str, list[Evidence]], kind: str) -> Evidence | None:
    return ev[kind][-1] if ev.get(kind) else None


def model_result(bench: Evidence | None, model: str) -> dict[str, Any] | None:
    if not bench:
        return None
    return next(
        (r for r in bench.doc.get("results", []) if r.get("model") == model and "error" not in r), None
    )


def guard_max_level(bench: Evidence | None) -> int | None:
    if not bench:
        return None
    log = bench.path.parent / "guard-watch.jsonl"
    if not log.exists():
        return None
    levels = [json.loads(x)["level"] for x in log.read_text().splitlines() if x.strip()]
    return max(levels) if levels else 0


def criteria(ev: dict[str, list[Evidence]]) -> list[dict[str, Any]]:
    bench = latest(ev, "model-benchmark")
    q06 = latest(ev, "model-benchmark") and latest(ev, "nonregression-verdict")
    biz = latest(ev, "business-qualification")
    restore = latest(ev, "restore-test")
    q = model_result(bench, "qwen3:0.6b")
    e = model_result(bench, "bge-m3:latest") or model_result(bench, "bge-m3")
    out = []

    def add(name: str, status: str | None, detail: str, src: Evidence | None) -> None:
        out.append(
            {
                "critere": name,
                "statut": status or "NON MESURE",
                "detail": detail,
                "source": str(src.path) if src else "-",
            }
        )

    if q:
        acc = q["accuracy"]["rate"]
        tps = q["throughput"]["gen_tps"]["p50"]
        p95 = q["accuracy"]["latency_s"]["p95"]
        add(
            "Qwen3 0.6B : exactitude",
            "PASS" if acc >= CRIT["accuracy_min"] else "FAIL",
            f"{acc:.0%} (seuil {CRIT['accuracy_min']:.0%})",
            bench,
        )
        add(
            "Qwen3 0.6B : debit generation",
            "PASS" if tps and tps >= CRIT["gen_tps_min"] else "FAIL",
            f"p50 {tps} tok/s (seuil {CRIT['gen_tps_min']})",
            bench,
        )
        add(
            "Qwen3 0.6B : latence p95 des cas",
            "PASS" if p95 is not None and p95 <= CRIT["case_p95_max_s"] else "FAIL",
            f"{p95} s (seuil {CRIT['case_p95_max_s']} s)",
            bench,
        )
    else:
        add("Qwen3 0.6B : mesures", None, "aucun banc reussi", bench)
    if e:
        sem = e["semantic"]["correct"]
        add(
            "BGE-M3 : coherence semantique",
            "PASS" if sem >= CRIT["embed_semantic_min"] else "FAIL",
            f"{sem}/{e['semantic']['triplets']} triplets",
            bench,
        )
    else:
        add("BGE-M3 : mesures", None, "aucun banc reussi", bench)
    if bench:
        inc = bench.doc.get("incident")
        lvl = guard_max_level(bench)
        mins = [r.get("cold_load", {}).get("host_min_available_mib") for r in bench.doc.get("results", [])]
        mins = [x for x in mins if x is not None]
        ok = not inc and lvl is not None and lvl < 2
        add(
            "Reserve 3 Gio preservee (garde-fou)",
            "PASS" if ok else "FAIL",
            f"incident={inc or 'aucun'} ; niveau max garde-fou={lvl} ; "
            f"RAM min au chargement={min(mins) if mins else '?'} Mio",
            bench,
        )
    else:
        add("Reserve 3 Gio preservee (garde-fou)", None, "pas de banc", None)
    v = latest(ev, "nonregression-verdict")
    if q06 and v:
        bad = [k for k, x in v.doc["apps"].items() if not x["pass"]]
        add(
            "Non-regression applications DSIG",
            "PASS" if v.doc["pass"] else "FAIL",
            "toutes PASS" if not bad else "FAIL : " + ", ".join(bad),
            v,
        )
    else:
        add("Non-regression applications DSIG", None, "pas de mesure pendant l'IA", v)
    if biz and "rag" in biz.doc["results"] and "recall_at_3" in biz.doc["results"]["rag"]:
        r3 = biz.doc["results"]["rag"]["recall_at_3"]
        add(
            "RAG : rappel@3 (bge-m3)",
            "PASS" if r3 >= CRIT["rag_recall3_min"] else "FAIL",
            f"{r3:.0%} (seuil {CRIT['rag_recall3_min']:.0%})",
            biz,
        )
    else:
        add("RAG : rappel@3 (bge-m3)", None, "evaluation metier non executee", biz)
    if restore:
        add(
            "Sauvegarde chiffree + restauration isolee",
            "PASS" if restore.doc.get("pass") else "FAIL",
            f"RTO mesure {restore.doc.get('rto_measured_s')} s ; "
            f"age sauvegarde {restore.doc.get('rpo_backup_age_s')} s",
            restore,
        )
    else:
        add("Sauvegarde chiffree + restauration isolee", None, "aucun test de restauration", None)
    return out


def maturity(ev: dict[str, list[Evidence]], crits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    st = {c["critere"]: c["statut"] for c in crits}
    rows = []

    def row(obj: str, score: int, why: str) -> None:
        rows.append({"objectif": obj, "declare": BASELINE[obj], "mesure": score, "justification": why})

    q_keys = [k for k in st if k.startswith("Qwen3 0.6B")]
    if (
        q_keys
        and all(st[k] == "PASS" for k in q_keys)
        and st.get("Reserve 3 Gio preservee (garde-fou)") == "PASS"
        and st.get("Non-regression applications DSIG") == "PASS"
    ):
        row(
            "Inference locale Qwen3 0.6B",
            85,
            "qualifie sur le VPS : mesures archivees, reserve et non-regression OK",
        )
    elif q_keys and all(st[k] != "NON MESURE" for k in q_keys):
        row("Inference locale Qwen3 0.6B", 60, "execute et mesure sur le VPS, criteres GO non tous atteints")
    else:
        row("Inference locale Qwen3 0.6B", BASELINE["Inference locale Qwen3 0.6B"], "aucune mesure")
    rag = st.get("RAG : rappel@3 (bge-m3)")
    row(
        "V06 RAG",
        70 if rag == "PASS" else BASELINE["V06 RAG"],
        "BGE-M3 mesure + rappel@k sur corpus annote"
        if rag == "PASS"
        else "pas d'evaluation rappel@k reussie",
    )
    biz = latest(ev, "business-qualification")
    ocr = (biz.doc["results"].get("ocr") if biz else None) or {}
    cer50 = (ocr.get("cer") or {}).get("p50")
    row(
        "V05 Documents / OCR",
        70 if cer50 is not None and cer50 <= 0.05 else BASELINE["V05 Documents / OCR"],
        f"CER p50={cer50}" if cer50 is not None else "OCR non mesure sur le VPS",
    )
    fc = (biz.doc["results"].get("forecast") if biz else None) or {}
    ml_ok = bool(fc.get("series")) and all(
        "dsig_ml_mae" in s and s["dsig_ml_mae"] <= s["naive_mae"] for s in fc["series"]
    )
    row(
        "V07/V10 ML",
        60 if ml_ok else BASELINE["V07/V10 ML"],
        "dsig_ml >= reference naive sur toutes les series (synthetiques)" if ml_ok else "dsig_ml non evalue",
    )
    restore = st.get("Sauvegarde chiffree + restauration isolee")
    mig = latest(ev, "migration-verify")
    exp_score = BASELINE["Exploitation (sauvegarde, rollback, restauration)"]
    if restore == "PASS":
        exp_score = 85 if mig and mig.doc.get("pass") else 70
    row(
        "Exploitation (sauvegarde, rollback, restauration)",
        exp_score,
        "restauration isolee chronometree" + (" + migration verifiee" if exp_score == 85 else "")
        if restore == "PASS"
        else "aucune restauration reussie",
    )
    row(
        "Socle Ultra-Lite",
        85 if mig and mig.doc.get("pass") else BASELINE["Socle Ultra-Lite"],
        "migration verifiee sur le VPS (05-security, readyz, modeles)"
        if mig and mig.doc.get("pass")
        else "migration non executee",
    )
    done = {r["objectif"] for r in rows}
    for obj, base in BASELINE.items():
        if obj not in done:
            row(obj, base, "hors perimetre de mesure de cette qualification")
    order = list(BASELINE)
    return sorted(rows, key=lambda r: order.index(r["objectif"]))


def render(ev: dict[str, list[Evidence]]) -> tuple[str, dict[str, Any]]:
    crits = criteria(ev)
    mat = maturity(ev, crits)
    score = round(statistics.fmean(r["mesure"] for r in mat))
    declared = round(statistics.fmean(BASELINE.values()))
    go = all(c["statut"] == "PASS" for c in crits)
    L = [
        "# Resultats de qualification independante (genere)",
        "",
        "Genere par `scripts/qualification/report.py` a partir des fichiers de preuve cites. "
        "Ne pas editer a la main.",
        "",
    ]
    bench = latest(ev, "model-benchmark")
    if bench:
        d = bench.doc
        L += [
            "## Banc des modeles",
            "",
            f"Source : `{bench.path}` ({d['generated_at']}, Ollama {d.get('ollama_version')})",
            f"Conteneur : {d.get('container')}",
            "",
        ]
        for s in d.get("skipped", []):
            L.append(f"- **{s['model']}** non teste : {s['reason']}")
        L += [
            "",
            "| Modele | Chargement a froid (s) | Exactitude | FR | tok/s p50 | TTFT p50 (s) | "
            "Pic memoire conteneur (Mio) | RAM hote min (Mio) | Dechargement (s) |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
        for r in d.get("results", []):
            if "error" in r:
                L.append(f"| {r['model']} | ERREUR : {r['error']} ||||||||")
                continue
            cold = r.get("cold_load", {})
            if r["type"] == "llm":
                res = r["throughput"]["resources"]
                L.append(
                    f"| {r['model']} | {cold.get('wall_s')} | "
                    f"{r['accuracy']['passed']}/{r['accuracy']['total']} | "
                    f"{r['accuracy']['french_quality_mean']} | {r['throughput']['gen_tps']['p50']} | "
                    f"{r['throughput']['ttft_s']['p50']} | {res.get('container_peak_mem_mib')} | "
                    f"{res.get('host_min_available_mib')} | {r['unload']['seconds']} |"
                )
            else:
                L.append(
                    f"| {r['model']} | {cold.get('wall_s')} | semantique {r['semantic']['correct']}/"
                    f"{r['semantic']['triplets']} | - | - | - | "
                    f"{r['resources'].get('container_peak_mem_mib')} | "
                    f"{r['resources'].get('host_min_available_mib')} | {r['unload']['seconds']} |"
                )
        for r in d.get("results", []):
            if r.get("type") == "llm":
                L += [
                    "",
                    f"### Concurrence et saturation - {r['model']}",
                    "",
                    "| Concurrence | OK | Echecs | Latence p50 (s) | p95 (s) | Debit agrege (tok/s) |",
                    "|---|---|---|---|---|---|",
                ]
                for lv in r["concurrency"]["levels"]:
                    L.append(
                        f"| {lv['concurrency']} | {lv['ok']} | {lv['failed']} {lv['fail_status'] or ''} | "
                        f"{lv['latency_s']['p50']} | {lv['latency_s']['p95']} | {lv['aggregate_tps']} |"
                    )
                sat = r["concurrency"]["saturation"]
                L.append(
                    f"\nRafale de {sat['burst']} : {sat['ok']} OK, rejets {sat['rejected']}, "
                    f"serveur vivant apres : {sat['server_alive_after']}."
                )
                L += [
                    "",
                    "Gestion des erreurs : "
                    + ", ".join(
                        f"{x['case']}={x['result']}{'' if x['pass'] else ' (inattendu)'}" for x in r["errors"]
                    ),
                ]
        if d.get("incident"):
            L += ["", f"**INCIDENT** : {d['incident']}"]
    v = latest(ev, "nonregression-verdict")
    if v:
        L += ["", "## Non-regression des applications", "", f"Source : `{v.path}`", ""]
        for app, r in v.doc["apps"].items():
            L.append(
                f"- {'PASS' if r['pass'] else 'FAIL'} **{app}**"
                + ("" if r["pass"] else " : " + "; ".join(r["issues"]))
            )
    biz = latest(ev, "business-qualification")
    if biz:
        L += [
            "",
            "## Qualification metier (donnees synthetiques)",
            "",
            f"Source : `{biz.path}` (LLM {biz.doc['llm']})",
            "",
            "```json",
            json.dumps(
                {
                    k: {kk: vv for kk, vv in v.items() if kk not in ("detail",)} if isinstance(v, dict) else v
                    for k, v in biz.doc["results"].items()
                },
                indent=1,
                ensure_ascii=False,
            )[:6000],
            "```",
        ]
    L += [
        "",
        "## GO / NO-GO - activation IA sur le VPS (profil Ultra-Lite)",
        "",
        "| Critere | Statut | Detail | Preuve |",
        "|---|---|---|---|",
    ]
    L += [
        f"| {c['critere']} | **{c['statut']}** | {c['detail']} | `{Path(c['source']).name}` |" for c in crits
    ]
    L += [
        "",
        f"**Decision : {'GO' if go else 'NO-GO'}**"
        + ("" if go else " - tout critere FAIL ou NON MESURE est bloquant."),
        "",
        "## Maturite par objectif",
        "",
        "| Objectif | Declare | Mesure | Justification |",
        "|---|---|---|---|",
    ]
    L += [f"| {r['objectif']} | {r['declare']} | **{r['mesure']}** | {r['justification']} |" for r in mat]
    L += [
        "",
        f"**Score declare : {declared}/100 - score fonde sur les preuves : {score}/100.**",
        "",
        "Le niveau 95-99 exige production supervisee, restauration en conditions reelles, "
        "client reel et audit "
        "externe : il ne peut pas etre atteint par des tests seuls.",
    ]
    return "\n".join(L) + "\n", {
        "go": go,
        "score": score,
        "declared": declared,
        "criteria": crits,
        "maturity": mat,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--evidence", action="append", default=[])
    ap.add_argument("--out", required=True)
    ap.add_argument("--json-out")
    a = ap.parse_args(argv)
    ev = load_evidence([Path(x) for x in (a.evidence or ["state/qualification"])])
    md, data = render(ev)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(md)
    if a.json_out:
        Path(a.json_out).write_text(json.dumps(data, indent=2, ensure_ascii=False))
    print(
        f"{a.out} : {'GO' if data['go'] else 'NO-GO'} ; "
        f"score {data['score']}/100 (declare {data['declared']})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
