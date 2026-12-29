import tempfile
import threading
import unittest
from pathlib import Path

from lanes import git
from parallel_agents import orchestrate


class ParallelAgents(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        base = Path(folder.name).resolve()
        repo = base / "source"
        git("init", "-q", "-b", "base", str(repo))
        args = ("-C", str(repo))
        git(*args, "-c", "user.name=CI", "-c", "user.email=ci@example.invalid",
            "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-qm", "base")
        self.roots = {}
        self.plan = {}
        for name in ("one", "two", "three", "four"):
            root = base / ("été " + name)
            git(*args, "worktree", "add", "-q", "-b", name, str(root))
            self.roots[name] = root
            self.plan[name] = {"files": ["dev-accelerator/" + name], "needs": []}
        self.plan["three"]["needs"] = ["one", "two"]
        self.plan["four"]["needs"] = ["three"]

    def schedule(self, run, authorize=lambda job: True, workers=2):
        return orchestrate(self.plan, self.roots, authorize=authorize, run=run, workers=workers)

    def test_parallel_then_join(self):
        barrier = threading.Barrier(2, timeout=10)

        def run(job):
            if not job.needs:
                barrier.wait()
            for dep in job.needs:
                if not (self.roots[dep] / "done").exists():
                    return 1
            (job.root / "done").write_text(job.branch, encoding="utf8")
            return 0

        self.assertEqual(self.schedule(run), dict.fromkeys(self.plan, "success"))
        for name, root in self.roots.items():
            self.assertEqual((root / "done").read_text(encoding="utf8"), name)

    def test_failure_isolation_and_no_retry(self):
        calls = []

        def run(job):
            calls.append(job.name)
            if job.name == "one":
                raise TimeoutError("private diagnostic")
            return 0

        self.assertEqual(self.schedule(run, workers=1),
                         dict(one="timeout", two="success", three="blocked", four="blocked"))
        self.assertEqual(calls, ["one", "two"])

    def test_grant_required(self):
        calls = []
        result = self.schedule(lambda j: calls.append(j.name), lambda j: 1)
        self.assertEqual(list(result.values()), ["denied", "denied", "blocked", "blocked"])
        self.assertFalse(calls)

    def test_nonzero_and_exception(self):
        def run(job):
            if job.name == "one":
                raise RuntimeError("private diagnostic")
            return 17

        self.assertEqual(list(self.schedule(run).values()), ["failed", "failed", "blocked", "blocked"])

    def test_invalid_plans_fail_before_dispatch(self):
        for path in ("dev-accelerator/ONE", "dev-accelerator/./one", "dev-accelerator/../x",
                     "dev-accelerator/one/sub", "dev-accelerator/one."):
            self.plan["four"]["files"] = [path]
            with self.assertRaises(ValueError):
                self.schedule(self.fail)
        self.plan["four"]["files"] = ["dev-accelerator/four"]
        self.plan["one"]["needs"] = ["four"]
        with self.assertRaises(ValueError):
            self.schedule(self.fail)

    def test_worktree_reuse_and_capacity(self):
        with self.assertRaises(ValueError):
            self.schedule(self.fail, workers=0)
        self.roots["four"] = self.roots["one"]
        with self.assertRaises(ValueError):
            self.schedule(self.fail)

    def test_plan_must_be_reusable(self):
        self.plan["three"]["needs"] = iter(["one", "two"])
        with self.assertRaises(ValueError):
            self.schedule(self.fail)

    def test_concurrency_limit(self):
        for lane in self.plan.values():
            lane["needs"] = []
        barrier = threading.Barrier(2, timeout=10)
        lock = threading.Lock()
        starts = []

        def run(job):
            with lock:
                starts.append(job.name)
            barrier.wait()
            return 0

        self.assertEqual(self.schedule(run), dict.fromkeys(self.plan, "success"))
        self.assertCountEqual(starts[:2], ["one", "two"])
