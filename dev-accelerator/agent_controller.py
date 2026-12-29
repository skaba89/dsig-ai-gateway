"""Connect approved S05 jobs to V4.8 worktree claims, S02, S07 and S06.

Run from a trusted checkout outside candidate worktrees. Only pass trusted
commands and an authenticated scope. This is coordination, not a sandbox.
"""
import json
import math
import sys
import uuid
from contextlib import ExitStack
from pathlib import Path

import lanes
from devsec import worktree
from execution_ledger import execute_once
from parallel_agents import orchestrate
from process_guard import run_guarded

HERE = Path(__file__).resolve().parent


def _head(job):
    args = ("-C", str(job.root))
    if lanes.git(*args, "symbolic-ref", "--short", "HEAD") != job.branch or worktree.changed(job.root):
        raise PermissionError("expected a clean worktree on the approved branch")
    return lanes.git(*args, "rev-parse", "HEAD")


def _checked(job, argv, base, timeout):
    if run_guarded(argv, timeout, cwd=job.root) != 0:
        raise RuntimeError("agent failed")
    head = _head(job)
    lanes.git("-C", str(job.root), "merge-base", "--is-ancestor", base, head)
    lanes.check(worktree.changed(job.root, base), job.files)
    gate = [sys.executable, "-B", str(HERE / "review_gate.py"), "--base", base, "--head", head]
    if run_guarded(gate, timeout, cwd=job.root) != 0 or _head(job) != head:
        raise RuntimeError("review required")
    return 0


def campaign(plan, roots, commands, *, repository, database, scope, campaign_id,
             approve, timeout, workers=2):
    """approve(job, argv, base_sha) must explicitly grant the exact execution.

    Use a persistent private ledger outside all worktrees. The caller must
    reconcile any non-success before allowing further work. No automatic retry.
    """
    if not isinstance(campaign_id, str) or not campaign_id.strip() or set(commands) != set(plan):
        raise ValueError("campaign id and one command per lane required")
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("positive finite deadline required")
    repo = Path(repository).resolve(strict=True)
    ledger = Path(database).resolve()
    manifest = json.loads((HERE / "owners.json").read_text(encoding="utf8"))
    reserved = {path.casefold() for lane in manifest.values() for path in lane["files"]}
    for name in plan:
        argv = commands[name]
        if not isinstance(argv, (list, tuple)) or not argv or not all(isinstance(s, str) for s in argv):
            raise ValueError("command must be an argument vector")
    frozen = {name: tuple(args) for name, args in commands.items()}
    rows = worktree.worktrees(repo)
    repo = rows[0]["chemin"].resolve()
    trees = {row["chemin"].resolve(): row for row in rows}
    if any(ledger.is_relative_to(tree) for tree in trees):
        raise ValueError("ledger must be outside all worktrees")

    def allowed(job):
        row = trees.get(job.root)
        return bool(row and not row["principal"] and not row["verrouille"]
                    and row["branche"] == job.branch and job.branch not in ("main", "master")
                    and not HERE.is_relative_to(job.root)
                    and not reserved.intersection(path.casefold() for path in job.files))

    def run(job):
        agent = "job-" + uuid.uuid4().hex
        with ExitStack() as locks:
            worktree.claim(repo, job.root, agent, job.name)
            locks.callback(worktree.release, repo, job.root, agent)
            for path in sorted(job.files):
                locks.enter_context(worktree.write_lock(repo, repo / path.casefold(), agent))
            base = _head(job)
            argv = frozen[job.name]
            if approve(job, argv, base) is not True or _head(job) != base:
                raise PermissionError("execution not approved")
            key = json.dumps([campaign_id, job.name])
            inputs = [job.branch, str(job.root), job.files, base, argv]
            return execute_once(ledger, scope, key, "agent", inputs,
                                lambda: _checked(job, argv, base, timeout))

    return orchestrate(plan, roots, authorize=allowed, run=run, workers=workers)
