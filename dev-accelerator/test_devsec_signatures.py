"""Signatures et mises à jour : clés GPG jetables, paquets inoffensifs, aucune clé réelle."""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from datetime import date
from hashlib import sha256
from pathlib import Path
from unittest import mock

from devsec import signatures, signing_keys, updates
from devsec.signatures import FAIL, PASS, UNKNOWN

TODAY = date(2026, 12, 30)
GOOD = b"paquet d'essai inoffensif, version 2.0\n"


def key(mark, **changes):
    return (
        dict.fromkeys(signing_keys.FIELDS)
        | {
            "key_id": "essai",
            "editeur": "Éditeur fictif",
            "produit": "Essai",
            "type": "gpg",
            "empreinte": mark,
            "source": "https://example.invalid/cle",
            "statut": "TRUSTED",
            "verifie_le": "2026-12-01",
            "approuve_par": "Mariama Diallo",
            "preuve": "essai",
        }
        | changes
    )


def table(*keys):
    return {"schema": 1, "keys": list(keys)}


class Gpg(unittest.TestCase):
    """Vrai gpg, vraies signatures. Trois clés jetables : valable, expirée, révoquée."""

    @classmethod
    def setUpClass(cls):
        if not shutil.which("gpg"):
            raise unittest.SkipTest("gpg absent")
        cls.folder = Path(tempfile.mkdtemp(prefix="k"))
        cls.home = cls.folder / "h"
        cls.home.mkdir(mode=0o700)
        cls.artifact = cls.folder / "paquet été.zip"
        cls.artifact.write_bytes(GOOD)
        past = ["--faked-system-time", "20200101T000000"]
        # L'heure simulée repart à chaque appel : signer plus tard, sinon la clé semble « créée dans le futur ».
        later = ["--faked-system-time", "20200101T010000"]
        cls.marks = {}
        for name, options, expire in (("ok", [], "2d"), ("vieille", past, "1d"), ("retiree", [], "2d")):
            cls.gpg(*options, "--quick-gen-key", f"{name}@example.invalid", "ed25519", "sign", expire)
            out = cls.gpg("--with-colons", "--list-keys", f"{name}@example.invalid").decode()
            cls.marks[name] = next(x.split(":")[9] for x in out.splitlines() if x.startswith("fpr"))
            target = cls.folder / f"{name}.sig"
            sign = ["-u", cls.marks[name], "-o", cls.place(target), "-b", cls.place(cls.artifact)]
            cls.gpg(*(options and later), *sign)
        revocation = (cls.home / "openpgp-revocs.d" / f"{cls.marks['retiree']}.rev").read_text("utf-8")
        ready = cls.folder / "revocation.asc"
        ready.write_text(revocation.replace(":-----BEGIN", "-----BEGIN"), encoding="utf-8")
        cls.gpg("--import", cls.place(ready))
        for name, mark in cls.marks.items():
            cls.gpg("-o", cls.place(cls.folder / f"{name}.pub"), "--export", mark)

    @staticmethod
    def place(path):
        return signatures._slash(path)

    @classmethod
    def gpg(cls, *args):
        base = ["gpg", "--homedir", cls.place(cls.home), "--batch", "--yes", "--pinentry-mode", "loopback"]
        done = subprocess.run([*base, "--passphrase", "", *args], capture_output=True, timeout=60)  # noqa: S603
        if done.returncode:
            raise unittest.SkipTest("gpg inutilisable ici : " + done.stderr.decode("utf-8", "replace")[-200:])
        return done.stdout

    @classmethod
    def tearDownClass(cls):
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(  # noqa: S603
                ["gpgconf", "--homedir", cls.place(cls.home), "--kill", "all"],  # noqa: S607
                capture_output=True,
                timeout=30,
            )
        shutil.rmtree(cls.folder, ignore_errors=True)

    def check(self, name="ok", artifact=None, registry=None, public=None, **claim):
        signature = {
            "type": "gpg",
            "fichier": self.folder / f"{name}.sig",
            "cle": self.folder / f"{public or name}.pub",
        }
        registry = table(key(self.marks[name])) if registry is None else registry
        return signatures.verify(artifact or self.artifact, {"signature": signature} | claim, registry, TODAY)

    def test_valid_signature(self):
        report = self.check(sha256=sha256(GOOD).hexdigest())
        self.assertTrue(signatures.accepted(report), report)
        self.assertEqual(report["signataire"], self.marks["ok"].lower())
        self.assertEqual(self.check()["integrite"], PASS)

    def test_modified_package(self):
        other = self.folder / "altéré.zip"
        other.write_bytes(GOOD + b"x")
        report = self.check(artifact=other, sha256=sha256(GOOD).hexdigest())
        self.assertEqual((report["integrite"], report["authenticite"]), (FAIL, FAIL))
        self.assertFalse(signatures.accepted(report))

    def test_unknown_key(self):
        report = self.check(registry=table())
        self.assertEqual((report["authenticite"], report["confiance"]), (PASS, UNKNOWN))
        report = self.check(public="retiree")
        self.assertEqual((report["authenticite"], report["signataire"]), (UNKNOWN, None))

    def test_expired_key(self):
        report = self.check("vieille")
        self.assertEqual(report["authenticite"], FAIL)
        self.assertFalse(signatures.accepted(report))
        registry = table(key(self.marks["ok"], expire_le="2026-12-01"))
        self.assertEqual(self.check(registry=registry)["confiance"], FAIL)

    def test_key_revoked_by_its_owner(self):
        report = self.check("retiree")
        self.assertEqual((report["authenticite"], report["revocation"]), (FAIL, FAIL))

    def test_leaked_key_simulation(self):
        """CVE-2026-161333, simulée : la clé a fuité, la signature d'un paquet piégé est donc valide."""
        trap = self.folder / "mise-a-jour.zip"
        trap.write_bytes(b"paquet d'un tiers, inoffensif\n")
        self.gpg("-u", self.marks["ok"], "-o", self.place(self.folder / "piege.sig"), "-b", self.place(trap))
        leaked = table(key(self.marks["ok"], statut="COMPROMISED", revoque_le="2026-12-29", motif="fuite"))
        claim = {
            "signature": {"type": "gpg", "fichier": self.folder / "piege.sig", "cle": self.folder / "ok.pub"}
        }
        before = signatures.verify(trap, claim, table(key(self.marks["ok"])), TODAY)
        self.assertTrue(
            signatures.accepted(before), "sans registre à jour, la signature seule ne protège pas"
        )
        after = signatures.verify(trap, claim, leaked, TODAY)
        self.assertEqual((after["authenticite"], after["revocation"]), (PASS, FAIL))
        self.assertFalse(signatures.accepted(after))
        self.assertEqual(updates.evaluate(component(), candidate(), after, today=TODAY)[0], updates.REVOKED)

    def test_a_retired_subkey_is_refused(self):
        name, own = "double@example.invalid", ["--passphrase", ""]
        self.gpg(*own, "--quick-gen-key", name, "ed25519", "cert,sign", "2d")
        prints = self.gpg("--with-colons", "--list-keys", name).decode().splitlines()
        main = next(x.split(":")[9] for x in prints if x.startswith("fpr"))
        self.gpg(*own, "--quick-add-key", main, "ed25519", "sign", "2d")
        prints = self.gpg("--with-colons", "--list-keys", name).decode().splitlines()
        sub = [x.split(":")[9] for x in prints if x.startswith("fpr")][1]
        for path, args in (("double.pub", ("--export", main)), ("double.sig", ("-b", self.artifact))):
            args = [self.place(x) if isinstance(x, Path) else x for x in args]
            self.gpg("-u", sub + "!", "-o", self.place(self.folder / path), *args)
        good = key(main)
        self.assertTrue(signatures.accepted(self.check("double", registry=table(good))))
        gone = key(sub, key_id="sous", statut="COMPROMISED", revoque_le="2026-12-29", motif="fuite")
        report = self.check("double", registry=table(good, gone))
        self.assertEqual((report["authenticite"], report["revocation"]), (PASS, FAIL))
        self.assertFalse(signatures.accepted(report))

    def test_damaged_inputs(self):
        bad = self.folder / "vide.sig"
        bad.write_bytes(b"rien")
        claim = {"signature": {"type": "gpg", "fichier": bad, "cle": self.folder / "ok.pub"}}
        self.assertNotEqual(signatures.verify(self.artifact, claim, table(), TODAY)["authenticite"], PASS)
        claim["signature"]["cle"] = bad
        self.assertEqual(signatures.verify(self.artifact, claim, table(), TODAY)["authenticite"], UNKNOWN)

    def test_command_line(self):
        path = self.folder / "registre.json"
        path.write_text(json.dumps(table(key(self.marks["ok"]))), encoding="utf-8")
        sums = self.folder / "SHA256SUMS"
        sums.write_text(f"{sha256(GOOD).hexdigest()}  {self.artifact.name}\n", encoding="utf-8")
        args = ["verify", self.artifact, "--type", "gpg", "--signature", self.folder / "ok.sig"]
        args += ["--cle", self.folder / "ok.pub", "--registry", path, "--sommes", sums]
        self.assertEqual(quiet(*args)[0], 0)
        self.assertEqual(quiet("verify", self.artifact, "--registry", path)[0], 1)
        self.assertEqual(quiet("verify", self.folder / "absent", "--registry", path)[0], 2)


def quiet(*args):
    with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
        return updates.main([str(x) for x in args]), out.getvalue()


class Tools(unittest.TestCase):
    """Autres formats : réponses des outils simulées, sauf Authenticode sous Windows."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "a.bin"
        self.path.write_bytes(GOOD)

    def run_with(self, kind, answer, registry=None, **claim):
        with (
            mock.patch.object(signatures.shutil, "which", return_value="outil"),
            mock.patch.object(signatures, "run", return_value=answer) as called,
        ):
            claim = {"signature": {"type": kind} | claim}
            return signatures.verify(self.path, claim, registry or table(), TODAY), called

    def test_digest_alone_proves_no_author(self):
        report = signatures.verify(self.path, {"sha256": sha256(GOOD).hexdigest().upper()}, table(), TODAY)
        self.assertEqual((report["integrite"], report["authenticite"]), (PASS, UNKNOWN))
        self.assertFalse(signatures.accepted(report))
        for wrong in ("0" * 64, "court"):
            self.assertEqual(signatures.verify(self.path, {"sha256": wrong}, table())["integrite"], FAIL)

    def test_checksum_list(self):
        one, two = "a" * 64, "b" * 64
        self.assertEqual(signatures.listed(f"{one}  x.zip\n{two} *./y z.zip\n", "y z.zip"), two)
        self.assertIsNone(signatures.listed(f"{one}  x.zip\n{two}  x.zip\n", "x.zip"))
        self.assertIsNone(signatures.listed(f"{one}  xx.zip\n", "x.zip"))

    def test_sigstore(self):
        claim = {
            "fichier": "lot",
            "identite": "https://example.invalid/w.yml@refs/tags/v2",
            "emetteur": "https://e",
        }
        mark = "https://e|https://example.invalid/w.yml"
        trusted = table(key(mark, type="sigstore"))
        report, called = self.run_with("sigstore", (0, "", ""), trusted, **claim)
        self.assertTrue(signatures.accepted(report), report)
        self.assertIn(f"--certificate-identity={claim['identite']}", called.call_args.args[0])
        mail = claim | {"identite": "release@example.invalid"}
        short = table(key("https://e|release", type="sigstore"))
        report, _ = self.run_with("sigstore", (0, "", ""), short, **mail)
        self.assertEqual((report["authenticite"], report["confiance"]), (PASS, UNKNOWN))
        self.assertEqual(self.run_with("sigstore", (1, "", "none matched"), **claim)[0]["authenticite"], FAIL)
        report, _ = self.run_with("sigstore", (1, "", "dial tcp: no such host"), **claim)
        self.assertEqual(report["authenticite"], UNKNOWN)
        self.assertIn("incomplète", self.run_with("sigstore", (0, "", ""))[0]["motifs"][0])

    def test_authenticode_answers(self):
        for answer, state in (
            ((0, "Valid|AB12\r\n", ""), PASS),
            ((0, "HashMismatch|AB12", ""), FAIL),
            ((0, "NotTrusted|", ""), FAIL),
            ((0, "NotSigned|", ""), UNKNOWN),
            ((1, "", "erreur"), UNKNOWN),
        ):
            with self.subTest(answer):
                self.assertEqual(self.run_with("authenticode", answer)[0]["authenticite"], state)

    def test_powershell_7_modules_are_not_inherited(self):
        with mock.patch.dict(os.environ, {"PSModulePath": "C:/powershell/7/Modules"}):
            _, called = self.run_with("authenticode", (0, "Valid|AB12", ""))
        env = called.call_args.kwargs["env"]
        self.assertNotIn("PSMODULEPATH", {x.upper() for x in env})
        self.assertEqual(env["DSIG_FICHIER"], str(self.path.resolve()))

    @unittest.skipUnless(os.name == "nt", "Windows requis")
    def test_real_authenticode(self):
        system = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        claim = {"signature": {"type": "authenticode"}}
        report = signatures.verify(system, claim, table())
        self.assertEqual((report["authenticite"], report["confiance"]), (PASS, UNKNOWN), report)
        changed = self.path.with_suffix(".exe")
        changed.write_bytes(system.read_bytes()[:-1] + b"\x7f")
        self.assertNotEqual(signatures.verify(changed, claim, table())["authenticite"], PASS)

    def test_missing_tools_and_unknown_formats(self):
        with mock.patch.object(signatures.shutil, "which", return_value=None):
            for kind in signatures.METHODS:
                report = signatures.verify(self.path, {"signature": {"type": kind}}, table())
                self.assertEqual(report["authenticite"], UNKNOWN)
        report = signatures.verify(self.path, {"signature": {"type": "minisign"}}, table())
        self.assertIn("non pris en charge", report["motifs"][0])

    def test_windows_path_for_gpg(self):
        fake = mock.Mock()
        fake.resolve.return_value.as_posix.return_value = "C:/Temp/g x"
        with (
            mock.patch.object(signatures, "Path", return_value=fake),
            mock.patch.object(signatures.os, "name", "nt"),
        ):
            self.assertEqual(signatures._slash("x"), "/c/Temp/g x")


def component(**changes):
    return {
        "id": "essai",
        "categorie": "outil",
        "editeur": "Éditeur fictif",
        "source": "https://example.invalid/essai/",
        "canal": "essai",
        "schema_version": "semver",
        "signature": "gpg",
        "politique": "manuelle",
        "licence": "MIT",
        "permissions": ["lecture"],
        "cout": "aucun",
        "interdites": "< 1.5.0",
        "approbations": [
            {
                "version": "2.0.0",
                "sha256": sha256(GOOD).hexdigest(),
                "approuve_par": "Mariama Diallo",
                "date": "2026-12-01",
                "expire": "2027-06-01",
                "preuve": "essai",
            }
        ],
        "reference": "essai",
    } | changes


def candidate(**changes):
    return {
        "version": "2.0.0",
        "source": "https://example.invalid/essai/v2.zip",
        "licence": "MIT",
        "dependances_auditees": True,
        "permissions": ["lecture"],
        "tests": "PASS",
    } | changes


def report(**changes):
    states = dict.fromkeys(("integrite", "authenticite", "revocation", "confiance"), PASS)
    return {"sha256": sha256(GOOD).hexdigest()} | states | changes


class Policy(unittest.TestCase):
    def judge(self, proposed=None, seen=None, installed=None, **changes):
        proposed = candidate() if proposed is None else proposed
        return updates.evaluate(component(**changes), proposed, seen or report(), installed, TODAY)[0]

    def test_approved(self):
        self.assertEqual(self.judge(), updates.APPROVED)

    def test_source_and_future_approval(self):
        for source in (
            "https://example.invalid/essai-2/v2.zip",
            "https://example.invalid/essai/../autre/v2.zip",
            "https://example.invalid/essai/%2e%2e/autre/v2.zip",
            "https://example.invalid/essai/%3F/../../autre/v2.zip",
            "https://example.invalid/essai/%23/v2.zip",
            "https://example.invalid/essai/%252e%252e/v2.zip",
            "https://example.invalid:x/essai/v2.zip",
            "https://example.invalid.autre.invalid/essai/v2.zip",
            "https://x@example.invalid/essai/v2.zip",
            "http://example.invalid/essai/v2.zip",
            "https://[casse/essai/v2.zip",
            None,
        ):
            with self.subTest(source):
                self.assertEqual(self.judge(candidate(source=source)), updates.QUARANTINED)
        self.assertEqual(self.judge(source="https://example.invalid/essai"), updates.APPROVED)
        port = candidate(source="https://EXAMPLE.invalid:443/essai/v2.zip")
        self.assertEqual(self.judge(port), updates.APPROVED)
        later = component()["approbations"][0] | {"date": "2099-01-01", "expire": "2099-06-01"}
        self.assertEqual(self.judge(approbations=[later]), updates.UNVERIFIED)
        seen = report(authenticite=UNKNOWN, revocation=UNKNOWN, confiance=UNKNOWN)
        self.assertEqual(self.judge(seen=seen, signature=updates.UNSIGNED), updates.APPROVED)

    def test_refusals(self):
        self.assertEqual(self.judge(seen=report(revocation=FAIL)), updates.REVOKED)
        for state in ("integrite", "authenticite"):
            self.assertEqual(self.judge(seen=report(**{state: FAIL})), updates.REJECTED)
        self.assertEqual(self.judge(candidate(version="1.4.0")), updates.REJECTED)
        self.assertEqual(self.judge(installed="2.1.0"), updates.REJECTED)
        self.assertEqual(self.judge(candidate(retour_autorise=True), installed="2.1.0"), updates.APPROVED)
        self.assertEqual(self.judge(installed="1.9.0"), updates.APPROVED)

    def test_quarantine(self):
        self.assertEqual(self.judge(candidate(source="https://miroir.invalid/v2.zip")), updates.QUARANTINED)
        self.assertEqual(self.judge(candidate(permissions=["lecture", "réseau"])), updates.QUARANTINED)

    def test_missing_information(self):
        for change in (
            {"version": None},
            {"licence": "NOASSERTION"},
            {"dependances_auditees": False},
            {"tests": "SKIP"},
        ):
            self.assertEqual(self.judge(candidate(**change)), updates.UNVERIFIED)
        self.assertEqual(self.judge(candidate(source=None)), updates.QUARANTINED)
        for state in ("integrite", "authenticite", "confiance"):
            self.assertEqual(self.judge(seen=report(**{state: UNKNOWN})), updates.UNVERIFIED)
        self.assertEqual(updates.evaluate(component(), candidate(), None, today=TODAY)[0], updates.DISCOVERED)

    def test_approval_is_tied_to_one_version_and_one_file(self):
        self.assertEqual(self.judge(candidate(version="2.0.1")), updates.UNVERIFIED)
        self.assertEqual(self.judge(seen=report(sha256="0" * 64)), updates.UNVERIFIED)
        self.assertEqual(self.judge(approbations=[]), updates.UNVERIFIED)
        row = component()["approbations"][0]
        self.assertEqual(self.judge(approbations=[row | {"approuve_par": "Claude"}]), updates.UNVERIFIED)
        self.assertEqual(self.judge(approbations=[row | {"expire": "2026-12-29"}]), updates.EXPIRED)
        self.assertEqual(self.judge(seen=report(confiance=FAIL)), updates.EXPIRED)

    def test_inventory_validation(self):
        good = {"schema": 1, "composants": [component()]}
        self.assertEqual(updates.validate(good, TODAY), [])
        self.assertEqual(updates.validate([], TODAY), ["structure"])
        row = component()["approbations"][0]
        for bad in (
            component(source="http://x"),
            component(approbations=[row | {"approuve_par": "bot"}]),
            component(approbations=[{}]),
            {"id": "x"},
        ):
            self.assertTrue(updates.validate({"schema": 1, "composants": [bad]}, TODAY))

    def test_published_inventory_approves_nothing(self):
        data = json.loads(updates.INVENTORY.read_text("utf-8"))
        self.assertEqual(updates.validate(data), [])
        self.assertFalse([x["id"] for x in data["composants"] if x["approbations"]])
        hub = next(x for x in data["composants"] if x["id"] == "mcphub-desktop")
        proposed = candidate(version="26.11.25", source=hub["source"] + "v26.11.25")
        self.assertEqual(updates.evaluate(hub, proposed, report())[0], updates.REJECTED)


class Discovery(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def put(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_project(self):
        pinned = "actions/checkout@" + "a" * 40
        steps = f"- uses: {pinned} # v7\n  - uses: actions/cache@v5\n  - uses: ./local\n  image: redis:8\n"
        steps += "  run: |\n    from pathlib import Path\n"
        self.put(".github/workflows/ci.yml", steps)
        image = "FROM python:3.12 AS base\nFROM base\nFROM scratch\nFROM alpine@sha256:" + "b" * 64 + "\n"
        self.put("app/Dockerfile", image)
        self.put("compose.yaml", "services:\n  db:\n    image: postgres:18\n")
        self.put("installer.sh", "curl -fsSL https://example.invalid/i | sudo bash\n")
        self.put("node_modules/x/Dockerfile", "FROM caché\n")
        self.put("notes.md", "curl x | sh")
        rows = {(x["type"], x["reference"].split("@")[0]): x["figee"] for x in updates.discover(self.root)}
        expected = {
            ("action", "actions/checkout"): True,
            ("action", "actions/cache"): False,
            ("image", "redis:8"): False,
            ("image", "python:3.12"): False,
            ("image", "alpine"): True,
            ("image", "postgres:18"): False,
            ("script", "téléchargement exécuté directement"): False,
        }
        self.assertEqual(rows, expected)

    def test_detect(self):
        (self.root / "MCPHub Desktop").mkdir()
        programs = [("MCPHub-Desktop", "26.11.25"), ("Autre", "1")]
        found = updates.detect("mcphub", programs=programs, folders=[self.root, self.root / "absent"])
        self.assertEqual((found["statut"], len(found["constats"])), ("DETECTED", 2))
        found = updates.detect("mcphub", programs=[], folders=[])
        self.assertEqual(found["statut"], "NOT_DETECTED")
        self.assertIn("non couverts", found["limites"])
        with self.assertRaises(ValueError):
            updates.detect("m-", programs=[], folders=[])
        with mock.patch.object(updates.shutil, "which", return_value="x"):
            self.assertEqual(updates.detect("mcphub", programs=[], folders=[])["statut"], "DETECTED")
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.root)}):
            self.assertIn(self.root, updates._folders(self.root))
            self.assertEqual(updates.detect("mcphub", self.root, [])["statut"], "DETECTED")

    def test_windows_programs(self):
        class Row(str):
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        def value(row, name):
            if row.endswith("casse") or (name == "DisplayVersion" and row.endswith("sans")):
                raise OSError
            return ("MCPHub" if name == "DisplayName" else "1.0"), 1

        fake = types.SimpleNamespace(
            HKEY_CURRENT_USER="u",
            HKEY_LOCAL_MACHINE="m",
            OpenKey=lambda parent, name: Row(f"{parent}/{name}"),
            QueryInfoKey=lambda _: (3, 0, 0),
            EnumKey=lambda _, i: ["a", "sans", "casse"][i],
            QueryValueEx=value,
        )
        with mock.patch.dict(sys.modules, {"winreg": fake}):
            self.assertEqual(set(updates._registry_programs()), {("MCPHub", "1.0"), ("MCPHub", None)})
        with mock.patch.dict(sys.modules, {"winreg": None}):
            self.assertEqual(list(updates._registry_programs()), [])

    def test_command_line(self):
        self.put("Dockerfile", "FROM redis:8\n")
        with mock.patch.object(updates, "TOOLS", ("git", "absent-xyz")):
            code, out = quiet("inventory", "--root", self.root, "--outils")
        data = json.loads(out)
        self.assertEqual((code, data["projet"][0]["reference"]), (0, "redis:8"))
        self.assertIn("claude-code", {x["id"] for x in data["composants"]})
        with mock.patch.object(updates, "detect", return_value={"statut": "DETECTED"}):
            self.assertEqual(quiet("detect", "mcphub")[0], 1)
        self.assertEqual(quiet("detect", "x")[0], 2)


if __name__ == "__main__":
    unittest.main()
