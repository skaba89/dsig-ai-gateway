#!/usr/bin/env python3
"""Mesure client du Gateway DSIG de **recette isolée**, sans données métiers.

Lancer via le tunnel SSH existant vers la recette (jamais exposer Ollama).
DSIG_BENCHMARK_KEYS est un tableau JSON de clés temporaires de scope chat,
une par utilisateur virtuel. Ne jamais transmettre de clé en argument CLI.
La phase cold/warm est une déclaration de l'opérateur, PAS une mesure de
résidence : relever `ollama ps` avant chaque vague. Pour une phase cold,
une seule vague est autorisée : ses requêtes en file peuvent finir à chaud.
Ne pas décharger, redémarrer ou réchauffer un modèle depuis ce script.

Comparer le même modèle, le même scénario, la même concurrence et le même
nombre de répétitions avec --protocol legacy puis --protocol sse.
Exécuter séparément --cancel-after-first-token et un timeout court en recette;
le client ne peut pas prouver à lui seul la libération du slot côté serveur.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import re
import time
import uuid
from collections import Counter
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import httpx

CASES = {
    "short": ("Réponds en français, en une phrase : à quoi sert un emploi du temps scolaire ?", 48),
    "long": ("En français, décris en dix points les bonnes pratiques génériques de classement "
             "des documents d'un établissement scolaire fictif. N'utilise pas de données réelles.", 256),
}
MODEL_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9./:_-]{0,63}\Z")
MAX_EVENT_CHARS = 100_000


def evidence_id(value: str) -> str:
    try:
        return str(uuid.UUID(value))
    except ValueError:
        raise argparse.ArgumentTypeError("run-id UUID requis") from None


class ProtocolError(Exception):
    """The response violated the expected HTTP or SSE contract."""


def loopback_target(value: str) -> str:
    """Require an explicit local tunnel target and reject userinfo/paths/URLs to the internet."""
    try:
        u = urlsplit(value)
        if (u.scheme != "http" or u.hostname not in {"127.0.0.1", "::1"} or not u.port
                or u.username is not None or u.password is not None
                or u.path not in {"", "/"} or u.query or u.fragment):
            raise ValueError
    except ValueError:
        raise argparse.ArgumentTypeError("URL HTTP loopback avec port explicite requise") from None
    return f"http://{u.netloc}"


async def sse_events(lines: AsyncIterator[str]) -> AsyncIterator[tuple[str, dict]]:
    """Minimal SSE parser incl. multi-line JSON, comments, LF/CRLF via httpx."""
    kind = "message"
    data: list[str] = []
    size = 0
    async for line in lines:
        if not line:
            if data:
                try:
                    payload = json.loads("\n".join(data))
                except ValueError:
                    raise ProtocolError from None
                if not isinstance(payload, dict):
                    raise ProtocolError
                yield kind, payload
            kind, data, size = "message", [], 0
        elif line.startswith(":"):
            continue
        else:
            field, _, value = line.partition(":")
            value = value.removeprefix(" ")
            if field == "event":
                kind = value
            elif field == "data":
                size += len(value)
                if size > MAX_EVENT_CHARS:
                    raise ProtocolError
                data.append(value)
    if data:
        raise ProtocolError  # a truncated frame is never a successful response


def number_or_none(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None


def usage_fields(payload: dict) -> dict:
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        raise ProtocolError
    model = payload.get("model")
    if not isinstance(model, str) or not MODEL_NAME.fullmatch(model):
        raise ProtocolError
    return {"model": model, "completion_tokens": number_or_none(usage.get("completion_tokens")),
            "prompt_tokens": number_or_none(usage.get("prompt_tokens")),
            "gateway_duration_ms": number_or_none(usage.get("duration_ms"))}


async def measure_one(client: httpx.AsyncClient, *, base: str, protocol: str, key: str,
                      case: str, model: str | None, timeout: float, cancel: bool = False) -> dict:
    prompt, max_tokens = CASES[case]
    body = {"prompt": prompt, "max_tokens": max_tokens}
    if model is not None:
        body["model"] = model
    path = "/v1/chat/stream" if protocol == "sse" else "/v1/chat"
    result: dict = {"case": case, "outcome": "protocol_error", "http_status": None,
                    "ttft_s": None, "delta_events": 0, "last_delta_s": None,
                    "completion_tokens": None, "effective_tokens_s": None}
    start = time.monotonic()
    try:
        async with asyncio.timeout(timeout):
            async with client.stream("POST", base + path, json=body,
                                     headers={"Authorization": f"Bearer {key}",
                                              "Accept": "text/event-stream" if protocol == "sse" else
                                              "application/json"}) as response:
                result["http_status"] = response.status_code
                result["headers_s"] = time.monotonic() - start
                if response.status_code != 200:
                    result["outcome"] = "http_error"
                elif protocol == "legacy":
                    await response.aread()
                    payload = response.json()
                    if (not isinstance(payload, dict) or not isinstance(payload.get("text"), str)
                            or not payload["text"].strip()):
                        raise ProtocolError
                    result.update(usage_fields(payload))
                    result["outcome"] = "ok"
                elif response.headers.get("content-type", "").split(";", 1)[0].strip() != "text/event-stream":
                    raise ProtocolError
                else:
                    async for event, payload in sse_events(response.aiter_lines()):
                        if event == "delta":
                            delta = payload.get("text")
                            if not isinstance(delta, str):
                                raise ProtocolError
                            if delta:
                                elapsed = time.monotonic() - start
                                if result["ttft_s"] is None:
                                    result["ttft_s"] = elapsed
                                result["last_delta_s"] = elapsed
                                result["delta_events"] += 1
                                if cancel:
                                    result["outcome"] = "client_cancelled"
                                    break  # exiting response context closes network stream
                        elif event == "done":
                            if result["ttft_s"] is None:
                                raise ProtocolError
                            result.update(usage_fields(payload))
                            result["outcome"] = "ok"
                            break
                        elif event == "error":
                            # Never retain arbitrary error text, IDs, prompts, or token content.
                            result["outcome"] = "sse_error"
                            break
                        else:
                            raise ProtocolError
    except (TimeoutError, httpx.TimeoutException):
        result["outcome"] = "client_timeout"
    except httpx.HTTPError:
        result["outcome"] = "transport_error"
    except (ProtocolError, ValueError, UnicodeError):
        result["outcome"] = "protocol_error"
    result["latency_s"] = time.monotonic() - start
    tokens = result["completion_tokens"]
    if result["outcome"] == "ok" and tokens is not None:
        result["effective_tokens_s"] = tokens / max(result["latency_s"], 1e-9)
    return result


def quantiles(values: Sequence[float]) -> dict:
    """Nearest rank percentile; report n to avoid overclaiming small samples."""
    ordered = sorted(values)
    if not ordered:
        return {"n": 0, "p50": None, "p95": None}
    return {"n": len(ordered), "p50": ordered[math.ceil(0.50 * len(ordered)) - 1],
            "p95": ordered[math.ceil(0.95 * len(ordered)) - 1]}


def summarize(rows: list[dict]) -> list[dict]:
    groups: dict[tuple[str, int], list[dict]] = {}
    for row in rows:
        groups.setdefault((row["case"], row["concurrency"]), []).append(row)
    results = []
    for (case, concurrency), group in groups.items():
        success = [r for r in group if r["outcome"] == "ok"]
        results.append({"case": case, "concurrency": concurrency, "attempts": len(group),
                        "outcomes": dict(Counter(r["outcome"] for r in group)),
                        "http_statuses": dict(Counter(str(r["http_status"]) for r in group)),
                        "latency_s": quantiles([r["latency_s"] for r in success]),
                        "ttft_s": quantiles([r["ttft_s"] for r in group if r["ttft_s"] is not None]),
                        "effective_tokens_s": quantiles([r["effective_tokens_s"] for r in success
                                                         if r["effective_tokens_s"] is not None])})
    return results


async def run(args: argparse.Namespace, keys: list[str]) -> dict:
    started_utc = datetime.now(UTC).isoformat()
    rows = []
    cases = list(CASES) if args.case == "all" else [args.case]
    waves = [(case, concurrency, rep) for case in cases for concurrency in args.concurrency
             for rep in range(1, args.repeat + 1)]
    async with httpx.AsyncClient(timeout=args.timeout, trust_env=False, follow_redirects=False) as client:
        for idx, (case, concurrency, rep) in enumerate(waves):
            if idx:
                await asyncio.sleep(args.pause)
            batch = await asyncio.gather(*(measure_one(client, base=args.target, protocol=args.protocol,
                                                       key=keys[i], case=case, model=args.model,
                                                       timeout=args.timeout,
                                                       cancel=args.cancel_after_first_token)
                                           for i in range(concurrency)))
            for i, row in enumerate(batch):
                rows.append({**row, "concurrency": concurrency, "repeat": rep, "virtual_user": i + 1})
    expected = "client_cancelled" if args.cancel_after_first_token else "ok"
    return {"schema": "dsig_performance_benchmark_v1", "timestamp_utc": datetime.now(UTC).isoformat(),
            "run_id": args.run_id, "started_utc": started_utc,
            "execution": "isolated_demo_operator_attested", "protocol": args.protocol,
            "residency_declared": args.phase, "residency_verified": False,
            "model_requested": args.model, "timeout_s": args.timeout, "pause_s": args.pause,
            "scenario": "cancel" if args.cancel_after_first_token else "measure",
            "summary": summarize(rows), "samples": rows,
            "missing_server_metrics": ["queue_wait", "model_load", "generation_tokens_per_second",
                                       "server_cpu", "server_memory"],
            "verdict": "SAMPLES_OK" if rows and all(r["outcome"] == expected for r in rows) else "ERRORS",
            "production_qualified": False}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--target", required=True, type=loopback_target)
    ap.add_argument("--confirm-demo", required=True, choices=["ISOLATED_SYNTHETIC_DEMO"],
                    help="confirme que le port pointe sur une recette isolée et des clés temporaires")
    ap.add_argument("--run-id", type=evidence_id, default=str(uuid.uuid4()),
                    help="UUID partagé avec le rapport runtime côté Contabo")
    ap.add_argument("--phase", required=True, choices=["cold", "warm"])
    ap.add_argument("--protocol", required=True, choices=["legacy", "sse"])
    ap.add_argument("--case", choices=["short", "long", "all"], default="all")
    ap.add_argument("--concurrency", type=int, nargs="+", default=[1, 2, 5], choices=[1, 2, 5])
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--timeout", type=float, default=120)
    ap.add_argument("--pause", type=float, default=10)
    ap.add_argument("--model")
    ap.add_argument("--cancel-after-first-token", action="store_true")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    if not 1 <= a.repeat <= 20 or not 0 < a.timeout <= 300 or not 0 <= a.pause <= 600:
        ap.error("répétitions, timeout ou pause hors limites")
    if len(set(a.concurrency)) != len(a.concurrency):
        ap.error("concurrences dupliquées")
    if a.phase == "cold" and (len(a.concurrency) != 1 or a.repeat != 1 or a.case == "all"):
        ap.error("cold : une seule vague, un seul cas et --repeat 1")
    if a.cancel_after_first_token and a.protocol != "sse":
        ap.error("annulation après le premier delta : protocole sse requis")
    if a.model is not None and not MODEL_NAME.fullmatch(a.model):
        ap.error("nom de modèle invalide")
    try:
        keys = json.loads(os.environ.get("DSIG_BENCHMARK_KEYS", "[]"))
        if (not isinstance(keys, list) or not all(isinstance(k, str) and k and k.isascii()
                                                  and not any(c.isspace() for c in k) for k in keys)
                or len(set(keys)) != len(keys) or len(keys) < max(a.concurrency)):
            raise ValueError
    except ValueError:
        ap.error("DSIG_BENCHMARK_KEYS : tableau JSON de clés temporaires distinctes requis")
    # Do not silently overwrite prior evidence; reserve the output before network work.
    try:
        with a.out.open("x", encoding="utf-8") as out:
            report = asyncio.run(run(a, keys))
            json.dump(report, out, ensure_ascii=False, indent=2)
            out.write("\n")
    except FileExistsError:
        ap.error("rapport existant : utiliser un nouveau fichier")
    print(report["verdict"])
    return 0 if report["verdict"] == "SAMPLES_OK" else 1


if __name__ == "__main__":
    raise SystemExit(main())
