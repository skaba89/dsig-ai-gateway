"""One reviewed manifest per campaign. Run from repository root."""
import argparse
import json
import re
import shutil
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent


def git(*args):
    exe = shutil.which("git")
    if not exe:
        raise FileNotFoundError("git")
    return subprocess.check_output([exe, *args], text=True).strip()  # noqa: S603 - no shell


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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["start", "review"])
    parser.add_argument("lane")
    parser.add_argument("--base", default="integration/dev-accelerator")
    args = parser.parse_args()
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


if __name__ == "__main__":
    main()
