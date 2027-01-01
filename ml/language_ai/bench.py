"""Banc d'essai reproductible (L05a), lance par ``python -m language_ai.bench``.

Execution sequentielle, un cas a la fois, sans telechargement ni acces reseau. Chaque
resultat est ajoute en JSONL puis synchronise : une coupure perd au plus le cas en cours
et la reprise saute les cas deja mesures.

V1 ne fournit que le moteur ``fixture``, qui recopie sa source. Il prouve le banc, jamais
un modele : le rapport rend alors toujours le verdict ``NOT_RUN``.

Codes de sortie : 0 termine, 1 echec technique, 2 usage, 3 bloque, 130 interrompu.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import signal
import sys
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from .metrics import NORMALISATION, chrf, critical_errors
from .registry import DATA, GateRefused, Registry, Stage

CORPUS = DATA / "corpus_fr.jsonl"
EXIT_OK, EXIT_FAIL, EXIT_BLOCKED, EXIT_INTERRUPTED = 0, 1, 3, 130
RESERVE_MIB = 1024  # memoire laissee au poste


class Outcome(StrEnum):
    NOT_RUN = "NOT_RUN"
    BLOCKED_LICENSE = "BLOCKED_LICENSE"
    BLOCKED_RESOURCE = "BLOCKED_RESOURCE"
    UNSUPPORTED_LOCALE = "UNSUPPORTED_LOCALE"
    FAIL_TECHNICAL = "FAIL_TECHNICAL"
    TECHNICAL_PASS = "TECHNICAL_PASS"  # noqa: S105 # nosec B105
    LANGUAGE_REVIEW_REQUIRED = "LANGUAGE_REVIEW_REQUIRED"
    LANGUAGE_PASS = "LANGUAGE_PASS"  # noqa: S105 # nosec B105
    RELEASE_APPROVED = "RELEASE_APPROVED"


@dataclass(frozen=True)
class Engine:
    name: str
    revision: str
    evidence: str  # "fixture" ou "model"
    run: Callable[[str, str, float], str]  # (texte, locale, delai) -> texte


FIXTURE = Engine("fixture", "1", "fixture", lambda text, _locale, _timeout: text)


def load_corpus(path: Path) -> tuple[list[dict], str]:
    raw = path.read_bytes()
    cases = [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]
    seen = set()
    for case in cases:
        if set(case) != {"id", "topic", "text", "references"} or not case["text"].strip():
            raise ValueError("invalid_case")
        if case["id"] in seen:
            raise ValueError("duplicate_case")
        seen.add(case["id"])
        for reference in case["references"].values():
            fields = {"text", "required", "forbidden", "approved_by"}
            if set(reference) != fields or not reference["approved_by"]:
                raise ValueError("unapproved_reference")
    if not cases:
        raise ValueError("empty_corpus")
    return cases, hashlib.sha256(raw).hexdigest()


def available_mib() -> int | None:
    """Memoire disponible ; ``None`` si le systeme ne la donne pas."""
    try:
        for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
    except OSError:
        pass
    if sys.platform == "win32":
        import ctypes

        class Memory(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                (name, ctypes.c_ulonglong) for name in ("total", "free", "a", "b", "c", "d", "e")]

        memory = Memory(length=ctypes.sizeof(Memory))
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory)):
            return memory.free // 2**20
    return None


def preflight(out: Path, memory_mib: int, disk_mib: int) -> list[str]:
    """Motifs de blocage. Une mesure impossible bloque : on ne suppose pas la marge."""
    free = available_mib()
    parent = next(p for p in (out, *out.parents) if p.exists())
    reasons = []
    if free is None:
        reasons.append("memory_unknown")
    elif free < memory_mib + RESERVE_MIB:
        reasons.append("memory_low")
    if shutil.disk_usage(parent).free // 2**20 < disk_mib:
        reasons.append("disk_low")
    return reasons


def _done(path: Path) -> set[str]:
    """Cles deja mesurees. Une derniere ligne tronquee par une coupure est retiree."""
    if not path.exists():
        return set()
    raw = path.read_bytes()
    complete = raw[:raw.rfind(b"\n") + 1]
    if complete != raw:
        temporary = path.with_suffix(".tmp")
        temporary.write_bytes(complete)
        os.replace(temporary, path)
    return {json.loads(line)["key"] for line in complete.decode("utf-8").splitlines()}


def measure(engine: Engine, case: dict, locale: str, timeout_s: float) -> dict:
    """Un cas. Le texte produit n'est pas conserve, seulement son empreinte et ses mesures."""
    row: dict = {"errors": [], "chrf": None, "reference": "UNVERIFIED_LANGUAGE"}
    start = time.perf_counter()
    try:
        output = engine.run(case["text"], locale, timeout_s)
    except Exception as exc:  # noqa: BLE001 - un moteur defaillant ne doit pas arreter le lot
        output, row["errors"] = "", [f"engine_error:{type(exc).__name__}"]
    row["seconds"] = round(time.perf_counter() - start, 6)
    if not row["errors"] and row["seconds"] > timeout_s:
        row["errors"] = ["timeout"]
    if not row["errors"]:
        reference = case["references"].get(locale)
        row["errors"] = critical_errors(case["text"], output, *(
            (reference["required"], reference["forbidden"]) if reference else ([], [])))
        row["output_sha256"] = hashlib.sha256(output.encode()).hexdigest()
        if reference:
            row["reference"], row["chrf"] = "APPROVED", round(chrf(reference["text"], output), 2)
    row["status"] = (Outcome.FAIL_TECHNICAL if row["errors"] else Outcome.TECHNICAL_PASS).value
    return row


def run(engine: Engine, cases: list[dict], corpus_sha: str, locale: str, out: Path, *, repeats: int = 3,
        timeout_s: float = 60, budget_s: float = 1800, stop: Callable[[], bool] = lambda: False) -> str:
    """Retourne ``complete``, ``budget_exhausted`` ou ``interrupted``."""
    out.parent.mkdir(parents=True, exist_ok=True)
    done = _done(out)
    deadline = time.monotonic() + budget_s
    with out.open("a", encoding="utf-8", newline="\n") as stream:
        for repeat in range(repeats):
            for case in cases:
                identity = [engine.name, engine.revision, corpus_sha, locale, case["id"], repeat]
                key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
                if key in done:
                    continue
                if stop():
                    return "interrupted"
                if time.monotonic() >= deadline:
                    return "budget_exhausted"
                row = {"key": key, "engine": engine.name, "revision": engine.revision,
                       "evidence": engine.evidence, "corpus_sha256": corpus_sha, "locale": locale,
                       "case": case["id"], "topic": case["topic"], "repeat": repeat,
                       "normalisation": NORMALISATION, **measure(engine, case, locale, timeout_s)}
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
    return "complete"


def _percentile(values: list[float], rank: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(rank * (len(ordered) - 1)))]


def report(path: Path, expected: int) -> dict:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    if not rows:
        return {"verdict": Outcome.NOT_RUN.value, "reasons": ["no_result"]}
    if len({(r["engine"], r["revision"], r["corpus_sha256"], r["locale"]) for r in rows}) != 1:
        raise ValueError("mixed_results")
    failures = sum(r["status"] == Outcome.FAIL_TECHNICAL for r in rows)
    reasons = []
    if any(r["evidence"] != "model" for r in rows):
        # Un moteur fictif ne mesure aucun modele, quel que soit son score.
        verdict, reasons = Outcome.NOT_RUN, ["fixture_only"]
    elif len(rows) < expected:
        verdict, reasons = Outcome.NOT_RUN, ["incomplete"]
    elif failures:
        # Une erreur critique bloque ; un bon score moyen ne compense pas.
        verdict, reasons = Outcome.FAIL_TECHNICAL, ["critical_or_technical_errors"]
    else:
        # LANGUAGE_PASS et RELEASE_APPROVED exigent des personnes : jamais attribues ici.
        verdict = Outcome.LANGUAGE_REVIEW_REQUIRED
        if any(r["reference"] != "APPROVED" for r in rows):
            reasons = ["reference_missing"]
    seconds = [r["seconds"] for r in rows]
    scores = [r["chrf"] for r in rows if r["chrf"] is not None]
    return {"verdict": verdict.value, "reasons": reasons, "engine": rows[0]["engine"],
            "locale": rows[0]["locale"], "corpus_sha256": rows[0]["corpus_sha256"],
            "measured": len(rows), "expected": expected, "failures": failures,
            "errors": dict(Counter(e for r in rows for e in r["errors"])),
            "p50_s": _percentile(seconds, 0.5), "p95_s": _percentile(seconds, 0.95),
            "chrf_mean": round(sum(scores) / len(scores), 2) if scores else None}


def _print(document: dict) -> None:
    print(json.dumps(document, ensure_ascii=False))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="language_ai.bench", description="Banc d'essai local, sans reseau.")
    parser.add_argument("command", choices=("preflight", "run", "report"))
    parser.add_argument("--model", default="fixture", help="fixture ou identifiant du registre")
    parser.add_argument("--locale", default="sus-Latn")
    parser.add_argument("--corpus", type=Path, default=CORPUS)
    parser.add_argument("--out", type=Path, default=Path("reports/language-ai/bench.jsonl"))
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--timeout", type=float, default=60)
    parser.add_argument("--budget", type=float, default=1800)
    parser.add_argument("--memory-mib", type=int, default=256)
    parser.add_argument("--disk-mib", type=int, default=100)
    args = parser.parse_args(argv)
    if args.repeats < 1 or args.timeout <= 0 or args.budget <= 0:
        parser.error("repeats, timeout et budget doivent etre positifs")
    registry = Registry.load()
    if args.locale not in registry.locales:
        _print({"status": Outcome.UNSUPPORTED_LOCALE.value})
        return EXIT_BLOCKED
    cases, corpus_sha = load_corpus(args.corpus)
    if args.command == "report":
        if not args.out.exists():
            _print({"verdict": Outcome.NOT_RUN.value, "reasons": ["no_result"]})
            return EXIT_BLOCKED
        result = report(args.out, len(cases) * args.repeats)
        _print(result)
        return EXIT_FAIL if result["failures"] else EXIT_OK
    if args.model != "fixture":
        try:
            registry.require(args.model, Stage.RUN, args.locale)
        except GateRefused as refused:
            _print({"status": Outcome.BLOCKED_LICENSE.value, "reasons": refused.reasons})
            return EXIT_BLOCKED
        _print({"status": Outcome.NOT_RUN.value, "reasons": ["no_engine_adapter"]})
        return EXIT_BLOCKED
    reasons = preflight(args.out, args.memory_mib, args.disk_mib)
    if reasons:
        _print({"status": Outcome.BLOCKED_RESOURCE.value, "reasons": reasons})
        return EXIT_BLOCKED
    if args.command == "preflight":
        _print({"status": "READY", "available_mib": available_mib(), "corpus_sha256": corpus_sha})
        return EXIT_OK
    stopped: list[int] = []
    previous = signal.signal(signal.SIGINT, lambda number, _frame: stopped.append(number))
    try:
        state = run(FIXTURE, cases, corpus_sha, args.locale, args.out, repeats=args.repeats,
                    timeout_s=args.timeout, budget_s=args.budget, stop=lambda: bool(stopped))
    finally:
        signal.signal(signal.SIGINT, previous)
    _print({"status": state, "out": str(args.out)})
    return {"complete": EXIT_OK, "interrupted": EXIT_INTERRUPTED}.get(state, EXIT_BLOCKED)


if __name__ == "__main__":
    sys.exit(main())
