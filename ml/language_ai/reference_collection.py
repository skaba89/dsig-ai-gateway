"""Offline collection kit: source text is never counted as a translated reference."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"
LOCALES = ("sus-Latn", "fuf-Latn", "emk-Latn", "kqs-Latn", "gkp-Latn", "tod-Latn")


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def source_cases(path: Path) -> list[dict]:
    cases = _jsonl(path)
    ids = set()
    for row in cases:
        if set(row) != {"id", "topic", "text", "references"} or not row["text"].strip():
            raise ValueError("invalid_case")
        if row["id"] in ids:
            raise ValueError("duplicate_case")
        ids.add(row["id"])
    if not cases:
        raise ValueError("empty_corpus")
    return cases


def source_hash(source: str) -> str:
    return hashlib.sha256(source.encode("utf-8")).hexdigest()


def collection_slots(cases: list[dict]) -> list[dict]:
    return [{"id": case["id"], "topic": case["topic"], "source_fr": case["text"],
             "source_sha256": source_hash(case["text"]), "locale": locale,
             "translation": "", "author_id": "", "reviewer_id": "", "evidence": "",
             "rights_evidence": "", "variant": "", "required": [], "forbidden": [],
             "status": "UNVERIFIED_LANGUAGE"}
            for case in cases for locale in LOCALES]


def merge_reviewed(cases: list[dict], reviews: list[dict]) -> list[dict]:
    """Make a bench-compatible *candidate* corpus from explicitly reviewed private records.

    This validates structure only. Reviewer identity, rights and linguistic truth require
    independent human verification. Existing references are never overwritten.
    """
    expected = {(row["id"], row["locale"]): row for row in collection_slots(cases)}
    index = {row["id"]: {**row, "references": dict(row["references"])} for row in cases}
    seen: set[tuple[str, str]] = set()
    for row in reviews:
        key = row.get("id"), row.get("locale")
        if key not in expected or key in seen:
            raise ValueError("unknown_or_duplicate_slot")
        seen.add(key)
        slot = expected[key]
        if set(row) != set(slot) or any(row[k] != slot[k] for k in
                ("topic", "source_fr", "source_sha256")):
            raise ValueError("source_mismatch")
        if row["status"] != "HUMAN_REVIEWED":
            raise ValueError("unreviewed_slot")
        fields = ("translation", "author_id", "reviewer_id", "evidence", "rights_evidence", "variant")
        if not all(isinstance(row[k], str) and row[k].strip() for k in fields):
            raise ValueError("missing_review_evidence")
        if row["author_id"].strip().casefold() == row["reviewer_id"].strip().casefold():
            raise ValueError("reviews_not_independent")
        if row["translation"].strip().casefold() == row["source_fr"].strip().casefold():
            raise ValueError("source_copy")
        for field in ("required", "forbidden"):
            if not isinstance(row[field], list) or not all(isinstance(v, str) and v.strip() for v in row[field]):
                raise ValueError("invalid_critical_terms")
        if set(row["required"]) & set(row["forbidden"]):
            raise ValueError("contradictory_critical_terms")
        if row["locale"] in index[row["id"]]["references"]:
            raise ValueError("existing_reference")
        index[row["id"]]["references"][row["locale"]] = {
            "text": row["translation"], "required": row["required"], "forbidden": row["forbidden"],
            "approved_by": row["reviewer_id"],
        }
    return list(index.values())


def glossary_slots(path: Path = DATA / "road_glossary_fr.json") -> list[dict]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if set(raw) != {"schema_version", "scope", "concepts"} or raw["schema_version"] != 1 or raw["scope"] != "training_only":
        raise ValueError("invalid_glossary")
    ids = {c["id"] for c in raw["concepts"]}
    if len(ids) != len(raw["concepts"]):
        raise ValueError("duplicate_concept")
    slots = []
    for concept in raw["concepts"]:
        if concept["contrast"] is not None and concept["contrast"] not in ids:
            raise ValueError("unknown_contrast")
        for locale in LOCALES:
            slots.append({**concept, "locale": locale, "term": "", "status": "UNVERIFIED_LANGUAGE"})
    return slots


def _write(path: Path, rows: list[dict]) -> None:
    # Never overwrite a review or corpus.
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("slots", "glossary", "reviewed-candidate"))
    parser.add_argument("--corpus", type=Path, default=DATA / "corpus_fr.jsonl")
    parser.add_argument("--reviews", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if args.command == "glossary":
        rows = glossary_slots()
    else:
        cases = source_cases(args.corpus)
        if args.command == "slots":
            rows = collection_slots(cases)
        else:
            if args.reviews is None:
                parser.error("--reviews required for reviewed-candidate")
            rows = merge_reviewed(cases, _jsonl(args.reviews))
    _write(args.out, rows)
    print(json.dumps({"rows": len(rows), "qualified_languages": 0, "scope": "collection_only"}))


if __name__ == "__main__":
    main()
