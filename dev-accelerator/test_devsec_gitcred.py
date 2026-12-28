"""Dépôts Git jetables et identifiants factices, serveur limité à la boucle locale."""

import contextlib
import http.server
import io
import json
import os
import re
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from devsec import gitcred
from devsec.gitcred import audit, decide, forbidden, safe_git, url_reasons

S = "Zq7" + "fAkE0" * 5


class Refuse(http.server.BaseHTTPRequestHandler):
    """Serveur local qui répond 401 à tout : reproduit l'échec du téléchargement paresseux."""

    hits = 0

    def do_GET(self):
        Refuse.hits += 1
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="essai"')
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_POST = do_GET

    def log_message(self, *_):
        pass


class Lab(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        (self.root / "gitconfig").write_text(
            "[user]\n\tname = t\n\temail = t@example.invalid\n"
            '[protocol "file"]\n\tallow = always\n[core]\n\tautocrlf = false\n'
        )
        self.env = mock.patch.dict(
            os.environ,
            {
                "GIT_CONFIG_GLOBAL": str(self.root / "gitconfig"),
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_TERMINAL_PROMPT": "0",
            },
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        self.repo = self.root / "Dépôt été"
        self.git("init", "-q", "-b", "main", str(self.repo), cwd=self.root)
        (self.repo / "a.txt").write_text("un\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "un")

    def git(self, *args, cwd=None):
        return subprocess.run(  # noqa: S603
            ["git", *args],  # noqa: S607
            cwd=cwd or self.repo,
            check=True,  # noqa: S603, S607
            capture_output=True,
        ).stdout.decode()

    def config(self, *args):
        self.git("config", *args)

    def reasons(self, root=None):
        report = audit(root or self.repo)
        self.assertNotIn(S, json.dumps(report) + gitcred.markdown(report))
        return [x["motif"] for x in report["constats"] if x["gravite"] == gitcred.BLOCK]


class Urls(unittest.TestCase):
    def test_refused(self):
        for url in (
            f"https://{S}@h/r.git",
            f"http://u:{S}@h/r",
            f"https://h/r?private_token={S}",
            f"https://h/r?{S}",
            f"https://h/r#{S}",
            f"ssh://u:{S}@h/r",
            f"//{S}@h/r",
            f"https::https://{S}@h/r",
            f"http::{S}@h/r.git",
            "ext::sh -c x",
            f"https%3A%2F%2F{S}%40h/r".replace("%3A%2F%2F", "://"),
            f"https://{S}/x@h/r",
        ):
            with self.subTest(url):
                self.assertTrue(url_reasons(url))
                self.assertNotIn(S, " ".join(url_reasons(url)))

    def test_accepted(self):
        for url in (
            "https://github.com/o/r.git",
            "git@github.com:o/r.git",
            "ssh://git@h/r",
            "../r",
            "/srv/r.git",
            r"C:\Dépôts\r",
            "file:///srv/r",
            "https://h/dossier%20accentu%C3%A9/r",
        ):
            with self.subTest(url):
                self.assertEqual(url_reasons(url), [])


class Audit(Lab):
    def test_clean_repository(self):
        self.config("remote.origin.url", "https://github.com/o/r.git")
        self.config("credential.helper", "manager")
        report = audit(self.repo)
        self.assertTrue(report["conforme"], report)
        self.assertEqual(
            (report["remotes"], report["assistants"], report["worktrees"]), (["origin"], ["manager"], 1)
        )
        self.assertIn("Conforme : oui", gitcred.markdown(report))

    def test_every_configuration_place(self):
        for key, value in (
            ("remote.origin.url", f"https://{S}@h/r"),
            ("remote.origin.pushurl", f"https://u:{S}@h/r"),
            (f"url.https://{S}@h/.insteadOf", "https://h/"),
            ("submodule.x.url", f"https://h/r?{S}"),
            ("http.https://h/.extraheader", f"AUTHORIZATION: basic {S}"),
            ("http.proxy", f"http://u:{S}@p"),
            ("branch.main.remote", f"https://{S}@h/r"),
            ("lfs.token", S),
            ("credential.helper", f"!f() {{ echo password={S}; }}; f"),
        ):
            with self.subTest(key.replace(S, "…")):
                self.config(key, value)
                self.assertEqual(len(self.reasons()), 1)
                self.config("--unset-all", key)
        self.assertEqual(self.reasons(), [])

    def test_global_include_gitmodules_and_store(self):
        (self.root / "inclus").write_text(f'[remote "x"]\n\turl = https://{S}@h/r\n')
        self.config("--global", "include.path", str(self.root / "inclus"))
        self.config("--global", "credential.helper", "store --file /tmp/x")
        (self.repo / ".gitmodules").write_text(f'[submodule "s"]\n\tpath = s\n\turl = https://u:{S}@h/r\n')
        report = audit(self.repo)
        self.assertEqual(len(self.reasons()), 2)
        self.assertEqual({x["portee"] for x in report["constats"]}, {"global", "submodule"})
        self.assertTrue(any("store" in x["motif"] for x in report["constats"]))

    def test_real_submodule_worktree_and_history(self):
        other = self.root / "autre"
        self.git("clone", "-q", str(self.repo), str(other), cwd=self.root)
        self.git("submodule", "--quiet", "add", str(other), "sous module")
        self.git("worktree", "add", "-q", str(self.root / "wt"))
        self.git(
            "config",
            "-f",
            str(next((self.repo / ".git/modules").rglob("config"))),
            "remote.origin.url",
            f"https://{S}@h/r",
        )
        (self.repo / ".git/FETCH_HEAD").write_text(f"abc\t\tbranch 'main' of https://h/r?token={S}\n")
        report = audit(self.root / "wt")
        self.assertEqual((report["worktrees"], report["sous_modules"]), (2, 1))
        self.assertEqual(
            sorted(self.reasons(self.root / "wt")),
            ["identifiant dans l'historique local", "identifiant dans le segment utilisateur"],
        )

    def test_not_a_repository(self):
        with self.assertRaises(OSError):
            audit(self.root)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(gitcred.main(["audit", str(self.root)]), 2)
        (self.repo / ".git/config").write_text(f'[remote "{S}\n')
        with self.assertRaises(OSError) as stop:
            audit(self.repo)
        self.assertNotIn(S, str(stop.exception))
        with mock.patch("shutil.which", return_value=None), self.assertRaises(FileNotFoundError):
            list(gitcred.entries(self.repo))


class Policy(Lab):
    def test_destructive_commands(self):
        for text in (
            "push --force",
            "push -f origin x",
            "push origin +main",
            "push origin :main",
            "push --force-with-lease",
            "push --mirror",
            "push -d origin x",
            "reset --hard HEAD~1",
            "-C x reset --hard",
            "clean -fdx",
            "clean --force",
            "worktree remove --force x",
            "branch -D x",
            "checkout .",
            "checkout -- .",
            "restore .",
            "stash drop",
            "stash clear",
            "reflog expire --all",
            "filter-branch x",
            "-c a=b push -uf origin x",
        ):
            with self.subTest(text):
                self.assertTrue(forbidden(text.split()))
        for text in (
            "push origin main",
            "push -u origin x",
            "reset",
            "reset --soft HEAD~1",
            "clean -n",
            "clean -nfd",
            "status",
            "worktree remove x",
            "branch -d x",
            "checkout main",
            "restore a.txt",
            "stash list",
            "reflog",
            "",
            "-C x",
        ):
            with self.subTest(text):
                self.assertIsNone(forbidden(text.split()))

    def test_decision(self):
        self.assertIsNone(decide(self.repo, ["fetch"]))
        self.assertIsNone(decide(self.root, ["clone", "https://h/r"]))
        self.assertTrue(decide(self.repo, ["clone", f"https://{S}@h/r"]))
        self.assertTrue(decide(self.repo, ["-c", f"http.extraheader=Authorization: Bearer {S}", "fetch"]))
        self.assertTrue(decide(self.root, ["fetch"]))
        self.assertIsNone(decide(self.root, ["status"]))
        self.config("remote.origin.url", f"https://{S}@h/r")
        self.assertTrue(decide(self.repo, ["fetch"]))
        self.assertIsNone(decide(self.repo, ["status"]))
        code, out, err = safe_git(self.repo, ["push", "--force"])
        self.assertEqual((code, out), (3, ""))
        self.assertIn("REFUSÉ", err)

    def test_partial_clone_error_never_leaks(self):
        """Conditions de GHSA-wmqp-mjqx-wrvr : Git seul divulgue, safe_git non."""
        for i in range(3):
            (self.repo / "a.txt").write_text(f"version {i}\n" * 50)
            self.git("commit", "-qam", str(i))
        self.config("uploadpack.allowFilter", "true")
        partial = self.root / "partiel"
        self.git(
            "clone",
            "-q",
            "--no-local",
            "--filter=blob:none",
            "--no-checkout",
            self.repo.as_uri(),
            str(partial),
            cwd=self.root,
        )
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Refuse)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_address[1]
        leaked = []
        for url in (
            f"http://{S}@127.0.0.1:{port}/r.git",
            f"http://127.0.0.1:1/r.git?private_token={S}",
            f"http://127.0.0.1:1/r.git#{S}",
        ):
            self.git("config", "remote.origin.url", url, cwd=partial)
            env = os.environ | {"GIT_ASKPASS": "", "SSH_ASKPASS": "", "no_proxy": "*"}
            raw = subprocess.run(
                ["git", "-c", "credential.helper=", "diff", "HEAD~1", "HEAD"],  # noqa: S607
                cwd=partial,
                capture_output=True,
                env=env,
            )
            self.assertNotEqual(raw.returncode, 0)
            leaked.append(S.encode() in raw.stderr)
            self.assertNotIn(S, gitcred.redact_git(raw.stderr))
            before = Refuse.hits
            code, out, err = safe_git(partial, ["diff", "HEAD~1", "HEAD"])
            self.assertNotEqual(code, 0)
            self.assertNotIn(S, out + err)
            version = tuple(map(int, re.findall(r"\d+", self.git("version"))[:2]))
            if version >= (2, 45):
                self.assertEqual(Refuse.hits, before, "une lecture a contacté le réseau")
            self.assertTrue(audit(partial)["precondition_ghsa_wmqp"])
        self.assertTrue(all(leaked), "le témoin non masqué doit divulguer le jeton factice")

    def test_command(self):
        self.config("remote.origin.url", f"https://{S}@h/r")
        out, err, cwd = io.StringIO(), io.StringIO(), os.getcwd()
        try:
            os.chdir(self.repo)
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.assertEqual(gitcred.main(["audit"]), 1)
                self.assertEqual(gitcred.main(["audit", "--markdown"]), 1)
                self.assertEqual(gitcred.main(["run", "--", "remote", "-v"]), 3)
                self.assertEqual(gitcred.main(["run", "log", "--oneline"]), 0)
        finally:
            os.chdir(cwd)
        self.assertNotIn(S, out.getvalue() + err.getvalue())


if __name__ == "__main__":
    unittest.main()
