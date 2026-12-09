"""Verify GitHub review and qualification evidence on immutable revisions."""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.etree import ElementTree

CI_CHECKS = {
    "ci / lint + sast + unit",
    "ci / SDK Python + TypeScript (contrat)",
    "ci / ML (V07/V10) + image",
    "ci / dependencies + licences + secrets",
    "ci / compose + scripts + image",
    "ci / cockpit (BFF + Playwright, captures)",
    "integration / postgres-valkey",
}
PUSH_WORKFLOWS = {"ci", "integration", "backup-restore"}
REVIEWERS = {"OWNER", "MEMBER", "COLLABORATOR"}
THREADS_QUERY = """
query($owner:String!, $name:String!, $number:Int!, $cursor:String) {
  repository(owner:$owner, name:$name) {
    pullRequest(number:$number) {
      reviewThreads(first:100, after:$cursor) {
        nodes { isResolved path }
        pageInfo { endCursor hasNextPage }
      }
    }
  }
}
"""


class GateError(Exception):
    """The evidence is incomplete or fails a gate."""


def gh(*arguments: str) -> str:
    executable = shutil.which("gh")
    if not executable:
        raise GateError("GitHub CLI est requis")
    result = subprocess.run(  # noqa: S603 - fixed GitHub CLI executable, no shell
        [str(Path(executable).resolve()), *arguments],
        capture_output=True, encoding="utf-8", timeout=60, check=False,
    )
    if result.returncode:
        raise GateError(f"GitHub CLI ({arguments[0]}) a échoué: {result.stderr.strip()}")
    return result.stdout


def github_pages(path: str) -> list:
    return [item for page in json.loads(gh("api", path, "--paginate", "--slurp")) for item in page]


def approvals(author: str, sha: str, reviews: list[dict]) -> list[dict]:
    latest = {}
    for review in reviews:
        user = (review.get("user") or {}).get("login")
        if not user or user.casefold() == author.casefold():
            continue
        if review["state"] in {"APPROVED", "CHANGES_REQUESTED", "DISMISSED"}:
            latest[user.casefold()] = review
    unresolved = [review["html_url"] for review in latest.values() if review["state"] == "CHANGES_REQUESTED"]
    if unresolved:
        raise GateError("Demandes de correction actives: " + ", ".join(unresolved))
    eligible = [
        {
            "reviewer": review["user"]["login"],
            "url": review["html_url"],
            "submitted_at": review["submitted_at"],
        }
        for review in latest.values()
        if review["state"] == "APPROVED" and review["commit_id"] == sha
        and review["author_association"] in REVIEWERS and review["user"]["type"] == "User"
    ]
    if not eligible:
        raise GateError(f"Approbation GitHub d'un relecteur distinct requise pour {sha}")
    return eligible


def check_snapshot(rollup: list[dict], required: set[str]) -> dict[str, str]:
    successful = {}
    problems = []
    for check in rollup:
        if check.get("workflowName") and check.get("name"):
            label = f"{check['workflowName']} / {check['name']}"
        else:
            label = check.get("name") or check.get("context", "contrôle inconnu")
        outcome = check.get("conclusion") or check.get("state") or check.get("status", "UNKNOWN")
        if outcome != "SUCCESS":
            problems.append(f"{label} = {outcome}")
        else:
            successful[label] = check.get("detailsUrl") or check.get("targetUrl", "")
    missing = required - successful.keys()
    if missing or problems:
        details = problems + [f"{item} absent ou incomplet" for item in sorted(missing)]
        raise GateError("CI incomplète: " + "; ".join(details))
    return successful


def integration_counts(path: Path) -> dict[str, int]:
    with path.open("rb") as source:
        data = source.read(2_000_001)
    if len(data) > 2_000_000 or b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise GateError("Rapport JUnit inattendu")
    root = ElementTree.fromstring(data)  # noqa: S314 - bounded JUnit, no declarations
    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
    fields = ("tests", "skipped", "failures", "errors")
    rows = [[int(suite.attrib[field]) for field in fields] for suite in suites]
    if not rows or any(tests <= 0 or any(outcomes) for tests, *outcomes in rows):
        raise GateError("La suite obligatoire doit être non vide et sans test ignoré ou en échec")
    return dict(zip(fields, map(sum, zip(*rows, strict=True)), strict=True))


def integration_evidence(repo: str, run_id: str, sha: str, event: str) -> dict:
    run = json.loads(gh("api", f"repos/{repo}/actions/runs/{run_id}"))
    if (run["head_sha"] != sha or run["event"] != event or run["conclusion"] != "success"
            or run["path"] != ".github/workflows/integration.yml"):
        raise GateError("Le rapport d'intégration ne correspond pas au SHA et au workflow attendus")
    with tempfile.TemporaryDirectory() as folder:
        gh("run", "download", run_id, "--repo", repo, "--name", "integration-report", "--dir", folder)
        counts = integration_counts(Path(folder) / "integration.xml")
    return {"run": run["html_url"], **counts}


def unresolved_threads(repo: str, number: int) -> list[str]:
    owner, name = repo.split("/")
    query = ["api", "graphql", "-f", f"query={THREADS_QUERY}", "-F", f"owner={owner}", "-F", f"name={name}",
             "-F", f"number={number}"]
    page = []
    unresolved = []
    while True:
        response = json.loads(gh(*query, *page))
        threads = response["data"]["repository"]["pullRequest"]["reviewThreads"]
        unresolved.extend(node["path"] for node in threads["nodes"] if not node["isResolved"])
        if not threads["pageInfo"]["hasNextPage"]:
            return unresolved
        page = ["-F", f"cursor={threads['pageInfo']['endCursor']}"]


def pre_merge(repo: str, number: int, sha: str, required_checks: set[str]) -> dict:
    endpoint = f"repos/{repo}/pulls/{number}"
    pr = json.loads(gh("api", endpoint))
    if pr["head"]["sha"] != sha or pr["state"] != "open" or pr["draft"]:
        raise GateError("La PR ouverte doit correspondre au SHA à qualifier")
    author = pr["user"]["login"]
    reviews = approvals(author, sha, github_pages(f"{endpoint}/reviews?per_page=100"))
    unresolved = unresolved_threads(repo, number)
    if unresolved:
        raise GateError("Conversations de relecture ouvertes: " + ", ".join(sorted(set(unresolved))))
    view = json.loads(gh("pr", "view", str(number), "--repo", repo, "--json",
                         "headRefOid,mergeable,mergeStateStatus,reviewDecision,statusCheckRollup"))
    if (view["headRefOid"] != sha or view["mergeable"] != "MERGEABLE"
            or view["mergeStateStatus"] != "CLEAN" or view["reviewDecision"] == "CHANGES_REQUESTED"):
        raise GateError("La PR a changé, reste bloquée ou présente un conflit")
    checks = check_snapshot(view["statusCheckRollup"], required_checks | CI_CHECKS)
    url = checks["integration / postgres-valkey"]
    run_id = re.search(r"/actions/runs/(\d+)/", url)
    if not run_id:
        raise GateError("Run d'intégration GitHub introuvable")
    evidence = integration_evidence(repo, run_id[1], sha, "pull_request")
    current = json.loads(gh("api", endpoint))
    if (current["head"]["sha"], current["base"]["sha"], current["state"]) != (sha, pr["base"]["sha"], "open"):
        raise GateError("La tête ou sa base a changé pendant la qualification")
    return {"author": author, "base": pr["base"]["sha"], "reviews": reviews, "checks": checks,
            "integration": evidence}


def post_merge(repo: str, number: int, sha: str) -> dict:
    pr = json.loads(gh("api", f"repos/{repo}/pulls/{number}"))
    if not pr["merged"] or pr["merge_commit_sha"] != sha:
        raise GateError("Le SHA doit correspondre au commit fusionné par GitHub")
    fields = "databaseId,workflowName,status,conclusion,headBranch,headSha,url"
    runs = json.loads(gh("run", "list", "--repo", repo, "--commit", sha, "--event", "push",
                         "--json", fields, "--limit", "100"))
    by_name = {}
    for run in runs:
        if run["headBranch"] == pr["base"]["ref"] and run["headSha"] == sha:
            by_name.setdefault(run["workflowName"], run)
    incomplete = {name for name in PUSH_WORKFLOWS if by_name.get(name, {}).get("conclusion") != "success"}
    if incomplete:
        raise GateError("Qualification après fusion incomplète: " + ", ".join(sorted(incomplete)))
    evidence = integration_evidence(repo, str(by_name["integration"]["databaseId"]), sha, "push")
    return {"head": pr["head"]["sha"], "author": pr["user"]["login"],
            "workflows": {name: by_name[name]["url"] for name in sorted(PUSH_WORKFLOWS)},
            "integration": evidence}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("pre", "post"))
    parser.add_argument("pr", type=int)
    parser.add_argument("sha")
    parser.add_argument("--repo", required=True)
    parser.add_argument("--require-check", action="append", default=[])
    args = parser.parse_args(argv)
    if (args.pr < 1 or not re.fullmatch(r"[0-9a-f]{40}", args.sha)
            or not re.fullmatch(r"[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+", args.repo)):
        parser.error("Une PR, un SHA complet et un dépôt GitHub owner/repo valides sont requis")
    if args.phase == "post" and args.require_check:
        parser.error("--require-check s'applique à la validation avant fusion")
    try:
        evidence = (pre_merge(args.repo, args.pr, args.sha, set(args.require_check))
                    if args.phase == "pre" else post_merge(args.repo, args.pr, args.sha))
    except (
        GateError, OSError, subprocess.SubprocessError, KeyError, ValueError, ElementTree.ParseError
    ) as exc:
        print(f"NO-GO: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"phase": args.phase, "pr": args.pr, "sha": args.sha, **evidence}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
