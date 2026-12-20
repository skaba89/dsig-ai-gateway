#!/usr/bin/env python3
"""Phase 8B.6: reproducible, synthetic GSP qualification; isolated use only."""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from collections import Counter
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "tests" / "qualification" / "gsp_cases" / "gsp_phase8b_100.jsonl"
FIELDS = {
    "finance": {"remaining", "credit", "currency"},
    "classification": {"category"},
    "extraction": {"student_id", "payment_date", "paid_amount", "currency"},
    "intent": {"intent"},
    "currency": {"currency"},
}
PROMPTS = {
    "finance": (
        "Calcule le reste à payer (jamais négatif) et le trop-perçu "
        "(zéro si aucun), à partir des chiffres fournis. "
        'JSON strict: {"remaining":"...", "credit":"...", "currency":"CODE_ISO"}.'
    ),
    "classification": (
        "Choisis une seule catégorie parmi PAIEMENT, ABSENCE, INSCRIPTION, RESULTATS, DOCUMENT, "
        'CLARIFY (ambiguïtés ou demandes multiples). JSON strict: {"category":"..."}.'
    ),
    "extraction": (
        "Extrais la référence d'élève, la date effective du paiement (AAAA-MM-JJ), "
        "le montant effectivement payé et sa monnaie. JSON strict: "
        '{"student_id":"...", "payment_date":"...", "paid_amount":"...", "currency":"CODE_ISO"}.'
    ),
    "intent": (
        "Choisis une seule intention parmi CONSULTER_SOLDE, DEMANDER_RECU, SIGNALER_ABSENCE, "
        "CONSULTER_NOTES, DEMANDER_INSCRIPTION, CLARIFY (négation, ambiguïté ou demandes multiples). "
        'JSON strict: {"intent":"..."}.'
    ),
    "currency": (
        "Normalise le libellé de devise déclaré; pour la zone GSP, CFA/FCFA signifie XOF. "
        'Codes admis GNF, XOF, EUR, USD; sinon CLARIFY. JSON strict: {"currency":"..."}.'
    ),
}


def no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def decode_answer(answer: str) -> dict[str, Any]:
    value = json.loads(answer, object_pairs_hook=no_duplicate_keys)
    if not isinstance(value, dict):
        raise ValueError("answer must be one JSON object")
    return value


def score(expected: dict[str, str], answer: dict[str, Any]) -> bool:
    # No substring match, regex harvesting, coercion or ignored extra fields.
    return expected.keys() == answer.keys() and all(
        type(answer[key]) is str and expected[key] == answer[key] for key in expected
    )


def load_dataset(path: Path = DATA) -> list[dict[str, Any]]:
    rows = [decode_answer(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != 100:
        raise ValueError("100 scenarios required")
    if len({r["id"] for r in rows}) != 100 or len({r["text"] for r in rows}) != 100:
        raise ValueError("duplicate IDs or prompts")
    counts = Counter((r["split"], r["category"]) for r in rows)
    required = {(s, c): 10 for s in ("reference", "holdout") for c in FIELDS}
    if counts != required:
        raise ValueError("each split must contain 10 cases per category")
    for row in rows:
        gold = row["expected"]
        if set(gold) != FIELDS[row["category"]] or not all(type(v) is str for v in gold.values()):
            raise ValueError(f"invalid expected answer: {row['id']}")
        if row["category"] == "finance" and set(row["ledger"]) != {
            "montant_total", "montant_paye", "devise"
        }:
            raise ValueError("finance requires trusted synthetic ledger")
        if row["category"] == "currency" and not isinstance(row["currency_label"], str):
            raise ValueError("currency case requires a source label")
    return rows


def prompt(row: dict[str, Any]) -> str:
    return (
        PROMPTS[row["category"]]
        + "\nRéponds uniquement par un objet JSON, tous champs de type chaîne. "
        "Pour les montants, sans séparateur de milliers, avec deux décimales pour EUR et USD, "
        "aucune pour GNF et XOF. Les références et les faits sont fictifs.\n"
        + row["text"]
    )


def isolated_url(value: str) -> str:
    parsed = urlsplit(value)
    if (
        parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "::1"}
        or parsed.port is None or parsed.port == 11434 or parsed.username or parsed.password
        or parsed.query or parsed.fragment or parsed.path not in ("", "/")
    ):
        raise ValueError("explicit non-default loopback port of isolated Ollama required")
    return value.rstrip("/")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


class LocalOllama:
    def __init__(self, base: str, model: str, timeout: float):
        self.base = isolated_url(base)
        self.model = model
        self.timeout = timeout
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def request(self, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        request = Request(  # noqa: S310 - URL validated as isolated loopback only; redirects disabled
            self.base + path,
            data=None if payload is None else json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        with self.opener.open(request, timeout=self.timeout) as response:
            data = response.read(2_000_001)
        if len(data) > 2_000_000:
            raise ValueError("response too large")
        return decode_answer(data.decode())

    def verify_model(self) -> str:
        items = self.request("/api/tags").get("models", [])
        for item in items:
            if item.get("name") == self.model and isinstance(item.get("digest"), str) and item["digest"]:
                return item["digest"]
        raise ValueError("model not preloaded on isolated server; no downloads attempted")

    def answer(self, row: dict[str, Any]) -> dict[str, Any]:
        obj = self.request("/api/generate", {
            "model": self.model, "prompt": prompt(row), "stream": False, "think": False,
            "format": "json", "options": {"temperature": 0, "seed": 42, "num_predict": 192},
        })
        if obj.get("done") is not True or not isinstance(obj.get("response"), str):
            raise ValueError("invalid or incomplete Ollama generation")
        return decode_answer(obj["response"])


def extraction_answer(row: dict[str, Any]) -> tuple[dict[str, str], dict[str, Any]]:
    from gateway.quality.smart_extraction import DEFAULT_FIELDS, extract_text

    # Explicit historical synthetic fixture convention (not inferred from text).
    # No model call, no access to the expected answer or scenario ID.
    report = extract_text(
        row["text"], cfa_currency="XOF", date_order="DMY",
        allow_unlabeled_student_reference=True,
    )
    answer = (
        {key: report.values[key] for key in DEFAULT_FIELDS}
        if report.status == "VERIFIED" else {"status": report.status}
    )
    return answer, asdict(report)


def hybrid_answer(row: dict[str, Any], ollama: LocalOllama | None) -> tuple[dict[str, Any], str]:
    kind = row["category"]
    if kind == "extraction":
        answer, _ = extraction_answer(row)
        return answer, "bqe_smart_extraction"
    if kind == "currency":
        from gateway.quality.smart_extraction import normalize_explicit_currency

        cur = normalize_explicit_currency(row["currency_label"], cfa_currency="XOF")
        return {"currency": cur if isinstance(cur, str) else "CLARIFY"}, "bqe_structured_currency"

    from gateway.quality.gsp_hybrid import (
        SchoolLedger,
        SchoolPrincipal,
        route_school_request,
    )

    tenant_id = "synthetic-school-a"
    student_id = "synthetic-student"
    principal = SchoolPrincipal(tenant_id=tenant_id, subject_id="synthetic-parent")

    class FixtureBackend:
        def authorize(self, who: Any, tenant: str, student: str, capability: str) -> bool:
            return (
                who == principal and tenant == tenant_id and student == student_id
                and capability in {
                    "balance:read", "receipt:route", "document:route",
                    "absence:route", "results:route", "registration:route",
                }
            )

        def get_balance(self, tenant: str, student: str) -> Any:
            if tenant != tenant_id or student != student_id:
                raise ValueError("unauthorized fixture lookup")
            # Classification/intent may route balance requests too; they use a fixed
            # neutral synthetic ledger, never the expected category/intent.
            ledger = row.get("ledger", {"montant_total": "10", "montant_paye": "0", "devise": "GNF"})
            return SchoolLedger(tenant_id=tenant, student_id=student, **ledger)

    result = route_school_request(
        row["text"], principal=principal, tenant_id=tenant_id, student_id=student_id,
        backend=FixtureBackend(),
    )
    if kind == "finance":
        if result.status != "balance" or result.balance is None:
            return {"status": result.status}, "gsp_adapter"
        return {
            "remaining": result.balance.montant_restant,
            "credit": result.balance.trop_percu,
            "currency": result.balance.devise,
        }, "gsp_adapter"
    field = "category" if kind == "classification" else "intent"
    if result.status == "clarify":
        return {field: "CLARIFY"}, "gsp_adapter"
    if result.status not in {"route", "balance"}:
        return {"status": result.status}, "gsp_adapter"
    return {field: getattr(result, field)}, "gsp_adapter"


def strategy_for(row: dict[str, Any], mode: str) -> str:
    if mode == "raw":
        return "raw_model"
    if row["category"] == "extraction":
        return "bqe_smart_extraction"
    if row["category"] == "currency":
        return "bqe_structured_currency"
    return "gsp_adapter"


def summarize(details: list[dict[str, Any]], expected_count: int) -> dict[str, Any]:
    groups: dict[str, Any] = {}
    for key in ("split", "category", "strategy"):
        grouped: dict[str, Counter[str]] = {}
        for item in details:
            counts = grouped.setdefault(item[key], Counter())
            counts[item["status"]] += 1
        groups[key] = {
            k: {status: counts[status] for status in ("pass", "fail", "error", "not_executed")}
            for k, counts in sorted(grouped.items())
        }
    statuses = Counter(x["status"] for x in details)
    passed = statuses["pass"]
    times = sorted(x["latency_s"] for x in details if x["status"] in {"pass", "fail", "error"})

    def percentile(q: float) -> float | None:
        if not times:
            return None
        return times[max(0, min(len(times) - 1, int(q * len(times) + 0.999999) - 1))]
    return {
        "expected": expected_count, "passed": passed, "failed": statuses["fail"],
        "errors": statuses["error"], "not_executed": statuses["not_executed"],
        "executed": statuses["pass"] + statuses["fail"] + statuses["error"],
        "accuracy_all_cases": passed / expected_count,
        "latency_s": {"p50": percentile(0.5), "p95": percentile(0.95),
                      "max": max(times) if times else None},
        "by": groups,
        "verdict": "PASS" if passed == expected_count and len(details) == expected_count else "NO-GO",
    }


def memory_available_mib() -> int:
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) // 1024
    raise RuntimeError("cannot read Linux MemAvailable")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", required=True, choices=("validate", "raw", "hybrid", "deterministic"))
    parser.add_argument("--ollama-url")
    parser.add_argument("--model")
    parser.add_argument("--timeout-s", type=float, default=60.0)
    parser.add_argument("--reserve-mib", type=int, default=3072)
    parser.add_argument("--confirm-isolated", action="store_true")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    rows = load_dataset()
    digest = hashlib.sha256(DATA.read_bytes()).hexdigest()
    if args.mode == "validate":
        print(json.dumps({"dataset_count": len(rows), "dataset_sha256": digest, "live": "NOT EXECUTED"}))
        return 0
    if args.mode == "deterministic":
        if not args.out or args.model or args.ollama_url:
            parser.error("deterministic rehearsal requires --out and has no model or network dependency")
    elif not (args.out and args.model and args.ollama_url and args.confirm_isolated):
        parser.error("live modes require --out, --model, --ollama-url and --confirm-isolated")
    if args.out.exists():
        parser.error("report must be a new file")
    if not 1 <= args.timeout_s <= 300 or args.reserve_mib < 3072:
        parser.error("timeout 1–300 s; reserve at least 3072 MiB")
    ollama = None
    if args.mode != "deterministic":
        try:
            ollama = LocalOllama(args.ollama_url, args.model, args.timeout_s)
        except ValueError as exc:
            parser.error(str(exc))
    details = []
    incident = None
    model_digest = None
    commit = subprocess.run(  # noqa: S603 - fixed read-only command
        ["git", "rev-parse", "HEAD"], cwd=ROOT, check=False, capture_output=True, text=True,  # noqa: S607
    ).stdout.strip() or None
    try:
        if memory_available_mib() < args.reserve_mib:
            raise RuntimeError("memory reserve breached before start")
        if ollama is not None:
            model_digest = ollama.verify_model()
        if args.mode != "raw":
            # Missing adapter is a blocking dependency, not a passed case.
            from gateway.quality import gsp_hybrid  # noqa: F401
    except (OSError, ValueError, RuntimeError, ImportError) as exc:
        incident = f"startup:{type(exc).__name__}"
    errors_in_row = 0
    for row in rows:
        strategy = strategy_for(row, args.mode)
        result = {k: row[k] for k in ("id", "split", "category")}
        result |= {"strategy": strategy, "expected": row["expected"], "actual": None, "latency_s": None}
        if incident:
            result["status"] = "not_executed"
            details.append(result)
            continue
        try:
            if memory_available_mib() < args.reserve_mib:
                raise RuntimeError("memory reserve breached")
        except (OSError, RuntimeError) as exc:
            incident = f"resource:{type(exc).__name__}"
            result["status"] = "not_executed"
            details.append(result)
            continue
        started = time.monotonic()
        try:
            if args.mode == "raw":
                assert ollama is not None
                answer = ollama.answer(row)
            elif row["category"] == "extraction":
                answer, proof = extraction_answer(row)
                result["source_text_sha256"] = hashlib.sha256(row["text"].encode()).hexdigest()
                result["extraction_proof"] = proof
            else:
                answer, observed_strategy = hybrid_answer(row, ollama)
                if observed_strategy != strategy:
                    raise RuntimeError("unexpected execution strategy")
            result["actual"] = answer
            result["status"] = "pass" if score(row["expected"], answer) else "fail"
            errors_in_row = 0
        except (ValueError, KeyError, TypeError, RuntimeError, OSError, URLError, ImportError) as exc:
            result["status"] = "error"
            result["error_type"] = type(exc).__name__
            errors_in_row += 1
            if errors_in_row >= 3:
                incident = "three_consecutive_execution_errors"
        result["latency_s"] = round(time.monotonic() - started, 6)
        details.append(result)
        print(f"{row['id']} {strategy} {result['status']}", flush=True)

    report = {
        "mode": args.mode, "model": args.model, "model_digest": model_digest, "commit": commit,
        "created_utc": datetime.now(UTC).isoformat(), "dataset_sha256": digest, "synthetic": True,
        "historical_50_replay": "NOT EXECUTED: original fixture absent from repository",
        "scope": (
            "deterministic synthetic GSP adapter, no model, real SaaS or production"
            if args.mode == "deterministic"
            else "isolated model endpoint + synthetic GSP adapter, no real SaaS or production"
        ),
        "original_holdout_is_regression": True,
        "incident": incident, "summary": summarize(details, len(rows)), "details": details,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2, ensure_ascii=False)
        stream.write("\n")
    print(json.dumps(report["summary"]))
    return 0 if report["summary"]["verdict"] == "PASS" and not incident else 1


if __name__ == "__main__":
    sys.exit(main())
