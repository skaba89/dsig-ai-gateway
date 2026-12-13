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
    target = Path(sys.argv[1])
    origin = git("remote", "get-url", "origin", cwd=HERE)
    manifest = json.loads((HERE / "CANDIDATE.json").read_text("utf-8"))
    revisions = {k: v for k, v in manifest.items() if k != "comment"}
    if not all(re.fullmatch("[0-9a-f]{40}", v) for v in revisions.values()):
        raise SystemExit("CANDIDATE.json : SHA complets attendus")
    target.mkdir(parents=True)
    git("init", "-q", cwd=target)
    git("remote", "add", "origin", origin, cwd=target)
    git("fetch", "-q", "origin", *revisions.values(), cwd=target)
    first, *others = revisions.values()
    git("checkout", "-q", "--detach", first, cwd=target)
    for revision in others:
        git("merge", "-q", "--no-edit", revision, cwd=target)
    print("candidat", git("rev-parse", "HEAD^{tree}", cwd=target), revisions)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
