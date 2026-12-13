#!/usr/bin/env python3
"""Assemble le candidat décrit par CANDIDATE.json dans un clone jetable. Ne pousse rien."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def git(*args: str, cwd: Path) -> str:
    identity = ["-c", "user.name=qualification", "-c", "user.email=qualification@example.invalid"]
    done = subprocess.run(  # noqa: S603 - arguments fixes ou SHA du manifeste
        ["git", *identity, *args],  # noqa: S607
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


def main() -> int:
    name, target = sys.argv[1], Path(sys.argv[2])
    revisions = json.loads((HERE / "CANDIDATE.json").read_text("utf-8"))[name]
    if not all(re.fullmatch("[0-9a-f]{40}", r) for r in revisions):
        raise SystemExit("CANDIDATE.json : SHA complets attendus")
    origin = git("remote", "get-url", "origin", cwd=HERE)
    target.mkdir(parents=True)
    git("init", "-q", cwd=target)
    git("remote", "add", "origin", origin, cwd=target)
    git("fetch", "-q", "origin", *revisions, cwd=target)
    git("checkout", "-q", "--detach", revisions[0], cwd=target)
    for revision in revisions[1:]:
        git("merge", "-q", "--no-edit", revision, cwd=target)
    print(name, git("rev-parse", "HEAD^{tree}", cwd=target), revisions)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
