"""Read-only research inventory. Never grants a licence or loads a model."""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

DATA = Path(__file__).resolve().parent / "data"
TARGETS = frozenset({"sus-Latn", "fuf-Latn", "emk-Latn", "kqs-Latn", "gkp-Latn", "tod-Latn"})
STATUSES = frozenset({"REVIEW_REQUIRED", "RESEARCH_RESTRICTED", "UNKNOWN_BLOCKED"})
TASKS = frozenset({"parallel_corpus", "asr_corpus", "untranscribed_audio_corpus",
                   "language_identification", "asr", "tts", "translate"})
_FIELDS = frozenset({"id", "task", "locales", "related_codes", "source", "declared_licence",
                     "status", "observations", "blockers"})
_HOSTS = frozenset({"huggingface.co", "www.openslr.org", "openslr.org"})


def _url(value: str) -> bool:
    if not isinstance(value, str):
        return False
    parsed = urlsplit(value)
    return parsed.scheme == "https" and parsed.netloc in _HOSTS and bool(parsed.path.strip("/"))


def load_inventory(path: Path = DATA / "candidate_evidence_phase2.json") -> list[dict]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if set(raw) != {"schema_version", "checked_on", "candidates"} or raw["schema_version"] != 1:
        raise ValueError("invalid_inventory")
    date.fromisoformat(raw["checked_on"])
    candidates = raw["candidates"]
    if not isinstance(candidates, list) or not candidates:
        raise ValueError("missing_candidates")
    seen: set[str] = set()
    for entry in candidates:
        if set(entry) - _FIELDS - {"upstream_sources"} or not _FIELDS <= set(entry):
            raise ValueError("invalid_fields")
        if not isinstance(entry["id"], str) or not entry["id"] or entry["id"] in seen:
            raise ValueError("invalid_candidate_id")
        seen.add(entry["id"])
        if entry["task"] not in TASKS or entry["status"] not in STATUSES:
            raise ValueError("invalid_task_or_status")
        if not isinstance(entry["locales"], list) or not set(entry["locales"]) <= TARGETS:
            raise ValueError("non_exact_locale")
        if not isinstance(entry["related_codes"], list):
            raise ValueError("invalid_related_codes")
        if not _url(entry["source"]) or not all(_url(url) for url in entry.get("upstream_sources", [])):
            raise ValueError("invalid_evidence_source")
        if not isinstance(entry["blockers"], list) or not entry["blockers"]:
            raise ValueError("missing_blockers")
        if any(not isinstance(value, str) or not value.strip() for value in entry["blockers"]):
            raise ValueError("invalid_blockers")
        if not all(isinstance(entry[k], str) and entry[k].strip() for k in ("declared_licence", "observations")):
            raise ValueError("missing_observation")
        if "-NC" in entry["declared_licence"] and entry["status"] != "RESEARCH_RESTRICTED":
            raise ValueError("noncommercial_licence")
    return candidates


def report(entries: list[dict]) -> dict:
    return {"status": "DISCOVERY_ONLY", "commercially_authorized": 0,
            "exact_locale_claims": {locale: sorted(e["id"] for e in entries if locale in e["locales"])
                                    for locale in sorted(TARGETS)},
            "candidates": len(entries)}


if __name__ == "__main__":
    print(json.dumps(report(load_inventory()), ensure_ascii=False))
