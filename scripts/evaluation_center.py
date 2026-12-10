#!/usr/bin/env python3
"""Import, historisation et comparaison hors ligne des preuves d'évaluation DSIG."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import tempfile
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
DOCUMENT_FORMATS = ("pdf_texte", "docx", "scan")
RETRIEVAL_VARIANTS = ("bge-m3", "bge-m3-hybrid", "baseline_lexical")
RAG_RATES = {
    "reponses_correctes": "higher",
    "citations_correctes": "higher",
    "citations_uniquement_pertinentes": "higher",
    "refus_injustifies": "lower",
    "reponses_non_fondees": "lower",
    "refus_hors_corpus": "higher",
    "hors_corpus_repondu_avec_sources": "lower",
}


def _encoded(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _mapping(data: Any, label: str) -> dict:
    if not isinstance(data, dict):
        raise ValueError(f"{label} doit être un objet JSON")
    return data


def _section(data: dict, key: str) -> dict:
    return _mapping(data[key], key) if key in data else {}


def _number(data: Any, label: str, unit: str) -> int | float | None:
    if data is None:
        return None
    valid = type(data) in (int, float) and math.isfinite(data) and data >= 0
    if not valid or (unit == "ratio" and data > 1) or (unit == "count" and data != int(data)):
        raise ValueError(f"{label} contient une mesure {unit} invalide")
    return data


def _metric(
    values: dict,
    key: str,
    unit: str,
    direction: str,
    *,
    thresholds: dict | None = None,
    required: bool = False,
) -> dict:
    value = _number(values.get(key), key, unit)
    threshold = _number((thresholds or {}).get(key), f"seuil {key}", unit)
    return {
        "value": value, "unit": unit, "direction": direction, "threshold": threshold, "required": required,
    }


def _rag(report: dict) -> tuple[dict, dict]:
    if not (report.keys() & {"retrieval", "generation", "corpus", "ollama_memory"}):
        raise ValueError("format de rapport RAG non reconnu")
    retrieval, generation = _section(report, "retrieval"), _section(report, "generation")
    metrics, models = {}, {}
    retrieval_thresholds = _section(retrieval, "thresholds")
    for variant in RETRIEVAL_VARIANTS:
        result = _section(retrieval, variant)
        models[variant] = result.get("model")
        for key in ("recall_at_1", "recall_at_3", "mrr_at_5"):
            required = variant == "bge-m3" and key in ("recall_at_3", "mrr_at_5")
            thresholds = retrieval_thresholds if required else None
            metrics[f"retrieval.{variant}.{key}"] = _metric(
                result, key, "ratio", "higher", thresholds=thresholds, required=required,
            )
        key = "query_latency_median_s"
        metrics[f"retrieval.{variant}.{key}"] = _metric(result, key, "seconds", "lower")

    thresholds = _section(generation, "thresholds")
    for key in ("answers_ok", "refusals"):
        metrics[f"generation.{key}"] = _metric(
            generation, key, "count", "higher", thresholds=thresholds, required=True,
        )
    rates = _section(generation, "rates")
    for key, direction in RAG_RATES.items():
        metrics[f"generation.rates.{key}"] = _metric(_section(rates, key), "rate", "ratio", direction)
    metrics["generation.answer_latency_median_s"] = _metric(
        generation, "answer_latency_median_s", "seconds", "lower",
    )
    metrics["ollama.peak_mib"] = _metric(_section(report, "ollama_memory"), "peak_mib", "MiB", "lower")
    corpus = _section(report, "corpus")
    context = {
        "retrieval_models": models,
        "generation_model": generation.get("model"),
        "documents": _number(corpus.get("documents"), "documents", "count"),
        "queries": _number(corpus.get("queries"), "queries", "count"),
        "answers_total": _number(generation.get("answers_total"), "answers_total", "count"),
        "out_of_corpus_total": _number(generation.get("out_of_corpus_total"), "out_of_corpus_total", "count"),
    }
    return metrics, context


def _documents(reports: list[dict]) -> tuple[dict, dict]:
    by_format: dict[str, dict] = {}
    for report in reports:
        name = report.get("format")
        if name not in DOCUMENT_FORMATS or name in by_format:
            raise ValueError(f"format documentaire inconnu ou dupliqué : {name!r}")
        by_format[name] = report
    metrics, context = {}, {}
    for name in DOCUMENT_FORMATS:
        report = by_format.get(name, {})
        thresholds = _section(report, "seuils")
        for key in ("exactitude_type", "precision_champs", "rappel_champs", "f1_champs"):
            required = key in ("exactitude_type", "f1_champs")
            metrics[f"{name}.{key}"] = _metric(
                report, key, "ratio", "higher",
                thresholds=thresholds if required else None, required=required,
            )
        metrics[f"{name}.duree_s"] = _metric(report, "duree_s", "seconds", "lower")
        context[name] = {
            "documents": _number(report.get("documents"), "documents", "count"),
            "expected_fields": _number(report.get("champs_attendus"), "champs_attendus", "count"),
        }
    return metrics, context


def _read_report(data: bytes) -> dict:
    return _mapping(json.loads(data), "rapport")


def record(args: argparse.Namespace) -> dict:
    if not re.fullmatch(r"[a-f0-9]{40}", args.commit):
        raise ValueError("un SHA Git complet de 40 caractères est requis")
    measured = datetime.fromisoformat(args.measured_at)
    if measured.tzinfo is None:
        raise ValueError("--measured-at doit préciser un fuseau horaire")
    if any(not value.strip() for value in (args.environment, args.source)):
        raise ValueError("--environment et --source doivent être renseignés")
    raw = [path.read_bytes() for path in args.reports]
    reports = [_read_report(data) for data in raw]
    if args.suite == "rag":
        if len(reports) != 1:
            raise ValueError("la suite RAG exige un seul rapport rag-eval.json")
        metrics, context = _rag(reports[0])
    else:
        metrics, context = _documents(reports)
    corpus_digests = sorted({_sha(path.read_bytes()) for path in args.corpus})
    snapshot = {
        "schema_version": SCHEMA_VERSION, "suite": args.suite, "commit": args.commit,
        "measured_at": measured.isoformat(), "environment": args.environment,
        "source": args.source, "source_result": args.source_result, "corpus_sha256": corpus_digests,
        "report_sha256": sorted(_sha(data) for data in raw), "context": context, "metrics": metrics,
    }
    identifier = _save(args.store, snapshot)
    return {"id": identifier, "suite": args.suite, "commit": args.commit}


def _save(store: Path, snapshot: dict) -> str:
    data = _encoded(snapshot)
    identifier = _sha(data)
    store.mkdir(parents=True, exist_ok=True)
    destination = store / f"{identifier}.json"
    if destination.exists():
        if destination.read_bytes() != data:
            raise ValueError(f"preuve altérée dans le registre : {identifier}")
        return identifier
    with tempfile.NamedTemporaryFile(dir=store, suffix=".tmp", delete=False) as pending:
        path = Path(pending.name)
    try:
        path.write_bytes(data)
        os.replace(path, destination)
    finally:
        path.unlink(missing_ok=True)
    return identifier


def _load(store: Path, identifier: str) -> dict:
    if not re.fullmatch(r"[a-f0-9]{64}", identifier):
        raise ValueError("identifiant de preuve SHA-256 invalide")
    data = (store / f"{identifier}.json").read_bytes()
    if _sha(data) != identifier:
        raise ValueError(f"preuve altérée dans le registre : {identifier}")
    snapshot = _read_report(data)
    if snapshot.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("version de preuve non prise en charge")
    return snapshot


def _history(store: Path, suite: str | None) -> list[dict]:
    rows = []
    for path in store.glob("*.json"):
        if not re.fullmatch(r"[a-f0-9]{64}", path.stem):
            continue
        snapshot = _load(store, path.stem)
        if suite is None or snapshot["suite"] == suite:
            rows.append({"id": path.stem, **{key: snapshot[key] for key in (
                "suite", "commit", "measured_at", "environment", "source", "source_result",
            )}})
    rows.sort(key=lambda row: (datetime.fromisoformat(row["measured_at"]), row["id"]), reverse=True)
    return rows


def _change(before: dict, after: dict) -> tuple[float | None, str]:
    if before["value"] is None or after["value"] is None:
        return None, "not_measured"
    delta = Decimal(str(after["value"])) - Decimal(str(before["value"]))
    if not delta:
        return 0.0, "unchanged"
    improved = delta > 0 if after["direction"] == "higher" else delta < 0
    return float(delta), "improved" if improved else "regressed"


def _check_sample_counts(before: dict, after: dict) -> None:
    if after["suite"] == "rag":
        groups = [("rag", ("documents", "queries", "answers_total", "out_of_corpus_total"),
                   before["context"], after["context"])]
    else:
        groups = [(fmt, ("documents", "expected_fields"), before["context"][fmt], after["context"][fmt])
                  for fmt in DOCUMENT_FORMATS]
    for label, fields, previous, current in groups:
        for field in fields:
            baseline_count, candidate_count = previous[field], current[field]
            if None not in (baseline_count, candidate_count) and baseline_count != candidate_count:
                raise ValueError(f"preuves non comparables, effectif différent : {label}.{field}")


def compare(store: Path, baseline: str, candidate: str) -> dict:
    before, after = _load(store, baseline), _load(store, candidate)
    for key in ("suite", "environment", "corpus_sha256"):
        if before[key] != after[key]:
            raise ValueError(f"preuves non comparables, champ différent : {key}")
    _check_sample_counts(before, after)
    rows, blockers = {}, []
    for key, value in after["metrics"].items():
        previous = before["metrics"][key]
        delta, change = _change(previous, value)
        threshold = value["threshold"]
        rows[key] = {"baseline": previous["value"], "candidate": value["value"], "delta": delta,
                     "change": change, "unit": value["unit"],
                     "baseline_threshold": previous["threshold"], "candidate_threshold": threshold}
        if value["required"]:
            if change == "not_measured" or threshold is None or previous["threshold"] is None:
                blockers.append({"metric": key, "reason": "missing_required_evidence"})
            elif threshold != previous["threshold"]:
                blockers.append({"metric": key, "reason": "threshold_changed"})
        for source, measure in (("baseline", previous), ("candidate", value)):
            minimum = measure["threshold"]
            if minimum is not None and measure["value"] is not None and measure["value"] < minimum:
                blockers.append({"metric": key, "source": source, "reason": "below_recorded_threshold"})
        if value["unit"] in ("ratio", "count") and change == "regressed":
            blockers.append({"metric": key, "reason": "quality_regression"})
    for source, snapshot in (("baseline", before), ("candidate", after)):
        if snapshot["source_result"] != "success":
            blockers.append({"source": source, "reason": "source_not_successful"})
    return {"baseline": baseline, "candidate": candidate, "status": "blocked" if blockers else "clear",
            "blockers": blockers, "metrics": rows}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", required=True, type=Path, help="répertoire du registre local")
    actions = parser.add_subparsers(dest="action", required=True)
    capture = actions.add_parser("record", help="enregistrer une preuve existante")
    capture.add_argument("--suite", choices=("rag", "documents"), required=True)
    capture.add_argument("--commit", required=True)
    capture.add_argument("--measured-at", required=True, help="date ISO 8601 avec fuseau")
    capture.add_argument("--environment", required=True, help="profil d'exécution comparable")
    capture.add_argument("--source", required=True, help="URL d'exécution CI ou référence du journal local")
    capture.add_argument("--source-result", choices=("success", "failure", "unknown"), required=True)
    capture.add_argument(
        "--corpus", action="append", required=True, type=Path, help="fichier de corpus à la révision mesurée",
    )
    capture.add_argument("reports", nargs="+", type=Path)
    history = actions.add_parser("history", help="lister les preuves importées")
    history.add_argument("--suite", choices=("rag", "documents"))
    diff = actions.add_parser("compare", help="comparer deux preuves du même corpus et environnement")
    diff.add_argument("baseline")
    diff.add_argument("candidate")
    diff.add_argument("--check", action="store_true", help="code 1 si la comparaison bloque")
    args = parser.parse_args(argv)
    try:
        if args.action == "record":
            result = record(args)
        elif args.action == "history":
            result = _history(args.store, args.suite)
        else:
            result = compare(args.store, args.baseline, args.candidate)
        sys.stdout.write(_encoded(result).decode())
    except (OSError, ValueError, OverflowError) as exc:
        print(f"Évaluation : {exc}", file=sys.stderr)
        return 2
    return int(args.action == "compare" and args.check and result["status"] == "blocked")


if __name__ == "__main__":
    raise SystemExit(main())
