"""Rejouer les jobs GitHub figés sans enregistrer le contenu de leurs journaux."""
import argparse
import hashlib
import importlib.util
import json
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
CASES = HERE / "corpus" / "ci_20261220.json"
ENGINE = HERE.parent / "dev-accelerator" / "engine.py"
LABELS = {"success", "test", "lint"}


def normalize(data):
    return data.decode("utf-8-sig").replace("\r\n", "\n").rstrip("\n")


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def validate(rows, old_jobs):
    if Counter(row["expected"] for row in rows) != Counter(success=6, lint=4, test=2):
        raise ValueError("incomplete")
    jobs = set(old_jobs)
    runs = set()
    hashes = set()
    for row in rows:
        if any(type(row[key]) is not int or row[key] <= 0 for key in ("run", "job")):
            raise ValueError("id")
        if row["job"] in jobs or row["run"] in runs or row["sha256"] in hashes:
            raise ValueError("duplicate")
        if row["expected"] not in LABELS or not re.fullmatch("[a-f0-9]{64}", row["sha256"]):
            raise ValueError("metadata")
        jobs.add(row["job"])
        runs.add(row["run"])
        hashes.add(row["sha256"])


def read_job(job, folder):
    return (folder / f"{job}.log").read_bytes()


def evaluate(rows, read, diagnose):
    results = []
    for row in rows:
        text = normalize(read(row["job"]))
        if not text.strip() or digest(text) != row["sha256"]:
            raise ValueError("journal absent ou modifié")
        result = diagnose(text.splitlines())
        got = result["cause"] if result["failed"] else "success"
        if got not in LABELS | {"reseau", "securite", "seuil", "autre"}:
            raise ValueError("catégorie inconnue")
        if result["failed"] and got == "success":
            raise ValueError("statut incohérent")
        results.append({"job": row["job"], "expected": row["expected"], "got": got})
    return {
        "total": len(results),
        "correct": sum(r["expected"] == r["got"] for r in results),
        "false_alerts": sum(r["expected"] == "success" != r["got"] for r in results),
        "missed": sum(r["expected"] != "success" == r["got"] for r in results),
        "false_network": sum(r["got"] == "reseau" for r in results),
        "rows": results,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--logs", required=True, type=Path, help="dossier privé des fichiers <job>.log")
    args = parser.parse_args()
    try:
        cases = json.loads(CASES.read_text("utf-8"))
        old = (HERE / "corpus" / "ci_failures.jsonl").read_text("utf-8").splitlines()
        validate(cases, {int(json.loads(line)["job"]) for line in old if line})
        spec = importlib.util.spec_from_file_location("engine", ENGINE)
        engine = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(engine)
        report = evaluate(cases, lambda job: read_job(job, args.logs), engine.diagnose)
        report["engine_sha256"] = digest(normalize(ENGINE.read_bytes()))
    except (ValueError, KeyError, TypeError, OSError) as error:
        print(f"Évaluation incomplète ({type(error).__name__})", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return int(report["correct"] != report["total"])


if __name__ == "__main__":
    sys.exit(main())
