"""Offline review of synthetic generations. No text or reviewer identifiers in output.

Run python scripts/qualification/v76_languages.py < reviews.json
Input contains model, cases (language -> list of expected ids) and reviews.
Each review contains language, id, reviewer and passed (boolean).
"""

import json
import sys

LANGUAGES = ("fr", "en", "soussou", "malinké", "pular")
MODELS = ("qwen3:0.6b", "qwen3:1.7b", "qwen3:4b", "qwen3:8b", "gsp-qwen3:1.7b")


def evaluate(model, cases, reviews):
    if model not in MODELS or set(cases) != set(LANGUAGES):
        raise ValueError("invalid scope")
    votes = {}
    for language, ids in cases.items():
        if not isinstance(ids, list) or not ids or any(not isinstance(i, str) or not i.strip() for i in ids):
            raise ValueError("invalid manifest")
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate case")
        for identifier in ids:
            votes[language, identifier] = {}
    for row in reviews:
        key = row["language"], row["id"]
        reviewer = row["reviewer"].strip().casefold()
        if key not in votes or not reviewer or type(row["passed"]) is not bool:
            raise ValueError("invalid review")
        if reviewer in votes[key] or len(votes[key]) >= 2:
            raise ValueError("expected two independent votes")
        votes[key][reviewer] = row["passed"]
    report = {}
    for language, ids in cases.items():
        pairs = [votes[language, i] for i in ids if len(votes[language, i]) == 2]
        accepted = sum(all(pair.values()) for pair in pairs)
        report[language] = {
            "expected": len(ids),
            "unreviewed_or_partial": len(ids) - len(pairs),
            "disputed": sum(len(set(pair.values())) > 1 for pair in pairs),
            "accepted": accepted,
            "acceptance_all_cases": accepted / len(ids) if pairs else None,
        }
    return {"model": model, "languages": report}


if __name__ == "__main__":
    print(json.dumps(evaluate(**json.load(sys.stdin)), ensure_ascii=False))
