import sys
import tempfile
import threading
import unittest
from pathlib import Path

from agent_controller import campaign
from devsec import worktree
from lanes import git

# A trusted fixture makes real commits in disposable worktrees.
SCRIPT = """
import subprocess, sys
from pathlib import Path
path = Path(sys.argv[1])
path.parent.mkdir(parents=True, exist_ok=True)
path.write_text(sys.argv[2], encoding="utf8")
subprocess.run(["git", "add", "--", str(path)], check=True)
subprocess.run(["git", "-c", "commit.gpgsign=false", "commit", "-qm", "test"], check=True)
"""


class Controller(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        base = Path(folder.name).resolve()
        self.repo = base / "repo"
        git("init", "-q", "-b", "base", str(self.repo))
        args = ("-C", str(self.repo))
        git(*args, "config", "user.email", "test@example.invalid")
        git(*args, "config", "user.name", "test")
        git(*args, "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-qm", "base")
        self.roots, self.plan, self.commands = {}, {}, {}
        for name in ("alpha", "beta"):
            root = base / ("été " + name)
            git(*args, "worktree", "add", "-q", "-b", name, str(root))
            self.roots[name] = root
            path = f"dev-accelerator/{name}.py"
            self.plan[name] = {"files": [path], "needs": [] if name == "alpha" else ["alpha"]}
            self.commands[name] = [sys.executable, "-B", "-c", SCRIPT, path, "value = 1\n"]
        self.options = dict(repository=self.repo, database=base / "state.db", scope="tenant/user",
                            campaign_id="one", approve=lambda *a: True, timeout=30)

    def launch(self):
        return campaign(self.plan, self.roots, self.commands, **self.options)

    def test_commits_review_and_replay(self):
        self.assertEqual(self.launch(), dict(alpha="success", beta="success"))
        self.assertEqual(self.launch(), dict(alpha="failed", beta="blocked"))
        for root in self.roots.values():
            self.assertEqual(git("-C", str(root), "rev-list", "--count", "HEAD"), "2")

    def test_permission_and_claim(self):
        root = self.roots["alpha"]
        worktree.claim(self.repo, root, "other")
        self.assertEqual(self.launch()["alpha"], "denied")
        worktree.release(self.repo, root, "other")
        self.options["approve"] = lambda *a: False
        self.assertEqual(self.launch()["alpha"], "denied")
        self.assertFalse(self.options["database"].exists())
        worktree.claim(self.repo, root, "other")
        worktree.release(self.repo, root, "other")

    def test_invalid_python_blocks_dependents(self):
        self.commands["alpha"][-1] = "if\n"
        self.assertEqual(self.launch(), dict(alpha="failed", beta="blocked"))

    def test_unapproved_diff(self):
        self.commands["alpha"][-2] = "unexpected.py"
        self.assertEqual(self.launch(), dict(alpha="failed", beta="blocked"))

    def test_reserved_and_foreign(self):
        self.plan["alpha"]["files"] = ["dev-accelerator/owners.json"]
        self.assertEqual(self.launch()["alpha"], "denied")
        self.plan["alpha"]["files"] = ["dev-accelerator/alpha.py"]
        self.roots["alpha"] = self.repo
        self.assertEqual(self.launch()["alpha"], "denied")

    def test_timeout_remains_reserved(self):
        self.commands["alpha"] = [sys.executable, "-c", "import time; time.sleep(20)"]
        self.options["timeout"] = 0.5
        self.assertEqual(self.launch(), dict(alpha="timeout", beta="blocked"))
        self.assertEqual(self.launch(), dict(alpha="failed", beta="blocked"))

    def test_parallel_commits(self):
        barrier = threading.Barrier(2, timeout=15)

        def grant(job, argv, base):
            barrier.wait()
            return True

        self.options["approve"] = grant
        self.plan["beta"]["needs"] = []
        self.assertEqual(self.launch(), dict(alpha="success", beta="success"))

    def test_shared_write_lock(self):
        self.options["repository"] = self.roots["beta"]
        with worktree.write_lock(self.repo, self.repo / "dev-accelerator/alpha.py", "other"):
            self.assertEqual(self.launch(), dict(alpha="denied", beta="blocked"))
        self.assertFalse(self.options["database"].exists())

    def test_ledger_outside_worktrees(self):
        self.options["database"] = self.repo / "state.db"
        with self.assertRaises(ValueError):
            self.launch()
