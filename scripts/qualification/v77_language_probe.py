"""Offline capture for human review, never a language support verdict.

Only pass the isolated v7_multimodel.Api from an identity-verified worker.
This module constructs no client. The caller must attest that its private
manifest contains reviewed synthetic cases only. Never log the responses.
"""
from __future__ import annotations

import json
import re
import time
from http.client import HTTPException

from v7_model_store import MODEL_LIMITS_GIB

PROFILE = "dsig-guinee:v0"
LOCAL = frozenset({"sus", "emk", "fuf"})
LANGUAGES = LOCAL | {"fr", "en"}
LIMIT = 64 * 1024
CASES = tuple(
    {"id": f"smoke-{code}", "language": code,
     "prompt": f"Traduis en {name} uniquement : La réunion commence à neuf heures."}
    for code, name in (("fr", "français"), ("en", "anglais"), ("sus", "soussou"),
                       ("emk", "malinké de Kankan"), ("fuf", "pular de Guinée"))
)


def _valid_text(text):
    return (isinstance(text, str) and bool(text.strip()) and len(text.encode()) <= 1024
            and all(c.isprintable() or c in "\n\t" for c in text))


def _validate(case):
    if (not isinstance(case, dict) or set(case) != {"id", "language", "prompt"}
            or not isinstance(case["id"], str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", case["id"])
            or case["language"] not in LANGUAGES or not _valid_text(case["prompt"])):
        raise ValueError("invalid_synthetic_case")


def synthetic_cases(rows):
    """Project reviewed private CSV rows to held-out inputs, excluding all gold data."""
    cases = []
    seen = set()
    for row in rows:
        if row["split"] == "calibration":
            continue
        if row["split"] != "heldout" or row["case_id"] in seen:
            raise ValueError("invalid_heldout_manifest")
        case = {"id": row["case_id"], "language": row["language"], "prompt": row["source_text"]}
        _validate(case)
        seen.add(case["id"])
        cases.append(case)
    if not cases:
        raise ValueError("empty_heldout_manifest")
    return tuple(cases)


def translation_cases(rows):
    """Build a separate fr-to-local translation manifest without elicited references."""
    cases = []
    seen = set()
    for row in rows:
        if row["split"] == "calibration" or row["language"] in {"en", "fr"}:
            continue
        if (row["split"] != "heldout" or row["case_id"] in seen or row["language"] not in LOCAL
                or not _valid_text(row["scenario_fr"])):
            raise ValueError("invalid_translation_manifest")
        pair = {"source": "fr", "cible": row["language"], "texte": row["scenario_fr"]}
        case = {"id": row["case_id"], "language": row["language"],
                "prompt": json.dumps(pair, ensure_ascii=False, separators=(",", ":"))}
        _validate(case)
        seen.add(case["id"])
        cases.append(case)
    if not cases:
        raise ValueError("empty_translation_manifest")
    return tuple(cases)


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("duplicate_field")
    return data


def _reject_constant(_):
    raise ValueError("nonfinite")


def _decode(raw):
    return json.loads(raw, object_pairs_hook=_unique, parse_constant=_reject_constant)


def _profile(prompt, target):
    pair = _decode(prompt)
    if (not isinstance(pair, dict) or set(pair) != {"source", "cible", "texte"}
            or pair["cible"] != target or not _valid_text(pair["texte"])
            or not ((pair["source"] == "fr" and target in LOCAL)
                    or (pair["source"] in LOCAL and target == "fr"))):
        raise ValueError("unsupported_profile_direction")


def probe(api, model, case, *, manifest=CASES):
    """Capture one sample. Supply a separate translation manifest for PROFILE."""
    _validate(case)
    if case not in manifest:
        raise ValueError("case_outside_synthetic_manifest")
    if model == PROFILE:
        _profile(case["prompt"], case["language"])
    elif model not in MODEL_LIMITS_GIB:
        raise ValueError("unsupported_generation_model")
    result = {"id": case["id"], "language": case["language"], "model": model,
              "answer": "", "status": "FAILED"}
    body = {"model": model, "prompt": case["prompt"], "stream": False, "think": False,
            "keep_alive": "2m", "options": {"seed": 42, "temperature": 0, "num_ctx": 2048,
                                           "num_thread": 2, "num_predict": 192}}
    start = time.monotonic()
    try:
        with api.request("/api/generate", body) as response:
            raw = response.read(LIMIT + 1)
            if len(raw) > LIMIT:
                raise ValueError("oversize")
        data = _decode(raw.decode("utf-8"))
        if (isinstance(data, dict) and "error" not in data and data.get("model") == model
                and data.get("done") is True and data.get("done_reason") == "stop"
                and _valid_text(data.get("response")) and time.monotonic() - start <= 180):
            result.update(answer=data["response"], status="REVIEW_REQUIRED")
    except (OSError, HTTPException, ValueError, RecursionError):
        return {**result, "latency_s": time.monotonic() - start}
    return {**result, "latency_s": time.monotonic() - start}
