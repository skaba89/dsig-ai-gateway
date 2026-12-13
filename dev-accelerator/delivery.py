"""Délais et qualité de livraison lus sur GitHub, tokens lus dans les journaux locaux. Aucune écriture."""
import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from statistics import median

from engine import run, usage


def hours(start, end):
    return (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds() / 3600


def summary(pulls, runs):
    """Une exécution annulée ou en cours ne compte ni comme réussite ni comme échec."""
    merged = [p for p in pulls if p["mergedAt"]]
    first = {}
    for item in sorted(runs, key=lambda r: r["createdAt"]):
        if item["event"] == "pull_request" and item["conclusion"] in ("success", "failure", "timed_out"):
            first.setdefault((item["headBranch"], item["workflowName"]), item["conclusion"])
    failed = {}
    for (_, workflow), conclusion in first.items():
        failed[workflow] = failed.get(workflow, 0) + (conclusion != "success")
    green = sum(c == "success" for c in first.values())
    return {
        "pr": {"fusionnees": len(merged), "ouvertes": sum(p["state"] == "OPEN" for p in pulls),
               "fermees_sans_fusion": sum(p["state"] == "CLOSED" for p in pulls),
               "delai_median_h": round(median(hours(p["createdAt"], p["mergedAt"]) for p in merged), 2)
               if merged else None},
        "ci_premier_passage": {"total": len(first), "reussis": green,
                               "taux": round(green / len(first), 3) if first else None,
                               "echecs_par_workflow": {k: v for k, v in sorted(failed.items()) if v}},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--since", required=True, help="AAAA-MM-JJ")
    parser.add_argument("--repo", help="propriétaire/nom ; par défaut celui du dossier")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if not re.fullmatch(r"\d{4}-\d\d-\d\d", args.since):
        parser.error("date AAAA-MM-JJ attendue")
    repo = args.repo or run("gh", "repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner").strip()
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        parser.error("propriétaire/nom attendu")
    limit = 1000  # plafond de GitHub pour un filtre par date ; au-delà, "tronque" vaut true
    pulls = json.loads(run("gh", "pr", "list", "-R", repo, "--state", "all", "--limit", str(limit),
                           "--search", f"created:>={args.since}", "--json", "state,createdAt,mergedAt"))
    runs = json.loads(run("gh", "run", "list", "-R", repo, "--limit", str(limit),
                          "--created", f">={args.since}",
                          "--json", "event,conclusion,createdAt,headBranch,workflowName"))
    root = Path(run("git", "rev-parse", "--show-toplevel").strip())
    print(json.dumps({
        "depot": repo, "depuis": args.since, **summary(pulls, runs),
        "tronque": limit in (len(pulls), len(runs)),
        "tokens_de_ce_dossier": usage(Path.home(), root, args.since)["tokens"],
        "cout": None, "quotas_fournisseurs": None, "cursor": None}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
