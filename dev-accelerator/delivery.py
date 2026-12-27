"""Délais et qualité de livraison lus sur GitHub, tokens lus dans les journaux locaux. Aucune écriture."""
import argparse
import json
import re
import sys
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from statistics import median

from engine import run, usage


def hours(start, end):
    # Python 3.10 ne reconnaît pas encore le suffixe UTC Z.
    return (datetime.fromisoformat(end.replace("Z", "+00:00"))
            - datetime.fromisoformat(start.replace("Z", "+00:00"))).total_seconds() / 3600


def workflow_runs(repo, since):
    """Les recherches Actions filtrées sont limitées à 1 000 entrées."""
    endpoint = f"repos/{repo}/actions/runs?event=pull_request&created=%3E%3D{since}&per_page=100"
    runs = []
    expected = None
    for page in range(1, 11):
        data = json.loads(run("gh", "api", f"{endpoint}&page={page}"))
        if expected is None:
            expected = min(1000, data["total_count"])
        batch = data["workflow_runs"]
        runs.extend(batch)
        if len(batch) < 100 or len(runs) >= expected:
            break
    if len(runs) != expected or len({item["id"] for item in runs}) != len(runs):
        raise ValueError("Pagination Actions incohérente, relancer la lecture")
    return runs


def first_conclusion(item, repo):
    """Une relance remplace la conclusion visible dans la liste des exécutions."""
    attempt = item.get("run_attempt")
    if type(attempt) is not int or attempt < 1:
        return None
    if attempt == 1:
        return item.get("conclusion")
    if not repo:
        return None
    run_id = item["id"]
    result = json.loads(run("gh", "api", f"repos/{repo}/actions/runs/{run_id}/attempts/1"))
    if result["id"] != run_id or result["run_attempt"] != 1:
        raise ValueError("Réponse incohérente pour la première tentative")
    return result["conclusion"]


def summary(pulls, runs, repo=None, truncated=False):
    """Première exécution de chaque workflow par PR de la période, même si sa conclusion manque."""
    merged = [p for p in pulls if p["mergedAt"]]
    selected = {p["number"] for p in pulls}
    first = {}
    unlinked = 0
    # Une page manquante pourrait contenir des exécutions antérieures.
    if truncated:
        runs = []
    for item in runs:
        if item["event"] != "pull_request":
            continue
        links = item.get("pull_requests") or []
        if len(links) != 1 or not links[0].get("number") or not item.get("workflow_id"):
            unlinked += 1
            continue
        number = links[0]["number"]
        if number not in selected:
            continue
        key = number, item["workflow_id"]
        # Plusieurs exécutions peuvent commencer dans la même seconde.
        if key not in first or item["run_number"] < first[key]["run_number"]:
            first[key] = item

    failures = Counter()
    green = 0
    for item in first.values():
        conclusion = first_conclusion(item, repo)
        if conclusion == "success":
            green += 1
        elif conclusion in ("failure", "timed_out"):
            failures[item.get("name") or str(item["workflow_id"])] += 1
    total = green + failures.total()
    unavailable = len(first) - total
    ci = {"total": total, "reussis": green,
          "taux": round(green / total, 3) if total and not unlinked else None,
          "echecs_par_workflow": dict(sorted(failures.items())),
          "sans_conclusion_exploitable": unavailable, "executions_sans_lien": unlinked}
    if truncated:
        ci = dict.fromkeys(ci)
    return {
        "pr": {"fusionnees": len(merged), "ouvertes": sum(p["state"] == "OPEN" for p in pulls),
               "fermees_sans_fusion": sum(p["state"] == "CLOSED" for p in pulls),
               "delai_median_h": round(median(hours(p["createdAt"], p["mergedAt"]) for p in merged), 2)
               if merged else None},
        "ci_premier_passage": ci,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--since", required=True, help="AAAA-MM-JJ")
    parser.add_argument("--repo", help="propriétaire/nom ; par défaut celui du dossier")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        if date.fromisoformat(args.since).isoformat() != args.since:
            raise ValueError
    except ValueError:
        parser.error("date AAAA-MM-JJ attendue")
    repo = args.repo or run("gh", "repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner").strip()
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo) or any(p in {".", ".."} for p in repo.split("/")):
        parser.error("propriétaire/nom attendu")
    limit = 1000
    pulls = json.loads(run("gh", "pr", "list", "-R", repo, "--state", "all", "--limit", str(limit),
                           "--search", f"created:>={args.since}",
                           "--json", "number,state,createdAt,mergedAt"))
    runs = workflow_runs(repo, args.since)
    truncated = max(len(pulls), len(runs)) >= limit
    root = Path(run("git", "rev-parse", "--show-toplevel").strip())
    print(json.dumps({
        "depot": repo, "depuis": args.since, **summary(pulls, runs, repo, truncated),
        "tronque": truncated,
        "tokens_de_ce_dossier": usage(Path.home(), root, args.since)["tokens"],
        "cout": None, "quotas_fournisseurs": None, "cursor": None}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
