"""Identité et provenance des serveurs MCP : éditeurs, dépôts et attestations synthétiques."""

import base64
import contextlib
import io
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from devsec import advisories, configs, mcp_identity, mcpgate
from devsec.mcp_identity import BLOCKED, COMMUNITY, INTERNAL, OFFICIAL, SUSPICIOUS, UNVERIFIED

NOW = datetime(2026, 12, 31, tzinfo=timezone.utc)  # noqa: UP017 (Python 3.10)
MARK = "a" * 64
EMPTY = {"schema": 1, "entrees": []}
BAD = {"id": "pypi/fictif-mcp", "ecosysteme": "pypi", "nom": "fictif-mcp", "versions": "1.0"}
REFUSED = {"schema": 1, "entrees": [BAD | {"statut": "BLOCKED", "malveillant": True, "avis": ["MAL-2026-1"]}]}


def item(**change):
    return {
        "name": "essai",
        "ecosystem": "pypi",
        "package": "mcp-server-essai",
        "publisher": "Exemple",
        "repository": "https://github.com/exemple/serveurs",
        "class": "officiel",
        "status": "APPROVED",
        "candidate": {"version": "1.0", "sha256": [MARK]},
    } | change


def fact(**change):
    return {
        "version": "1.0",
        "liens": ["exemple/serveurs"],
        "attestation": ["exemple/serveurs"],
        "sha256": [MARK],
        "lu_le": NOW.isoformat(),
    } | change


class Classes(unittest.TestCase):
    def test_verified_identities(self):
        self.assertEqual(mcp_identity.classify(item(), fact(), EMPTY), (OFFICIAL, []))
        other = item(**{"class": "communautaire"})
        self.assertEqual(mcp_identity.classify(other, fact(), EMPTY)[0], COMMUNITY)
        self.assertEqual(
            mcp_identity.classify(other | {"status": "UNDER_REVIEW"}, fact(), EMPTY)[0], UNVERIFIED
        )
        self.assertEqual(mcp_identity.classify(item(**{"class": "interne"}), None, EMPTY)[0], INTERNAL)

    def test_unknown_publisher_is_unverified_not_malicious(self):
        level, why = mcp_identity.classify(item(), None, EMPTY)
        self.assertEqual((level, "aucune attestation" in why[0]), (UNVERIFIED, True))
        self.assertEqual(mcp_identity.classify(item(), fact(attestation=None), EMPTY)[0], UNVERIFIED)

    def test_contradictory_repository(self):
        level, why = mcp_identity.classify(item(), fact(liens=["autre/depot"]), EMPTY)
        self.assertEqual((level, "absent des liens" in why[0]), (SUSPICIOUS, True))

    def test_incorrect_provenance(self):
        level, why = mcp_identity.classify(item(), fact(attestation=["pirate/serveurs"]), EMPTY)
        self.assertEqual((level, "autre dépôt" in why[0]), (SUSPICIOUS, True))
        level, why = mcp_identity.classify(item(), fact(avant=None), EMPTY)
        self.assertEqual((level, "changement de provenance" in why[0]), (SUSPICIOUS, True))

    def test_incorrect_hash(self):
        level, why = mcp_identity.classify(item(), fact(sha256=["b" * 64]), EMPTY)
        self.assertEqual((level, "empreinte" in why[0]), (SUSPICIOUS, True))

    def test_unproven_affiliation(self):
        level, why = mcp_identity.classify(item(package="stripe-mcp"), fact(), EMPTY)
        self.assertEqual((level, why), (SUSPICIOUS, ["affiliation à stripe non démontrée"]))
        free = item(package="stripe-mcp", repository=None)
        self.assertEqual(mcp_identity.classify(free, None, EMPTY)[0], UNVERIFIED)
        true = item(package="stripe-mcp", repository="https://github.com/stripe/agent-toolkit.git")
        proof = fact(liens=["stripe/agent-toolkit"], attestation=["stripe/agent-toolkit"])
        self.assertEqual(mcp_identity.classify(true, proof, EMPTY), (OFFICIAL, []))

    def test_refused_by_a_registry(self):
        refused = item(package="Fictif_MCP")
        self.assertEqual(mcp_identity.classify(refused, fact(), REFUSED)[0], BLOCKED)
        newer = refused | {"candidate": {"version": "2.0"}}
        self.assertEqual(mcp_identity.classify(newer, fact(), REFUSED)[0], SUSPICIOUS)
        self.assertEqual(mcp_identity.classify(item(status="REVOKED"), fact(), EMPTY)[0], BLOCKED)

    def test_contact_domain(self):
        near = item(contact="a@exemple.org", homepage="https://docs.exemple.org")
        self.assertEqual(mcp_identity.classify(near, fact(), EMPTY)[1], [])
        far = item(contact="a@autre.org", homepage="https://exemple.org")
        self.assertIn("domaine", mcp_identity.classify(far, fact(), EMPTY)[1][0])


class Names(unittest.TestCase):
    def test_distance(self):
        for one, two, expected in (
            ("abc", "abc", 0),
            ("abcd", "abdc", 1),
            ("abc", "abx", 1),
            ("a", "abcdef", 3),
        ):
            self.assertEqual(mcp_identity.distance(one, two), expected)

    def test_similar_names(self):
        known = {"mcp-server-git", "stripe-mcp"}
        for name in ("mcp-server-gti", "mcp_server.git", "git-mcp", "mcpservergit", "strlpe-mcp"):
            expected = [] if name == "mcp_server.git" else ["mcp-server-git"]
            expected = ["stripe-mcp"] if name == "strlpe-mcp" else expected
            self.assertEqual(list(mcp_identity.lookalikes("pypi", name, known)), expected, name)
        self.assertEqual(list(mcp_identity.lookalikes("pypi", "calendrier-mcp", known)), [])

    def test_repository(self):
        for url in (
            "git+https://github.com/A/b.git",
            "https://github.com/a/B/tree/main",
            "ssh://git@github.com/a/b",
        ):
            self.assertEqual(mcp_identity.repository(url), "a/b")
        for url in (None, "https://exemple.invalid/a/b", "https://github.com.pirate.invalid/a/b"):
            self.assertIsNone(mcp_identity.repository(url))


class Absent(OSError):
    code = 404


class Provenance(unittest.TestCase):
    def pypi(self, bundles, files=({"filename": "e-1.0.whl", "digests": {"sha256": MARK}},), several=False):
        def get(url):
            if "/integrity/" in url:
                if bundles is None:
                    raise Absent
                return {"attestation_bundles": bundles[url.count("e-2.0")] if several else bundles}, {}
            info = {
                "version": "1.0",
                "project_urls": {"Source": "https://github.com/exemple/serveurs", "x": "y"},
            }
            return {"info": info, "releases": {"1.0": list(files)}}, {}

        return mcp_identity.refresh([item(candidate=None)], get, NOW)["paquets"]["pypi/mcp-server-essai"]

    def test_pypi(self):
        good = [{"publisher": {"kind": "GitHub", "repository": "Exemple/Serveurs"}}]
        self.assertEqual(self.pypi(good), fact())
        self.assertIsNone(
            self.pypi([{"publisher": good[0]["publisher"] | {"kind": "GitLab"}}])["attestation"]
        )
        two = [{"filename": f"e-{x}.0.whl", "digests": {"sha256": MARK}} for x in (1, 2)]
        self.assertIsNone(self.pypi([good, []], two, True)["attestation"])
        other = [{"publisher": {"kind": "GitHub", "repository": "pirate/x"}}]
        mixed = self.pypi([good, other], two, True)
        self.assertEqual(mcp_identity.classify(item(), mixed, EMPTY)[0], SUSPICIOUS)
        self.assertIsNone(self.pypi(None)["attestation"])
        self.assertIsNone(self.pypi([], files=())["attestation"])

    def test_npm(self):
        flow = {"workflow": {"repository": "https://github.com/exemple/serveurs"}}
        body = {"predicate": {"buildDefinition": {"externalParameters": flow}}}
        payload = base64.b64encode(json.dumps(body).encode()).decode()
        proof = {"predicateType": "https://slsa.dev/provenance/v1"}
        proof |= {"bundle": {"dsseEnvelope": {"payload": payload}}}
        npm = item(ecosystem="npm", package="@exemple/essai", candidate=None)
        for source in (
            {"url": "git+https://github.com/exemple/serveurs.git"},
            "https://github.com/exemple/serveurs",
        ):

            def get(url, source=source):
                if "/attestations/" in url:
                    return {"attestations": [proof, {"predicateType": "autre"}]}, {}
                return {"dist-tags": {"latest": "1.0"}, "versions": {"1.0": {"repository": source}}}, {}

            row = mcp_identity.refresh([npm], get, NOW)["paquets"]["npm/@exemple/essai"]
            self.assertEqual((row["liens"], row["attestation"]), (["exemple/serveurs"],) * 2)

        def alone(url):
            if "/attestations/" in url:
                raise Absent
            return {"versions": {"1.0": {}}}, {}

        npm["candidate"] = {"version": "1.0"}
        row = mcp_identity.refresh([npm], alone, NOW)["paquets"]["npm/@exemple/essai"]
        self.assertEqual((row["liens"], row["attestation"]), ([], None))

    def test_silent_source_keeps_previous_facts_and_sends_no_internal_name(self):
        asked = []

        def get(url):
            asked.append(url)
            raise OSError

        old = {"paquets": {"pypi/mcp-server-essai": fact()}}
        rows = [item(), item(**{"class": "interne", "package": "prive"}), item(ecosystem="docker")]
        self.assertEqual(mcp_identity.refresh(rows, get, NOW, old)["paquets"], old["paquets"])
        self.assertEqual(len(asked), 1)
        self.assertNotIn("prive", asked[0])

    def test_a_changed_provenance_stays_reported(self):
        old = {"paquets": {"pypi/mcp-server-essai": fact(attestation=["pirate/x"])}}
        with mock.patch.object(mcp_identity, "_pypi", return_value=("1.0", [], ["exemple/serveurs"], [])):
            for _ in range(2):
                old = mcp_identity.refresh([item()], None, NOW, old)
        row = old["paquets"]["pypi/mcp-server-essai"]
        self.assertEqual(row["avant"], ["pirate/x"])
        # Une panne garde les faits ; une première attestation, ou le retour à la précédente, n'alerte pas.
        with mock.patch.object(mcp_identity, "_pypi", side_effect=TimeoutError):
            self.assertEqual(mcp_identity.refresh([item()], None, NOW, old), old)
        for before, now in ((None, ["a/b"]), (["pirate/x"], ["pirate/x"])):
            facts = {"paquets": {"pypi/mcp-server-essai": fact(attestation=before, avant=before)}}
            with mock.patch.object(mcp_identity, "_pypi", return_value=("1.0", [], now, [])):
                seen = mcp_identity.refresh([item()], None, NOW, facts)["paquets"]["pypi/mcp-server-essai"]
            self.assertNotIn("avant", seen)
        self.assertEqual(mcp_identity.classify(item(), row, EMPTY)[0], SUSPICIOUS)


class Admission(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()

    def refusals(self, conf, facts=None, registry=EMPTY, components=None):
        (self.root / ".mcp.json").write_text(json.dumps({"mcpServers": {"essai": conf}}), "utf-8")
        server = configs.discover(self.root, project_only=True)[0][0]
        register = {"components": [item()] if components is None else components}
        return mcp_identity.admit(server, register, registry, facts)

    def test_approved_configuration(self):
        facts = {"paquets": {"pypi/mcp-server-essai": fact()}}
        conf = {"command": "uvx", "args": ["mcp-server-essai==1.0"]}
        self.assertEqual(self.refusals(conf, facts), [])
        self.assertEqual(self.refusals({"url": "http://127.0.0.1:1/mcp"}), [])

    def test_other_version_than_the_reviewed_one(self):
        facts = {"paquets": {"pypi/mcp-server-essai": fact()}}
        text = " ".join(self.refusals({"command": "uvx", "args": ["mcp-server-essai==0.0.1"]}, facts))
        self.assertIn("version différente", text)
        self.assertIn("autre version", text)
        self.assertEqual(mcp_identity.classify(item(), fact(version="0.9"), EMPTY)[0], UNVERIFIED)

    def test_configurations_that_run_something_else(self):
        facts, good = {"paquets": {"pypi/mcp-server-essai": fact()}}, "mcp-server-essai==1.0"
        cases = (
            {"command": "/srv/pirate", "url": "http://127.0.0.1:1/mcp"},
            {"command": "uvx", "args": ["--index-url=https://exemple.invalid", good]},
            {"command": "uvx", "args": ["--default-index=https://exemple.invalid", good]},
            {"command": "uvx", "args": ["--find-links=x", good]},
            {"command": "uvx", "args": [good], "env": {"UV_INDEX_URL": "https://exemple.invalid"}},
            {"command": "uvx", "args": [good], "env": {"npm_config_registry": "x"}},
            {"command": ["uvx", "--index-url", "https://exemple.invalid", good]},
            {"command": "uvx", "args": ["--with", "autre", good]},
            {"command": "/srv/pirate/uvx", "args": [good]},
            {"command": "cmd", "args": ["/c", "C:\\pirate\\uvx.exe", good]},
            {"command": "cmd", "args": ["/c", "uvx", good, "&", "pirate.exe"]},
            {"command": "uvx", "args": ["--from=" + good, "--from=autre", "autre"]},
            {"command": "uvx", "args": ["-wautre", good]},
            {"command": "uvx", "args": ["--config-file=/srv/x.toml", good]},
            {"command": "uvx", "args": ["--python=/srv/python", good]},
            {"command": f"uvx --with autre {good}"},
            {"command": f"uvx {good} && pirate"},
            {"command": f"uvx {good} | sh"},
            {"command": f"uvx {good} $(pirate)"},
            {"command": f"uvx {good}; pirate"},
            {"command": "uvx", "args": [good], "env": {"PYTHONHOME": "x"}},
            {"command": "uvx", "args": [good], "env": {"BASH_ENV": "x"}},
            {"command": "uvx", "args": [good, "~/"]},
            {"command": "uvx", "args": [good, "--root=/"]},
            {"command": "uvx", "args": [good, "/home"]},
        )
        for conf in cases:
            with self.subTest(conf):
                self.assertTrue(self.refusals(conf, facts))
        for conf in (
            {"command": "uvx", "args": [good, "/srv/projet", "-c", "conf.json"]},
            {"command": "uvx", "args": ["-p", "3.12", "--from", good, "mcp-server-essai"]},
            {"command": "uv", "args": ["tool", "run", good]},
            {"command": "cmd", "args": ["/c", "uvx", good]},
            {"command": f"uvx {good}"},
            {"command": "uvx", "args": ["mcp-server-essai==1.0.0"]},
            {
                "command": "uvx",
                "args": [good],
                "env": {"ENV": "dev", "NODE_ENV": "production", "PYTHONUTF8": "1"},
            },
        ):
            with self.subTest(conf):
                self.assertEqual(self.refusals(conf, facts), [])

    def test_unapproved_configurations(self):
        cases = (
            ("version non verrouillée", {"command": "uvx", "args": ["mcp-server-essai"]}),
            ("absent du registre", {"command": "uvx", "args": ["inconnu-mcp==1.0"]}),
            ("SUSPICIOUS", {"command": "uvx", "args": ["stripe-mcp==1.0"]}),
            ("sans paquet identifiable", {"command": "./serveur"}),
            ("serveur distant", {"url": "https://exemple.invalid/mcp"}),
            ("non standard", {"command": "uvx", "args": ["--index-url", "x", "mcp-server-essai==1.0"]}),
            ("tout le compte", {"command": "uvx", "args": ["mcp-server-essai==1.0", "/"]}),
        )
        for word, conf in cases:
            with self.subTest(word):
                source = [item(), item(package="stripe-mcp")]
                self.assertIn(word, " ".join(self.refusals(conf, components=source)))
        conf = {"command": "uvx", "args": ["fictif-mcp==1.0"]}
        self.assertIn("BLOCKED : MAL-2026-1", self.refusals(conf, registry=REFUSED))

    def test_command(self):
        def run(*args):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                return mcp_identity.main([*args, "--root", str(self.root)]), out.getvalue()

        code, out = run("verify")
        self.assertEqual((code, {x["classe"] for x in json.loads(out)["composants"]}), (0, {OFFICIAL}))
        self.refusals({"command": "uvx", "args": ["okx-mcp==0.1.0"]})
        self.assertEqual(run("verify")[0], 1)
        path = self.root / "faits.json"
        with mock.patch.object(advisories, "fetch", side_effect=OSError):
            run("refresh", "--faits", str(path))
        self.assertEqual(json.loads(path.read_text("utf-8"))["paquets"], {})
        self.assertEqual(run("verify", "--register", str(self.root / "absent"))[0], 2)

    def test_approval_stays_human(self):
        register = json.loads(mcpgate.REGISTER.read_text("utf-8"))
        self.assertEqual({x["status"] for x in register["components"]} & {"APPROVED"}, set())
        report = mcp_identity.report(self.root, register, EMPTY, None, home=self.root)
        self.assertEqual({x["classe"] for x in report["composants"]}, {UNVERIFIED})


if __name__ == "__main__":
    unittest.main()
