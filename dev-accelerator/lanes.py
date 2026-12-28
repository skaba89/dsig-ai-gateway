"""One reviewed manifest per campaign. Run from repository root."""
import argparse
import json
import re
import shutil
import subprocess
import sys
from itertools import combinations
from pathlib import Path

from devsec.redact import redact, redact_git

HERE = Path(__file__).resolve().parent


def git(*args):
    exe = shutil.which("git")
    if not exe:
        raise FileNotFoundError("git")
    done = subprocess.run([exe, *args], capture_output=True, text=True, encoding="utf-8")  # noqa: S603 - no shell
    if done.returncode:
        error = redact_git(done.stderr)
        print(error, file=sys.stderr)
        raise subprocess.CalledProcessError(done.returncode, ["git", *map(redact, args)], stderr=error)
    return done.stdout.strip()


def validate(plan):
    owners = {}
    ready = set()
    for name, lane in plan.items():
        if not re.fullmatch("[a-z][a-z0-9-]*", name):
            raise ValueError(name)
        if not set(lane["needs"]) <= ready:
            raise ValueError(f"{name}: ordre ou dépendance invalide")
        for path in lane["files"]:
            key = path.casefold()
            if key in owners or not path.startswith("dev-accelerator/") or ".." in path or "\\" in path:
                raise ValueError(f"conflit ou chemin interdit {path}")
            owners[key] = name
        ready.add(name)


def check(paths, allowed):
    extra = set(paths) - set(allowed)
    if extra or not paths:
        raise ValueError(f"diff vide ou hors périmètre {sorted(extra)}")


def conflicts(branches, base):
    """Compare chaque paire de branches par une fusion simulée, sans toucher aux fichiers."""
    if len(set(branches)) < 2:
        raise ValueError("au moins deux branches")
    heads = {b: git("rev-parse", "--verify", "--end-of-options", b + "^{commit}") for b in branches}
    found = []
    for one, two in combinations(heads, 2):
        a, b = heads[one], heads[two]
        touched = [set(git("diff", "--no-renames", "--name-only", "-z", f"{base}...{x}").split("\0")) - {""}
                   for x in (a, b)]
        result = subprocess.run(  # noqa: S603 - no shell
            [shutil.which("git"), "merge-tree", "--write-tree", "--name-only", "--no-messages", "-z", a, b],
            capture_output=True, text=True, encoding="utf-8")
        if result.returncode not in (0, 1):
            raise RuntimeError(redact_git(result.stderr).strip() or "git merge-tree (Git 2.38 requis)")
        clash = [x for x in result.stdout.split("\0")[1:] if x] if result.returncode else []
        found.append({"branches": [one, two], "conflicts": clash,
                      "shared": sorted((touched[0] & touched[1]) - set(clash))})
    return found


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["start", "review", "conflicts"])
    parser.add_argument("lane", nargs="+", help="un lot, ou les branches à comparer avec conflicts")
    parser.add_argument("--base", default="origin/main")
    args = parser.parse_args()
    if args.action == "conflicts":
        found = conflicts(args.lane, args.base)
        print(json.dumps(found, indent=1))
        return int(any(pair["conflicts"] for pair in found))
    if len(args.lane) != 1:
        parser.error("un seul lot attendu")
    args.lane = args.lane[0]
    plan = json.loads((HERE / "owners.json").read_text())
    validate(plan)
    lane = plan[args.lane]
    root = Path(git("rev-parse", "--show-toplevel"))
    base = git("rev-parse", "--verify", "--end-of-options", args.base + "^{commit}")
    target = root.parent / args.lane
    branch = "dev-accelerator/" + args.lane
    if args.action == "start" and not target.exists():
        refs = git("branch", "--list", branch)
        params = [str(target), branch] if refs else ["-b", branch, str(target), base]
        git("worktree", "add", *params)
    if target.is_symlink() or not (target / ".git").is_file():
        raise ValueError("worktree manquant ou invalide")
    wt = ["-C", str(target)]
    common = ["rev-parse", "--path-format=absolute", "--git-common-dir"]
    if git(*wt, *common) != git(*common):
        raise ValueError("autre dépôt")
    if git(*wt, "branch", "--show-current") != branch or git(*wt, "rev-parse", "HEAD") != git(
        "rev-parse", "refs/heads/" + branch
    ):
        raise ValueError("branche inattendue")
    if args.action == "review":
        git("merge-base", "--is-ancestor", base, branch)
    print(target, branch, git("rev-parse", branch), git(*wt, "status", "--short"))
    if args.action == "review":
        if git(*wt, "status", "--porcelain"):
            raise ValueError("travail non enregistré")
        for dep in lane["needs"]:
            git("merge-base", "--is-ancestor", "dev-accelerator/" + dep, base)
        check(git("diff", "--no-renames", "--name-only", base, branch).splitlines(), lane["files"])
        git("diff", "--check", base, branch)
    return 0


if __name__ == "__main__":
    sys.exit(main())
