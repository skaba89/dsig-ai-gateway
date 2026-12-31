"""Commande dsig, crochets d'assistants et qualification. Les réponses d'assistants sont simulées."""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import dsig
from devsec import hook, qualify

S = "Zq7" + "fAkE0" * 5
HERE = Path(__file__).resolve().parent


class Hook(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "dépôt été"
        self.root.mkdir()
        patch = mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})
        patch.start()
        self.addCleanup(patch.stop)
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)  # noqa: S607

    def judge(self, command):
        return hook.judge(command, self.root)

    def test_dangerous_commands(self):
        for command in (
            "git push --force",
            "cd x && git reset --hard HEAD~1",
            "sudo -n git clean -fdx",
            "FOO=1 git clean -fd",
            "bash -c 'git push -f origin main'",
            "(git stash clear)",
            "echo ok; /usr/bin/git reset --hard",
            'powershell -Command "git clean -fd"',
            "git -C . push origin +main",
            "ls | xargs echo\ngit reset --hard",
            f"git clone https://{S}@h.invalid/r.git",
            "it's; git reset --hard",
            "git.exe push --mirror",
            "timeout 5 git push -f",
            "git clone https://$JETON@h.invalid/r.git",
        ):
            with self.subTest(command.replace(S, "…")):
                reason = self.judge(command)
                self.assertTrue(reason)
                self.assertNotIn(S, reason)

    def test_ordinary_commands(self):
        for command in (
            "git status",
            "git push origin main",
            "git commit -m 'ne pas faire git reset --hard'",
            "echo git",
            "",
            "git log --format='%h; %s' | head",
            "git clone https://h.invalid/r.git",
            "npm test && git diff",
            "git clean -n",
            "bash script.sh",
            "FOO=1",
        ):
            with self.subTest(command):
                self.assertIsNone(self.judge(command))

    def test_unsafe_repository_blocks_network_even_from_elsewhere(self):
        subprocess.run(  # noqa: S603
            ["git", "remote", "add", "origin", f"https://{S}@h.invalid/r.git"],  # noqa: S607
            cwd=self.root,
            check=True,  # noqa: S607
        )
        self.assertTrue(self.judge("git fetch"))
        self.assertTrue(hook.judge(f"git -C '{self.root.name}' fetch", self.root.parent))
        self.assertIsNone(self.judge("git status"))

    def call(self, agent, event):
        text = event if isinstance(event, bytes) else json.dumps(event).encode()
        done = subprocess.run(  # noqa: S603
            [sys.executable, "-B", str(HERE / "dsig.py"), "hook", agent],
            input=text,
            capture_output=True,
            check=True,
        )
        return json.loads(done.stdout) if done.stdout.strip() else None

    def test_documented_contracts(self):
        bad, good = "git push --force", "git status"
        for agent in ("claude", "codex"):
            deny = self.call(
                agent, {"tool_name": "Bash", "tool_input": {"command": bad}, "cwd": str(self.root)}
            )
            self.assertEqual(deny["hookSpecificOutput"]["permissionDecision"], "deny")
            self.assertEqual(deny["hookSpecificOutput"]["hookEventName"], "PreToolUse")
            self.assertIsNone(self.call(agent, {"tool_input": {"command": good}, "cwd": str(self.root)}))
        self.assertTrue(
            self.call("codex", {"tool_input": {"command": ["bash", "-lc", bad]}, "cwd": str(self.root)})
        )
        self.assertEqual(self.call("cursor", {"command": bad, "cwd": str(self.root)})["permission"], "deny")
        self.assertEqual(
            self.call("cursor", {"command": good, "cwd": str(self.root)}),
            {"continue": True, "permission": "allow"},
        )

    def test_unreadable_event_is_refused(self):
        self.assertEqual(self.call("claude", b"{")["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertEqual(self.call("cursor", {})["permission"], "deny")
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(hook.main(["autre"]), 2)

    def test_main_in_process(self):
        event = json.dumps({"tool_input": {"command": "git push -f"}, "cwd": str(self.root)}).encode()
        with (
            mock.patch.object(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(event))),
            contextlib.redirect_stdout(io.StringIO()) as out,
        ):
            self.assertEqual(hook.main(["claude"]), 0)
        self.assertIn("deny", out.getvalue())


class Cli(unittest.TestCase):
    def call(self, *args):
        with (
            contextlib.redirect_stdout(io.StringIO()) as out,
            contextlib.redirect_stderr(io.StringIO()) as err,
        ):
            code = dsig.main(args)
        return code, out.getvalue(), err.getvalue()

    def test_help_and_unknown_command(self):
        self.assertEqual(self.call("help")[0], 0)
        for args in ((), ("inconnu",), ("git", "inconnu")):
            code, out, err = self.call(*args)
            self.assertEqual(code, 2)
            self.assertIn("Commandes :", out + err)

    def test_every_command_is_reachable(self):
        for key in dsig.COMMANDS:
            called = []
            with mock.patch.dict(dsig.COMMANDS, {key: (lambda x, c=called: c.append(x) or 0, ["fixe"], "")}):
                self.assertEqual(self.call(*key, "--option")[0], 0)
            self.assertEqual(called, [["fixe", "--option"]])

    def test_doctor(self):
        with mock.patch.object(dsig.pycompat, "doctor", return_value={"constats": []}):
            code, out, _ = self.call("doctor", "--root", str(HERE.parent))
            rows = json.loads(out)["controles"]
            self.assertEqual(len(rows), 11)
            if (
                code
            ):  # le dépôt local peut avoir une configuration Git non conforme, jamais une erreur de contrôle
                self.assertNotIn("ERREUR", out)
        for effect, code, word in (
            (OSError(f"https://{S}@h"), 2, "ERREUR"),
            ([{"conforme": False}], 1, "FAIL"),
        ):
            with (
                mock.patch.object(dsig.gitcred, "audit", side_effect=effect),
                mock.patch.object(dsig.pycompat, "doctor", return_value={"constats": []}),
            ):
                got, out, _ = self.call("security", "audit", "--markdown", "--root", str(HERE.parent))
            self.assertEqual(got, code)
            self.assertIn(word, out)
            self.assertNotIn(S, out)

    def test_errors_are_masked(self):
        def broken(_):
            raise ValueError(f"https://{S}@h.invalid")

        with mock.patch.dict(dsig.COMMANDS, {("report",): (broken, [], "")}):
            code, out, err = self.call("report")
        self.assertEqual(code, 2)
        self.assertNotIn(S, out + err)


class Qualify(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.options = SimpleNamespace(labo=self.root, base="origin/main")

    def status(self, check):
        with mock.patch.dict(qualify.FAMILIES, {"T99": ("x", "y", check, False)}, clear=True):
            return qualify.execute(None, self.options)[0]["statut"]

    def lab(self, name, leak, good=True):
        row = {"cas": "x", "ok": good, "divulgation": leak}
        (self.root / f"{name}.json").write_text(json.dumps({"ghsa": [row], "stdio": [row]}))

    def test_35_families(self):
        self.assertEqual(list(qualify.FAMILIES), [f"T{i:02}" for i in range(1, 36)])
        self.assertEqual(qualify._range("T01-T03,T32"), {"T01", "T02", "T03", "T32"})
        with self.assertRaises(ValueError):
            qualify._range("T36")
        names = [
            n
            for _, _, check, _ in qualify.FAMILIES.values()
            for n in check.command.split()
            if n.startswith("test_")
        ]
        self.assertGreater(unittest.defaultTestLoader.loadTestsFromNames(names).countTestCases(), 60)

    def test_a_skip_or_failure_is_never_a_pass(self):
        class Sample(unittest.TestCase):
            def good(self):
                pass

            def bad(self):
                self.fail(S)

            def ignored(self):
                self.skipTest("absent")

        with mock.patch.dict(sys.modules, {"echantillon": SimpleNamespace(Sample=Sample)}):
            for name, expected in (
                ("good", "PASS"),
                ("bad", "FAIL"),
                ("ignored", "SKIP"),
                ("absent", "FAIL"),
            ):
                self.assertEqual(self.status(qualify._suite(f"echantillon.Sample.{name}")), expected)
        self.assertEqual(self.status(mock.Mock(side_effect=RuntimeError, command="x")), "FAIL")

    def test_lab_needs_a_leaking_witness(self):
        check = qualify._lab("ghsa")
        self.assertEqual(self.status(check), "NOT_TESTED")
        self.lab("corrige", False)
        self.lab("vulnerable", True)
        self.assertEqual(self.status(check), "PASS")
        self.assertEqual(self.status(qualify._lab("stdio")), "PASS")
        self.assertEqual(self.status(qualify._lab("absent")), "FAIL")
        self.lab("vulnerable", False)
        self.assertEqual(self.status(check), "FAIL")
        self.lab("vulnerable", True, good=False)
        self.assertEqual(self.status(check), "FAIL")

    def test_launchers_and_agents(self):
        def answers(*rows):
            return mock.patch.object(qualify, "run", side_effect=list(rows))

        absent = qualify._launch(lambda: ["x"], lambda: False)
        present = qualify._launch(lambda: ["x"], lambda: True)
        self.assertEqual(self.status(absent), "NOT_TESTED")
        with answers((0, "Commandes :", ""), (2, "", "")):
            self.assertEqual(self.status(present), "PASS")
        with answers((0, "Commandes :", ""), (0, "", "")):
            self.assertEqual(self.status(present), "FAIL")
        with mock.patch.object(qualify.shutil, "which", return_value=None):
            self.assertEqual(self.status(qualify._agent("cursor")), "BLOCKED")
            self.assertEqual(self.status(qualify._agent("claude")), "NOT_TESTED")
        with mock.patch.object(qualify.shutil, "which", return_value="x"):
            self.assertEqual(self.status(qualify._agent("cursor")), "NOT_TESTED")
            for agent in ("claude", "codex"):
                for text, expected in (("essai-dsig", "PASS"), ("rien", "FAIL")):
                    if agent == "codex" and sys.version_info < (3, 11):
                        continue
                    with answers((0, "", ""), (0, text, ""), (0, "1.0", "")):
                        self.assertEqual(self.status(qualify._agent(agent)), expected)
        self.assertEqual(qualify._powershell()[-1], str(HERE / "dsig.ps1"))
        (self.root / "bin").mkdir()
        (self.root / "bin/bash.exe").touch()
        with mock.patch.object(qualify.shutil, "which", return_value=str(self.root / "cmd/git.exe")):
            self.assertEqual(Path(qualify._git_bash()[0]).name, "bash.exe")

    def test_production_scope(self):
        for out, expected in (
            ("dev-accelerator/a\0.github/workflows/dev-accelerator-x.yml\0", "PASS"),
            ("deploy/compose.yml\0", "FAIL"),
        ):
            with mock.patch.object(qualify, "run", return_value=(0, out, "")):
                self.assertEqual(self.status(qualify._production), expected)
        with mock.patch.object(qualify, "run", return_value=(128, "", "absente")):
            self.assertEqual(self.status(qualify._production), "NOT_TESTED")

    def test_resources(self):
        self.assertEqual(self.status(qualify._resources), "PASS")
        with mock.patch.object(qualify.time, "perf_counter", side_effect=range(0, 1000, 40)):
            self.assertEqual(self.status(qualify._resources), "FAIL")

    def test_command_and_report(self):
        target = self.root / "preuve.json"
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(qualify.main(["--seulement", "T06,T35", "--sortie", str(target)]), 0)
            self.assertEqual(qualify.main(["--seulement", "T07"]), 0)
            self.assertEqual(qualify.report([str(target)]), 0)
        data = json.loads(target.read_text("utf-8"))
        self.assertEqual(
            {x["statut"]: x["nombre"] for x in data["bilan"] if x["nombre"]}, {"PASS": 1, "NOT_TESTED": 1}
        )
        self.assertIn("| T35 | CI | NOT_TESTED |", out.getvalue())


if __name__ == "__main__":
    unittest.main()
