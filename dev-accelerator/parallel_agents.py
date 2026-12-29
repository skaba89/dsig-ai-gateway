"""Schedule trusted agent adapters in pre-existing, exclusive Git worktrees.

The caller supplies the approved lane manifest in dependency order. A grant
must return exactly True for this job. The runner must enforce its own deadline,
use the supplied directory (never os.chdir), and return an integer exit status.
No shell, merge, checkout or automatic retry is initiated by the scheduler.
"""
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from subprocess import TimeoutExpired

import lanes


@dataclass(frozen=True)
class Job:
    name: str
    root: Path
    branch: str
    files: tuple[str, ...]
    needs: tuple[str, ...]


def _branch(root):
    if Path(lanes.git("-C", str(root), "rev-parse", "--show-toplevel")).resolve() != root:
        raise ValueError("expected a worktree root")
    return lanes.git("-C", str(root), "symbolic-ref", "--short", "HEAD")


def _prepare(plan, roots):
    if not plan or set(plan) != set(roots):
        raise ValueError("one worktree per agent required")
    if any(not isinstance(lane[field], (tuple, list))
           for lane in plan.values() for field in ("files", "needs")):
        raise ValueError("expected lists of files and prerequisites")
    lanes.validate(plan)
    jobs = {}
    paths = set()
    directories = set()
    for name, lane in plan.items():
        root = Path(roots[name]).resolve(strict=True)
        branch = _branch(root)
        for other in jobs.values():
            if (other.branch == branch or root.is_relative_to(other.root)
                    or other.root.is_relative_to(root) or root.samefile(other.root)):
                raise ValueError("worktrees and branches must be distinct")
        files = tuple(lane["files"])
        if not files:
            raise ValueError("empty ownership")
        for path in files:
            parts = path.split("/")
            if any(not p or p == "." or p.endswith((" ", ".")) or ":" in p for p in parts):
                raise ValueError("noncanonical path")
            target = root / path
            if target.resolve() != target:
                raise ValueError("indirect path")
            key = path.casefold()
            parents = {str(parent).casefold() for parent in PurePosixPath(path).parents}
            if key in paths or key in directories or paths.intersection(parents):
                raise ValueError("overlapping ownership")
            paths.add(key)
            directories.update(parents)
        jobs[name] = Job(name, root, branch, files, tuple(lane["needs"]))
    return jobs


def _execute(job, authorize, run):
    try:
        if _branch(job.root) != job.branch or authorize(job) is not True:
            return "denied"
        code = run(job)
        return "success" if type(code) is int and code == 0 else "failed"
    except PermissionError:
        return "denied"
    except (TimeoutExpired, TimeoutError):
        return "timeout"
    except Exception:
        # Adapter exceptions may carry arguments, credentials or command output.
        return "failed"


def orchestrate(plan, roots, *, authorize, run, workers=2):
    """Return one status per lane in plan order. Failed prerequisites block descendants."""
    if type(workers) is not int or workers < 1:
        raise ValueError("positive worker limit required")
    jobs = _prepare(plan, roots)
    pending = dict(jobs)
    active, results = {}, {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        while pending or active:
            for name, job in tuple(pending.items()):
                if len(active) >= workers:
                    break
                if not all(dep in results for dep in job.needs):
                    continue
                del pending[name]
                if any(results[dep] != "success" for dep in job.needs):
                    results[name] = "blocked"
                else:
                    active[pool.submit(_execute, job, authorize, run)] = name
            if active:
                done, _ = wait(active, return_when=FIRST_COMPLETED)
                for future in done:
                    results[active.pop(future)] = future.result()
    return {name: results[name] for name in jobs}
