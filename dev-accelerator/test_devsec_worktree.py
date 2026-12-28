"""Régression Git et worktrees sur de vrais dépôts jetables, chemins avec espaces et accents."""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

import lanes
from devsec import worktree
from devsec.redact import run
from devsec.worktree import BLOCK, claim, cleanup_check, overlaps, release, write_lock

S = "Zq7" + "fAkE0" * 5


class Corpus(unittest.TestCase):
    """Dépôt avec branches, historique, sous-module et configuration Git isolée de celle du compte."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve() / "Dépôts d'été"
        self.base.mkdir()
        config = self.base / "gitconfig"
        config.write_text(
            "[user]\nname=t\nemail=t@example.invalid\n[commit]\ngpgsign=false\n[core]\nautocrlf=false\n"
            '[protocol "file"]\nallow=always\n[init]\ndefaultBranch=main\n',
            encoding="utf-8",
        )
        patch = mock.patch.dict(
            os.environ,
            {"GIT_CONFIG_GLOBAL": str(config), "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"},
        )
        patch.start()
        self.addCleanup(patch.stop)
        self.repo = self.base / "projet principal"
        self.repo.mkdir()
        self.git("init", "-q")
        self.put("a.txt", "un\n")
        self.put("été/fichier accentué.txt", "é\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "premier")

    def git(self, *args, cwd=None, code=0):
        got, out, err = run(["git", *args], cwd=cwd or self.repo)
        self.assertEqual(got, code, f"git {args} : {err}")
        return out

    def put(self, name, text, root=None):
        path = (root or self.repo) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
        return path

    def add(self, name, *args):
        path = self.base / name
        self.git("worktree", "add", "-q", *(args or ("-b", name.replace(" ", "-"))), str(path))
        return path

    def blocks(self, path, agent="claude"):
        return [reason for level, reason in cleanup_check(self.repo, path, agent) if level == BLOCK]


class Operations(Corpus):
    def test_everyday_operations(self):
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.put("a.txt", "deux\n")
        self.put("nouveau été.txt", "x\n")
        self.assertEqual(
            self.git("status", "--porcelain", "-z").split("\0")[:2], [" M a.txt", "?? nouveau été.txt"]
        )
        self.assertIn("+deux", self.git("diff"))
        self.git("add", "a.txt")
        self.assertIn("+deux", self.git("diff", "--cached"))
        self.git("commit", "-qm", "deuxième")
        self.assertEqual(self.git("log", "--format=%s").split(), ["deuxième", "premier"])
        self.assertIn("+deux", self.git("show", "HEAD"))
        self.git("switch", "-qc", "branche")
        self.git("checkout", "-q", "main")
        self.git("reset", "-q", "--soft", "HEAD~1")
        self.assertEqual(self.git("diff", "--cached", "--name-only").strip(), "a.txt")
        self.git("reset", "-q", "branche")
        self.assertEqual((self.repo / "nouveau été.txt").read_bytes(), b"x\n")

    def test_conflict(self):
        for branch, text in (("un", "1\n"), ("deux", "2\n")):
            self.git("checkout", "-q", "-B", branch, "main")
            self.put("a.txt", text)
            self.git("commit", "-qam", branch)
        self.git("merge", "un", code=1)
        self.assertIn("UU a.txt", self.git("status", "--porcelain"))
        self.git("merge", "--abort")
        self.assertEqual((self.repo / "a.txt").read_bytes(), b"2\n")

    def test_remotes_submodule_and_partial_clone(self):
        remote, clone = self.base / "distant.git", self.base / "clone partiel"
        url = "file://" + remote.as_posix()  # forme acceptée par Git sous Linux et Windows, sans encodage
        self.git("clone", "-q", "--bare", str(self.repo), str(remote))
        self.git("config", "uploadpack.allowFilter", "true", cwd=remote)
        self.git("remote", "add", "origin", url)
        self.git("fetch", "-q", "origin")
        self.git("push", "-q", "origin", "main")
        self.git("submodule", "--quiet", "add", url, "sous module")
        self.git("commit", "-qm", "sous-module")
        self.assertIn("sous module", self.git("submodule", "status"))
        self.git("clone", "-q", "--no-local", "--filter=blob:none", "--no-checkout", url, str(clone))
        self.assertIn("?", self.git("rev-list", "--objects", "--missing=print", "HEAD", cwd=clone))
        self.git("checkout", "-q", "main", cwd=clone)
        self.assertEqual((clone / "a.txt").read_bytes(), b"un\n")

    def test_remote_failure_is_masked(self):
        self.git("remote", "add", "origin", f"http://{S}@127.0.0.1:1/r.git?private_token={S}")
        code, out, err = run(["git", "fetch", "origin"], cwd=self.repo)
        self.assertNotEqual(code, 0)
        self.assertTrue(err)
        self.assertNotIn(S, out + err + self.git("remote", "-v"))

    def test_lanes_masks_git_errors(self):
        self.git("remote", "add", "origin", f"http://{S}@127.0.0.1:1/r.git")
        script = (
            "import sys,lanes\ntry: lanes.git(*sys.argv[1:])\n"
            "except Exception as e: print(type(e).__name__,e,getattr(e,'stderr',''))\n"
        )
        done = subprocess.run(  # noqa: S603
            [sys.executable, "-B", "-c", script, "ls-remote", f"http://{S}@127.0.0.1:1/r.git"],
            cwd=self.repo,
            capture_output=True,
            env=os.environ | {"PYTHONPATH": str(lanes.HERE)},
        )
        text = (done.stdout + done.stderr).decode("utf-8", "replace")
        self.assertIn("CalledProcessError", text)
        self.assertNotIn(S, text)


class Ownership(Corpus):
    def test_claims(self):
        path = self.add("lot un")
        claim(self.repo, path, "claude", "P23")
        claim(self.repo, path, "claude")
        with self.assertRaisesRegex(PermissionError, "claude"):
            claim(self.repo, path, "codex")
        with self.assertRaises(PermissionError):
            release(path, path, "codex")
        for bad in (("claude; rm", path), ("codex", self.base)):
            with self.assertRaises(ValueError):
                claim(self.repo, bad[1], bad[0])
        release(path, path, "claude")
        release(path, path, "claude")
        claim(path, path, "codex")
        worktree._file(self.repo, "worktree", path).write_text("[")
        with self.assertRaisesRegex(PermissionError, "inconnu"):
            claim(self.repo, path, "codex")

    def test_only_one_agent_wins(self):
        path, barrier = self.add("course"), threading.Barrier(6)

        def attempt(i):
            barrier.wait()
            try:
                claim(self.repo, path, f"agent{i}")
                return 1
            except PermissionError:
                return 0

        with ThreadPoolExecutor(6) as pool:
            self.assertEqual(sum(pool.map(attempt, range(6))), 1)

    def test_write_lock(self):
        target = self.repo / "a.txt"
        with write_lock(self.repo, target, "claude"):
            with self.assertRaisesRegex(PermissionError, "claude"), write_lock(self.repo, target, "codex"):
                self.fail("double écriture")
            with write_lock(self.repo, self.repo / "b.txt", "codex"):
                pass
        with self.assertRaises(ZeroDivisionError), write_lock(self.repo, target, "codex"):
            raise ZeroDivisionError
        with write_lock(self.repo, target, "claude"):
            pass

    def test_overlaps(self):
        one, two = self.add("un"), self.add("deux")
        self.assertEqual(overlaps(self.repo, "main"), {"partages": [], "illisibles": []})
        self.put("a.txt", "1\n", one)
        self.put("Neuf.txt", "1\n", one)
        self.put("a.txt", "2\n", two)
        self.put("neuf.txt", "2\n", two)
        self.git("commit", "-qam", "deux", cwd=two)
        self.assertEqual([x["fichier"] for x in overlaps(self.repo)["partages"]], ["Neuf.txt"])
        found = overlaps(self.repo, "main")["partages"]
        self.assertEqual(
            [(x["fichier"], x["worktrees"]) for x in found],
            [("Neuf.txt", ["deux", "un"]), ("a.txt", ["deux", "un"])],
        )
        shutil.rmtree(two)
        self.assertEqual(overlaps(self.repo)["illisibles"], ["deux"])


class Cleanup(Corpus):
    def ready(self, name="lot", *args):
        path = self.add(name, *args)
        claim(self.repo, path, "claude")
        return path

    def test_clean_worktree_is_reported_but_kept(self):
        path = self.ready()
        self.assertEqual(self.blocks(path), [])
        self.assertTrue(path.is_dir())
        self.assertIn(
            ("a_verifier", "commits non publiés, conservés par la branche locale"),
            list(cleanup_check(self.repo, path, "claude")),
        )

    def test_unknown_main_and_foreign(self):
        self.assertEqual(self.blocks(self.base), ["worktree inconnu de ce dépôt"])
        self.assertIn("worktree principal", self.blocks(self.repo))
        path = self.add("libre")
        self.assertEqual(self.blocks(path), ["aucun propriétaire déclaré"])
        claim(self.repo, path, "codex")
        self.assertEqual(self.blocks(path), ["réservé par codex"])

    def test_unsaved_work(self):
        path = self.ready()
        self.put(".gitignore", "*.env\n", path)
        self.put("local.env", "X=1\n", path)
        self.put("a.txt", "modifié\n", path)
        self.assertEqual(self.blocks(path), ["2 fichier(s) non enregistré(s)"])
        self.assertTrue(any("ignoré" in x[1] for x in cleanup_check(self.repo, path, "claude")))
        self.assertEqual((path / "a.txt").read_bytes(), "modifié\n".encode())

    def test_detached_commits_locks_and_pending_operations(self):
        path = self.ready("détaché", "--detach")
        self.assertEqual(self.blocks(path), [])
        self.git("commit", "-q", "--allow-empty", "-m", "orphelin", cwd=path)
        self.assertEqual(self.blocks(path), ["commits détachés, sans branche"])
        self.git("worktree", "lock", str(path))
        folder = Path(self.git("rev-parse", "--absolute-git-dir", cwd=path).strip())
        (folder / "index.lock").touch()
        (folder / "modules").mkdir()
        found = self.blocks(path)
        for text in ("verrouillé", "index.lock", "sous-modules"):
            self.assertTrue(any(text in x for x in found), found)

    def test_missing_or_broken_folder(self):
        path = self.ready()
        with mock.patch.object(worktree, "changed", side_effect=RuntimeError):
            self.assertEqual(self.blocks(path), ["état Git illisible"])
        with mock.patch.object(worktree, "links", side_effect=OSError):
            self.assertEqual(self.blocks(path), ["arborescence illisible"])
        shutil.rmtree(path)
        self.assertEqual(self.blocks(path), ["dossier absent : disque démonté ou déplacé ?"])

    def test_links(self):
        path = self.ready()
        outside = self.base / "partagé"
        outside.mkdir()
        self.put("précieux.txt", "x", outside)
        try:
            (path / "interne").symlink_to(path / "a.txt")
            (path / "externe").symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("lien symbolique indisponible")
        self.assertEqual(
            sorted(worktree.links(path)), [("lien", "externe", True), ("lien", "interne", False)]
        )
        self.assertIn("lien vers l'extérieur : externe", self.blocks(path))
        self.assertTrue((outside / "précieux.txt").exists())

    @unittest.skipUnless(os.name == "nt", "jonctions propres à Windows")
    def test_real_junction(self):
        path = self.ready()
        outside = self.base / "partagé"
        outside.mkdir()
        subprocess.run(  # noqa: S603
            ["cmd", "/c", "mklink", "/J", str(path / "jonction"), str(outside)],  # noqa: S607
            check=True,
            capture_output=True,
        )
        self.assertEqual(list(worktree.links(path)), [("jonction", "jonction", True)])
        self.assertIn("jonction vers l'extérieur : jonction", self.blocks(path))

    def test_simulated_junction_and_mount(self):
        path = self.ready()
        (path / "vide").mkdir()
        with mock.patch.object(
            worktree, "is_junction", side_effect=lambda info: worktree.stat.S_ISDIR(info.st_mode)
        ):
            self.assertIn("jonction", [x[0] for x in worktree.links(path)])
        with mock.patch.object(worktree.os.path, "ismount", return_value=True):
            self.assertIn(("montage", "vide", True), list(worktree.links(path)))

    def test_active_process(self):
        path = self.ready()
        if worktree._busy(path) is None:
            self.assertTrue(any("non vérifiables" in x[1] for x in cleanup_check(self.repo, path, "claude")))
            return
        with subprocess.Popen([sys.executable, "-c", "input()"], cwd=path, stdin=subprocess.PIPE) as process:
            self.assertEqual(self.blocks(path), ["1 processus actif(s) dans le dossier"])
            process.communicate(b"\n")
        with mock.patch.object(worktree.Path, "exists", return_value=False):
            self.assertIsNone(worktree._busy(path))


class Command(Corpus):
    def call(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            code = worktree.main([*args, "--root", str(self.repo)])
        return code, json.loads(out.getvalue() or "null")

    def test_command(self):
        path = str(self.add("lot"))
        self.assertEqual(self.call("claim", path, "--agent", "claude"), (0, {"ok": True}))
        self.assertEqual([x["agent"] for x in self.call("list")[1]], [None, "claude"])
        self.assertEqual(self.call("claim", path, "--agent", "codex")[0], 2)
        self.assertEqual(self.call("overlaps")[0], 0)
        code, report = self.call("check", path, "--agent", "claude")
        self.assertEqual(
            (code, report["nettoyage_possible"], report["suppression_effectuee"]), (0, True, False)
        )
        self.assertEqual(self.call("check", path, "--agent", "codex")[0], 1)
        self.assertEqual(self.call("release", path, "--agent", "claude")[0], 0)
        with self.assertRaises(SystemExit):
            self.call("check", path)


if __name__ == "__main__":
    unittest.main()
