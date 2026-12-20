"""Offline review of synthetic generations. No text or reviewer identifiers in output.

Run python scripts/qualification/v76_languages.py < reviews.json
Input contains model, cases (language -> list of expected ids) and reviews.
Only dsig-guinee:v0 uses the restricted three-language manifest.
Each review contains language, id, reviewer and passed (boolean).
Use stable pseudonymous reviewer IDs (ASCII letters, digits, dot, underscore,
hyphen, 1-64 characters, first character alphanumeric, case-insensitive).
The issuer must verify one ID per person. This script checks distinct IDs only.
"""

import json
import re
import sys

LANGUAGES = ("fr", "en", "soussou", "malinké", "pular")
CANDIDATE = "dsig-guinee:v0"
CANDIDATE_LANGUAGES = ("soussou", "malinké", "pular")
MODELS = ("qwen3:0.6b", "qwen3:1.7b", "qwen3:4b", "qwen3:8b", "gsp-qwen3:1.7b")


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key] = value
    return result


def evaluate(model, cases, reviews):
    if model == CANDIDATE:
        required = CANDIDATE_LANGUAGES
    elif model in MODELS:
        required = LANGUAGES
    else:
        raise ValueError("invalid model")
    if not isinstance(cases, dict) or set(cases) != set(required):
        raise ValueError("invalid scope")
    if not isinstance(reviews, list):
        raise ValueError("invalid review list")
    votes = {}
    for language, ids in cases.items():
        if not isinstance(ids, list) or not ids or any(
            not isinstance(i, str) or not i.strip() or i.strip() != i or not i.isprintable() for i in ids
        ):
            raise ValueError("invalid manifest")
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate case")
        for identifier in ids:
            votes[language, identifier] = {}
    for row in reviews:
        if not isinstance(row, dict) or set(row) != {"language", "id", "reviewer", "passed"}:
            raise ValueError("invalid review fields")
        if not all(isinstance(row[k], str) for k in ("language", "id", "reviewer")):
            raise ValueError("invalid review identifiers")
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}", row["reviewer"]):
            raise ValueError("invalid reviewer ID")
        key = row["language"], row["id"]
        reviewer = row["reviewer"].casefold()
        if key not in votes or type(row["passed"]) is not bool:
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
    try:
        payload = json.load(sys.stdin, object_pairs_hook=_unique_object)
        if not isinstance(payload, dict) or set(payload) != {"model", "cases", "reviews"}:
            raise ValueError("invalid input fields")
        print(json.dumps(evaluate(**payload), ensure_ascii=False))
    except (ValueError, RecursionError):
        sys.exit("invalid review input")
