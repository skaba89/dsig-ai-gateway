"""Avis de paquets malveillants et registre de quarantaine. Faits synthétiques, aucun accès réseau."""

import contextlib
import copy
import io
import json
import subprocess
import tempfile
import threading
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from devsec import configs, mal, mcpgate, quarantine
from devsec.quarantine import APPROVED, BLOCKED, DISCOVERED, QUARANTINED, REVIEW, SUSPICIOUS

UTC = timezone.utc  # noqa: UP017 (Python 3.10)
NOW, DAY = datetime(2026, 12, 31, tzinfo=UTC), date(2026, 12, 31)
MARK, OTHER = "a" * 64, "b" * 64


def osv(name="MAL-2026-1", package="Fictif_Mcp", versions=("0.1.0",), **extra):
    return {
        "id": name,
        "published": "2026-12-30T00:00:00Z",
        "modified": "2026-12-30T00:00:00Z",
        "affected": [
            {
                "package": {"ecosystem": "PyPI", "name": package},
                "versions": list(versions),
                "database_specific": {"indicators": {"package_integrity": [{"hashes": {"sha256": MARK}}]}},
            }
        ],
        "database_specific": {"malicious-packages-origins": [{"source": "essai"}]},
    } | extra


def sources(openssf=None, other=None):
    def get(url):
        data = openssf if "raw.githubusercontent" in url else other
        if data is None:
            raise OSError("source muette")
        return data, {}

    return get


def entry(status=BLOCKED, name="fictif-mcp", versions="0.1.0", malicious=True, **extra):
    steps = {BLOCKED: [BLOCKED], APPROVED: [REVIEW, APPROVED], "EXPIRED": [REVIEW, APPROVED, "EXPIRED"]}
    path, before = [], None
    for step in steps.get(status, [status]):
        path.append({"date": "2026-12-30", "de": before, "a": step, "motif": "essai", "par": "Awa Bah"})
        before = step
    return {
        "id": f"pypi/{name}",
        "ecosysteme": "pypi",
        "nom": name,
        "versions": versions,
        "sha256": [MARK],
        "source": "pypi.org",
        "editeur": "inconnu",
        "motif": "essai",
        "avis": ["MAL-2026-1"] if malicious else [],
        "risque": "critical",
        "malveillant": malicious,
        "decouvert_le": "2026-12-30",
        "verifie_le": "2026-12-30",
        "expire_le": "2027-03-01" if status == APPROVED else None,
        "statut": status,
        "approuve_par": "Awa Bah" if status == APPROVED else None,
        "preuves": ["essai"],
        "projets": [],
        "historique": path,
    } | extra


def registry(*items):
    return {"schema": 1, "entrees": list(items)}


def facts(**kwargs):
    return mal.refresh({"MAL-2026-1": "fictif-mcp"}, now=NOW, **kwargs)


def call(function, *args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = function([str(x) for x in args])
    return code, out.getvalue(), err.getvalue()


class Advisory(unittest.TestCase):
    def test_two_sources_agree(self):
        data = facts(get=sources(osv(), osv()))
        status, seen, gaps = mal.assess(data, "MAL-2026-1", NOW)
        self.assertEqual((status, gaps, seen["paquet"]), (mal.CONFIRMED, [], "fictif-mcp"))
        self.assertEqual((seen["versions"], seen["sha256"]), (["0.1.0"], [MARK]))

    def test_unavailable_or_single_source_never_confirms(self):
        for one, two in ((None, None), (osv(), None), (None, osv())):
            data = facts(get=sources(one, two))
            self.assertEqual(mal.assess(data, "MAL-2026-1", NOW)[0], mal.UNVERIFIED)
        self.assertEqual(mal.assess(None, "MAL-2026-1")[0], mal.UNVERIFIED)

    def test_contradiction(self):
        status, _, gaps = mal.assess(
            facts(get=sources(osv(), osv(versions=("0.1.0", "0.2.0")))), "MAL-2026-1", NOW
        )
        self.assertEqual((status, gaps), (mal.CONTRADICTORY, ["versions"]))

    def test_withdrawn(self):
        data = osv(withdrawn="2026-12-31T00:00:00Z")
        self.assertEqual(mal.assess(facts(get=sources(data, data)), "MAL-2026-1", NOW)[0], mal.WITHDRAWN)

    def test_stale_cache_keeps_the_facts(self):
        old = facts(get=sources(osv(), osv()))
        later = NOW + timedelta(days=60)
        new = mal.refresh({"MAL-2026-1": "fictif-mcp"}, sources(), later, old)
        status, seen, _ = mal.assess(new, "MAL-2026-1", later)
        self.assertEqual((status, seen["paquet"]), (mal.STALE, "fictif-mcp"))

    def test_malformed_answers_are_refused(self):
        two = osv()
        two["affected"].append({"package": {"ecosystem": "PyPI", "name": "autre"}})
        for data in (osv(name="MAL-2026-2"), two, {}, []):
            self.assertEqual(mal.assess(facts(get=sources(data, data)), "MAL-2026-1", NOW)[0], mal.UNVERIFIED)
        for wanted in ({"CVE-1": "x"}, {"MAL-2026-1": "../x"}):
            with self.assertRaises(ValueError):
                mal.refresh(wanted, sources())


class Decisions(unittest.TestCase):
    def test_blocked_whatever_the_spelling(self):
        for name in ("fictif-mcp", "Fictif_MCP", "fictif.mcp"):
            self.assertEqual(quarantine.decide(registry(entry()), "pypi", name, "0.1.0")[0], BLOCKED)

    def test_versions(self):
        data = registry(entry())
        self.assertEqual(quarantine.decide(data, "pypi", "fictif-mcp", "0.2.0")[0], SUSPICIOUS)
        self.assertEqual(quarantine.decide(data, "pypi", "fictif-mcp", None)[0], BLOCKED)
        self.assertEqual(quarantine.decide(data, "pypi", "fictif-mcp", "n'importe")[0], BLOCKED)
        self.assertEqual(quarantine.decide(data, "npm", "fictif-mcp", "0.1.0")[0], DISCOVERED)

    def test_known_archive_under_another_name(self):
        self.assertEqual(quarantine.decide(registry(entry()), "pypi", "autre", "9", [MARK])[0], BLOCKED)

    def test_approval_is_tied_to_version_hash_and_date(self):
        data = registry(entry(APPROVED, malicious=False, versions="1.0"))

        def decide(version, marks, day=DAY):
            return quarantine.decide(data, "pypi", "fictif-mcp", version, marks, day)[0]

        self.assertEqual(decide("1.0", [MARK]), APPROVED)
        self.assertEqual(decide("1.0", []), REVIEW)
        self.assertEqual(decide("1.0", [OTHER]), SUSPICIOUS)
        self.assertEqual(decide("1.1", [MARK]), REVIEW)
        self.assertEqual(decide("1.0", [MARK], date(2027, 6, 1)), "EXPIRED")

    def test_invalid_registry_still_refuses_but_never_approves(self):
        broken = entry(APPROVED, name="autre", malicious=False, versions="1.0") | {"risque": "?"}
        data = registry(entry(), broken)
        self.assertEqual(quarantine.decide(data, "pypi", "fictif-mcp", "0.1.0")[0], BLOCKED)
        self.assertEqual(quarantine.decide(data, "pypi", "autre", "1.0", [MARK])[0], BLOCKED)
        self.assertEqual(quarantine.decide(data, "pypi", "autre", "1.0", [OTHER], DAY)[0], DISCOVERED)
        self.assertEqual(quarantine.decide([], "pypi", "x")[0], DISCOVERED)

    def test_published_registry(self):
        data = quarantine.current()
        known = json.loads(mal.FACTS.read_text("utf-8"))
        self.assertEqual(quarantine.validate(data), [])
        self.assertEqual(list(quarantine.advisories_check(data, known)), [])
        for name in ("metamask-mcp", "okx-mcp", "phantom-mcp", "rabby-mcp"):
            self.assertEqual(quarantine.decide(data, "pypi", name, "0.1.0")[0], BLOCKED)
        self.assertEqual(
            quarantine.decide(data, "npm", "@agent-infra/mcp-server-commands", "1.2.4")[0], QUARANTINED
        )

    def test_a_local_exception_never_readmits(self):
        self.assertIn("quarantaine", mcpgate.NEVER_EXEMPT)
        part = {"ecosystem": "pypi", "package": "okx-mcp", "version": "0.1.0", "transport": "stdio"}
        register = json.loads(mcpgate.REGISTER.read_text("utf-8"))
        self.assertIn("quarantaine", [x for x, _ in mcpgate.check(part, register, None)])
        with mock.patch.object(quarantine, "current", side_effect=ValueError):
            self.assertIn("illisible", dict(mcpgate.check(part, register, None))["quarantaine"])
        self.assertIsNone(mcpgate._quarantined({}))


class Validation(unittest.TestCase):
    def test_structure(self):
        for data in ([], {"schema": 2, "entrees": []}, {"schema": 1, "entrees": {}}):
            self.assertEqual(quarantine.validate(data), ["structure"])
        self.assertTrue(quarantine.validate(registry({"id": "x"}, "texte")))

    def test_every_invalid_field_is_reported(self):
        cases = {
            "inconnu": {"ecosysteme": "autre"},
            "normalisé": {"nom": "Fictif_MCP"},
            "identifiant": {"id": "pypi/autre"},
            "plage": {"versions": ">>1"},
            "empreinte": {"sha256": ["x"]},
            "decouvert_le": {"decouvert_le": "2030-01-01"},
            "verifie_le": {"verifie_le": None},
            "expire_le": {"expire_le": "demain"},
            "motif": {"motif": " "},
            "sans avis": {"avis": []},
            "historique": {"historique": []},
            "type inattendu": {"historique": [{}]},
        }
        for word, change in cases.items():
            with self.subTest(word):
                self.assertIn(word, " ".join(quarantine.validate(registry(entry() | change), DAY)))
        self.assertEqual(quarantine.validate(registry(entry(), entry()), DAY), ["pypi/fictif-mcp : doublon"])
        soft = entry(REVIEW, malicious=True)
        self.assertIn("non bloqué", " ".join(quarantine.validate(registry(soft), DAY)))

    def test_approval_needs_a_person_and_proofs(self):
        good = entry(APPROVED, malicious=False, versions="1.0")
        self.assertEqual(quarantine.validate(registry(good), DAY), [])
        for change in ({"approuve_par": "claude"}, {"sha256": []}, {"versions": ""}, {"expire_le": None}):
            self.assertTrue(quarantine.validate(registry(good | change), DAY), change)

    def test_history(self):
        jump = entry(APPROVED, malicious=False, versions="1.0")
        jump["historique"] = [jump["historique"][0] | {"a": DISCOVERED}, jump["historique"][1]]
        self.assertIn("transition interdite", " ".join(quarantine.validate(registry(jump), DAY)))
        start = entry()
        start["historique"] = [start["historique"][0] | {"de": REVIEW}]
        self.assertIn("sans origine", " ".join(quarantine.validate(registry(start), DAY)))
        blank = entry()
        blank["historique"][0]["motif"] = ""
        self.assertIn("incomplète", " ".join(quarantine.validate(registry(blank), DAY)))


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "registre.json"
        self.save(registry(entry()))
        self.new = {"ecosysteme": "pypi", "nom": "Nouveau_Paquet", "motif": "essai", "preuves": ["essai"]}

    def save(self, data):
        self.path.write_text(json.dumps(data), encoding="utf-8")

    def seen(self):
        return quarantine.load(self.path)[1]


class Files(Folder):
    def test_add(self):
        quarantine.add(self.path, self.new, self.seen(), today=DAY)
        data, _ = quarantine.load(self.path)
        self.assertEqual(data["entrees"][-1]["id"], "pypi/nouveau-paquet")
        self.assertEqual(quarantine.validate(data, DAY), [])
        quarantine.add(self.path, self.new | {"versions": "2.0"}, self.seen(), today=DAY)
        self.assertEqual(quarantine.load(self.path)[0]["entrees"][-1]["id"], "pypi/nouveau-paquet#2")

    def test_duplicates(self):
        quarantine.add(self.path, self.new, self.seen(), today=DAY)
        with self.assertRaisesRegex(ValueError, "déjà inscrite"):
            quarantine.add(self.path, self.new | {"nom": "nouveau.paquet"}, self.seen(), today=DAY)

    def test_invalid_transitions(self):
        with self.assertRaisesRegex(ValueError, "ne peut pas être approuvée"):
            quarantine.add(self.path, self.new | {"statut": APPROVED}, self.seen())
        quarantine.add(self.path, self.new, self.seen(), today=DAY)
        name = "pypi/nouveau-paquet"
        with self.assertRaisesRegex(ValueError, "transition interdite"):
            quarantine.move(self.path, name, APPROVED, "x", "Awa Bah", self.seen(), DAY)
        with self.assertRaisesRegex(ValueError, "absente"):
            quarantine.move(self.path, "pypi/rien", REVIEW, "x", "Awa Bah", self.seen(), DAY)
        quarantine.move(self.path, name, REVIEW, "relecture", "Awa Bah", self.seen(), DAY)
        with self.assertRaisesRegex(ValueError, "humaine"):
            quarantine.move(self.path, name, APPROVED, "x", "claude", self.seen(), DAY)
        with self.assertRaisesRegex(ValueError, "approbation sans empreinte"):
            quarantine.move(self.path, name, APPROVED, "x", "Awa Bah", self.seen(), DAY)
        proof = {"sha256": [OTHER], "versions": "1.0", "expire_le": "2027-03-01"}
        quarantine.move(self.path, name, APPROVED, "relu", "Awa Bah", self.seen(), DAY, **proof)
        data = quarantine.load(self.path)[0]
        self.assertEqual(quarantine.decide(data, "pypi", "nouveau-paquet", "1.0", [OTHER], DAY)[0], APPROVED)
        self.assertEqual([x["a"] for x in data["entrees"][-1]["historique"]], [DISCOVERED, REVIEW, APPROVED])

    def test_malicious_package_is_never_reapproved(self):
        args = (self.path, "pypi/fictif-mcp", REVIEW, "x", "Awa Bah")
        with self.assertRaisesRegex(ValueError, "réapprobation interdite"):
            quarantine.move(*args, self.seen(), DAY)
        gone = osv(withdrawn="2026-12-31T00:00:00Z")
        quarantine.move(*args, self.seen(), DAY, facts(get=sources(gone, gone)))
        self.assertFalse(quarantine.load(self.path)[0]["entrees"][0]["malveillant"])

    def test_concurrent_changes(self):
        seen, results = self.seen(), []

        def one(number):
            try:
                quarantine.add(self.path, self.new | {"nom": f"paquet-{number}"}, seen, today=DAY)
                results.append("ok")
            except (RuntimeError, ValueError):
                results.append("refus")

        threads = [threading.Thread(target=one, args=(x,)) for x in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sorted(results), ["ok"] + ["refus"] * 5)
        self.assertEqual(len(quarantine.load(self.path)[0]["entrees"]), 2)

    def test_secret_is_never_written(self):
        secret = "gh" + "p_" + "A1b2C3d4" * 5
        with self.assertRaisesRegex(ValueError, "sensible"):
            quarantine.add(self.path, self.new | {"motif": secret}, self.seen(), today=DAY)

    def test_weakening_is_detected_even_in_a_pull_request(self):
        before = registry(entry())

        def after(**change):
            return registry(copy.deepcopy(before["entrees"][0]) | change)

        self.assertEqual(list(quarantine.drift(before, before)), [])
        cases = {
            "supprimée": registry(),
            "réécrit": after(historique=[]),
            "effacée": after(malveillant=False),
            "versions": after(versions="9.9"),
            "retiré": after(sha256=[]),
        }
        for word, data in cases.items():
            self.assertIn(word, " ".join(quarantine.drift(before, data)))
        self.assertEqual(list(quarantine.drift(registry(entry(REVIEW)), registry(entry(REVIEW)))), [])

    def test_advisories_check(self):
        data = registry(entry())
        self.assertEqual(list(quarantine.advisories_check(data, facts(get=sources(osv(), osv())), NOW)), [])
        more = osv(versions=("0.1.0", "0.3.0"))
        cases = {
            "UNVERIFIED": facts(get=sources()),
            "CONTRADICTORY (versions)": facts(get=sources(osv(), more)),
            "autre paquet": facts(get=sources(osv(package="x"), osv(package="x"))),
            "non couvertes": facts(get=sources(more, more)),
        }
        for word, known in cases.items():
            self.assertIn(word, " ".join(quarantine.advisories_check(data, known, NOW)))

    def test_remediation_plan_runs_nothing(self):
        data = quarantine.remediation(entry(), ["requirements.txt"], ["autre"])
        self.assertIs(data["execute"], False)
        self.assertEqual((data["usages"], data["alternatives"]), (["requirements.txt"], ["autre"]))


class Command(Folder):
    def run_it(self, action, *args):
        return call(
            quarantine.main, action, *args, "--registry", self.path, "--faits", self.path.with_name("f.json")
        )

    def test_read_only_actions(self):
        self.assertEqual(self.run_it("list")[0], 0)
        self.assertIn("reconstruire", self.run_it("report")[1])
        self.assertEqual(self.run_it("verify")[0], 1)  # aucun fait lu : avis non vérifiable
        self.path.write_text("{", "utf-8")
        self.assertEqual(self.run_it("list")[0], 2)

    def test_add_and_restrict(self):
        args = ["pypi/essai", "--statut", "QUARANTINED", "--motif", "essai", "--preuve", "essai"]
        before = self.seen()
        self.assertEqual(self.run_it("add", *args)[0], 0)
        self.assertEqual(self.seen(), before)
        self.assertEqual(self.run_it("add", *args, "--write")[0], 0)
        args[2] = "BLOCKED"
        self.assertEqual(self.run_it("restrict", *args, "--write")[0], 0)
        self.assertEqual(quarantine.load(self.path)[0]["entrees"][-1]["statut"], BLOCKED)
        self.assertEqual(self.run_it("restrict", *args, "--write")[0], 2)

    def test_a_refusal_is_never_lifted_without_a_person(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            quarantine.main(["restrict", "pypi/essai", "--statut", "UNDER_REVIEW", "--motif", "x", "--write"])
        steps = [
            {"date": "2026-12-30", "de": None, "a": BLOCKED, "motif": "x", "par": "dsig"},
            {"date": "2026-12-30", "de": BLOCKED, "a": "UNDER_REVIEW", "motif": "x", "par": "dsig"},
        ]
        row = entry("UNDER_REVIEW", malicious=False, historique=steps)
        self.assertTrue(any("sans accord humain" in x for x in quarantine.validate(registry(row))))
        for name in ("Dsig CLI", "dsig-bot", "", None):
            self.assertFalse(quarantine.person(name), name)
        self.assertTrue(quarantine.person("Awa Bah (DSIG)"))
        before = registry(entry(BLOCKED, malicious=False))
        self.assertEqual(len(list(quarantine.lifted(before, registry(row)))), 1)
        self.assertEqual(list(quarantine.lifted(before, before)), [])
        steps[1]["par"] = "Awa Bah"
        self.assertEqual(quarantine.validate(registry(row)), [])

    def test_refresh(self):
        with mock.patch.object(mal.advisories, "fetch", sources(osv(), osv())):
            self.assertEqual(self.run_it("refresh")[0], 0)
        self.assertEqual(self.run_it("verify")[0], 0)

    def test_base_revision(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name).resolve()
            place = root / quarantine.REGISTRY.relative_to(quarantine.BASE.parent)
            place.parent.mkdir(parents=True)

            def git(*args):
                subprocess.run(["git", "-C", name, *args], check=True, capture_output=True)  # noqa: S603, S607

            person = ["-c", "user.name=x", "-c", "user.email=x@example.invalid"]
            git("init", "-q", "-b", "main")
            git(*person, "commit", "-qm", "0", "--allow-empty")
            self.assertEqual(quarantine.base_registry(root, "main"), {"entrees": []})
            place.write_text(json.dumps(registry(entry())), "utf-8")
            git("add", "-A")
            git(*person, "commit", "-qm", "1")
            self.assertEqual(len(quarantine.base_registry(root, "main")["entrees"]), 1)
            with self.assertRaises(ValueError):
                quarantine.base_registry(root, "absente")
        with mock.patch.object(quarantine, "base_registry", return_value=registry(entry(name="ote"))):
            code, out, _ = self.run_it("verify", "--base", "main")
        self.assertEqual((code, "supprimée" in out), (1, True))


class Commands(unittest.TestCase):
    def server(self, **conf):
        return configs._server("claude", "projet", "x", conf, "essai")

    def test_every_form_of_a_command_is_split(self):
        words = ["uvx", "outil==1.0", "--x"]
        for conf in (
            {"command": "uvx", "args": words[1:]},
            {"command": words},
            {"command": "uvx outil==1.0 --x"},
            {"command": "cmd", "args": ["/c", *words]},
        ):
            with self.subTest(conf):
                server = self.server(**conf)
                self.assertEqual((server.argv, server.package, server.version), (words, "outil", "1.0"))
        self.assertEqual(self.server(command="C:\\outils\\uvx.exe x").argv, ["C:\\outils\\uvx.exe", "x"])
        self.assertEqual(self.server(command="uvx 'mal cité").argv, ["uvx", "'mal", "cité"])

    def test_address_and_command_together_are_undetermined(self):
        both = {"url": "http://127.0.0.1:1/mcp", "command": "uvx"}
        self.assertEqual(self.server(**both).transport, "inconnu")


if __name__ == "__main__":
    unittest.main()
