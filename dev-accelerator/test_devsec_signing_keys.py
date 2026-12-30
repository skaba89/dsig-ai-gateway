"""Registre des clés et avis CVE : clés fictives, réseau simulé."""

import contextlib
import copy
import io
import json
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

from devsec import advisories, cves, signing_keys
from devsec.signing_keys import COMPROMISED, EXPIRED, REVOKED, SUSPENDED, TRUSTED, UNKNOWN, decide, drift

TODAY = date(2026, 12, 30)
MARK = "ab" * 20
NOW = datetime(2026, 12, 30, 12, tzinfo=cves.UTC)


def key(**changes):
    return (
        dict.fromkeys(signing_keys.FIELDS)
        | {
            "key_id": "essai",
            "editeur": "Éditeur fictif",
            "produit": "Essai",
            "type": "gpg",
            "algorithme": "Ed25519",
            "empreinte": MARK,
            "source": "https://example.invalid/cle",
            "statut": TRUSTED,
            "verifie_le": "2026-12-01",
            "approuve_par": "Mariama Diallo",
            "preuve": "v50/essai.md",
        }
        | changes
    )


def registry(*keys):
    return {"schema": 1, "keys": list(keys or [key()])}


def quiet(*args):
    with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
        return signing_keys.main([str(x) for x in args]), out.getvalue() + err.getvalue()


class Decisions(unittest.TestCase):
    def test_approved_key(self):
        self.assertEqual(signing_keys.validate(registry(), TODAY), [])
        spaced = " ".join([MARK.upper()[:20], MARK.upper()[20:]])
        self.assertEqual(decide(registry(), spaced, "gpg", TODAY)[0], TRUSTED)

    def test_unknown(self):
        for mark, kind in (("cd" * 20, None), ("", None), (None, None), (MARK, "minisign")):
            self.assertEqual(decide(registry(), mark, kind, TODAY)[0], UNKNOWN)
        self.assertEqual(decide(None, MARK, today=TODAY)[0], UNKNOWN)
        self.assertEqual(decide(registry(key(statut=UNKNOWN)), MARK, today=TODAY)[0], UNKNOWN)

    def test_expired_and_stale(self):
        self.assertEqual(decide(registry(key(expire_le="2026-12-29")), MARK, today=TODAY)[0], EXPIRED)
        self.assertEqual(decide(registry(key(expire_le="2026-12-30")), MARK, today=TODAY)[0], TRUSTED)
        self.assertEqual(decide(registry(key(statut=EXPIRED)), MARK, today=TODAY)[0], EXPIRED)
        self.assertEqual(decide(registry(key(verifie_le="2026-06-01")), MARK, today=TODAY)[0], UNKNOWN)

    def test_a_refusal_wins_even_in_a_broken_registry(self):
        for status in (SUSPENDED, COMPROMISED, REVOKED):
            broken = registry(key(statut=status, revoque_le=None, motif=None))
            self.assertEqual(decide(broken, MARK, today=TODAY)[0], status)
        doubled = registry(key(), key(key_id="autre", statut=REVOKED, revoque_le="2026-12-01", motif="x"))
        self.assertEqual(decide(doubled, MARK, today=TODAY)[0], REVOKED)

    def test_a_retired_key_is_recognised_in_every_spelling(self):
        spaced = "-".join(MARK[i : i + 4] for i in range(0, 40, 4))
        for mark, kind in (("0x" + MARK, "gpg"), (spaced, "gpg"), (MARK[-16:].upper(), "gpg"), (MARK, "ssh")):
            for status in (COMPROMISED, REVOKED):
                retired = key(key_id="r", empreinte=mark, type=kind, statut=status, motif="x")
                both = registry(retired | {"revoque_le": "2026-12-01"}, key())
                with self.subTest(mark=mark, kind=kind, status=status):
                    self.assertEqual(decide(both, MARK, "gpg", TODAY)[0], status)
                    self.assertTrue(signing_keys.validate(both, TODAY))
                    self.assertTrue(list(drift({"keys": both["keys"][:1]}, both)))
        for mark, kind in (
            ("OPENPGP4FPR:" + MARK, "gpg"),
            ("sha1 " + MARK, "gpg"),
            (MARK[:20] + "_" + MARK[20:], "gpg"),
            (MARK[:20] + "\u200b" + MARK[20:], "gpg"),
            (MARK[-8:], "gpg"),
            ("https://e|https://example.invalid/w.yml@refs/heads/main", "sigstore"),
        ):
            retired = key(key_id="r", empreinte=mark, type=kind, statut=REVOKED, motif="x")
            both = registry(retired | {"revoque_le": "2026-12-01"}, key())
            with self.subTest(mark=mark):
                self.assertTrue(signing_keys.validate(both, TODAY))
                self.assertNotEqual(decide(both, MARK, "gpg", TODAY)[0], TRUSTED)
        self.assertFalse(signing_keys.same("", ""))
        self.assertFalse(signing_keys.same("cd" * 8, MARK))
        # Un identifiant court ne suffit jamais pour approuver.
        self.assertEqual(decide(registry(key(empreinte=MARK[-16:])), MARK, "gpg", TODAY)[0], UNKNOWN)

    def test_invalid_registries_never_approve(self):
        private = "-----BEGIN " + "PRIVATE KEY-----"
        cases = (
            {"approuve_par": None},
            {"approuve_par": "Claude"},
            {"approuve_par": "bot"},
            {"empreinte": ""},
            {"source": "http://example.invalid"},
            {"preuve": None},
            {"verifie_le": None},
            {"verifie_le": "2027-01-01"},
            {"verifie_le": "hier"},
            {"statut": "OK"},
            {"type": "maison"},
            {"motif": private},
            {"remplace": "fantome"},
        )
        for change in cases:
            with self.subTest(change):
                self.assertTrue(signing_keys.validate(registry(key(**change)), TODAY))
                self.assertNotEqual(decide(registry(key(**change)), MARK, today=TODAY)[0], TRUSTED)
        self.assertTrue(signing_keys.validate(registry(key(statut=REVOKED)), TODAY))
        for shape in ([], {"schema": 2, "keys": []}, {"schema": 1}, registry({"key_id": "x"}), registry(3)):
            self.assertTrue(signing_keys.validate(shape, TODAY))
        self.assertTrue(signing_keys.validate(registry(key(), key()), TODAY))


class Drift(unittest.TestCase):
    dead = key(statut=COMPROMISED, revoque_le="2026-12-29", motif="fuite")

    def test_reactivation_and_removal(self):
        self.assertTrue(list(drift(registry(self.dead), registry(key()))))
        self.assertTrue(list(drift(registry(self.dead), {"keys": []})))
        self.assertTrue(list(drift(registry(self.dead), registry(self.dead, key(key_id="nouveau nom")))))
        revoked = self.dead | {"statut": REVOKED}
        self.assertTrue(list(drift(registry(revoked), registry(self.dead))))
        self.assertEqual(list(drift(registry(self.dead), registry(revoked))), [])

    def test_fingerprint_is_immutable(self):
        self.assertTrue(list(drift(registry(), registry(key(empreinte="cd" * 20)))))
        draft = key(statut=UNKNOWN)
        self.assertEqual(list(drift(registry(draft), registry(draft | {"empreinte": "cd" * 20}))), [])

    def test_rotation(self):
        new = key(key_id="essai-2", empreinte="cd" * 20, remplace="essai")
        after = registry(self.dead, new)
        self.assertEqual(signing_keys.validate(after, TODAY), [])
        self.assertEqual(list(drift(registry(), after)), [])
        self.assertEqual(decide(after, "cd" * 20, today=TODAY)[0], TRUSTED)
        self.assertEqual(decide(after, MARK, today=TODAY)[0], COMPROMISED)


class Files(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "clés.json"
        self.path.write_text(json.dumps(registry()), encoding="utf-8")

    def test_tampering_is_detected(self):
        _, seen = signing_keys.load(self.path)
        self.assertEqual(signing_keys.load(self.path, seen)[1], seen)
        self.path.write_text(json.dumps(registry(key(editeur="Autre"))), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "altéré"):
            signing_keys.load(self.path, seen)
        self.assertEqual(quiet("verify", "--registry", self.path, "--sha256", seen)[0], 2)

    def test_restrict(self):
        _, seen = signing_keys.load(self.path)
        new = signing_keys.restrict(self.path, "essai", COMPROMISED, "fuite", seen, "CVE-0", TODAY)
        data, now = signing_keys.load(self.path)
        self.assertEqual((now, data["keys"][0]["revoque_le"]), (new, "2026-12-30"))
        self.assertEqual(decide(data, MARK, today=TODAY), (COMPROMISED, "fuite"))
        with self.assertRaisesRegex(ValueError, "réactivation"):
            signing_keys.restrict(self.path, "essai", SUSPENDED, "retour", new, today=TODAY)
        with self.assertRaisesRegex(ValueError, "altéré"):
            signing_keys.restrict(self.path, "essai", REVOKED, "tardif", seen, today=TODAY)
        for name, status, reason in (
            ("essai", TRUSTED, "x"),
            ("absente", REVOKED, "x"),
            ("essai", REVOKED, " "),
        ):
            with self.assertRaises(ValueError):
                signing_keys.restrict(self.path, name, status, reason, new, today=TODAY)
        self.assertEqual([x.name for x in self.path.parent.iterdir()], [self.path.name])

    def test_a_compromise_can_always_be_declared(self):
        broken = registry(key(), key(key_id="autre", empreinte="cd" * 20, approuve_par="bot"))
        self.path.write_text(json.dumps(broken), encoding="utf-8")
        seen = signing_keys.load(self.path)[1]
        with self.assertRaisesRegex(ValueError, "avis sensible"):
            signing_keys.restrict(self.path, "essai", REVOKED, "x", seen, "password=" + "Zq7fAkE0", TODAY)
        signing_keys.restrict(self.path, "essai", COMPROMISED, "fuite", seen, today=TODAY)
        self.assertEqual(decide(signing_keys.load(self.path)[0], MARK, today=TODAY)[0], COMPROMISED)

    def test_concurrent_changes(self):
        _, seen = signing_keys.load(self.path)

        def one(index):
            try:
                return signing_keys.restrict(self.path, "essai", SUSPENDED, f"motif {index}", seen)
            except (ValueError, RuntimeError):
                return None

        with ThreadPoolExecutor(8) as pool:
            won = [x for x in pool.map(one, range(24)) if x]
        self.assertEqual(won, [signing_keys.load(self.path)[1]])
        self.path.with_name(self.path.name + ".lock").touch()
        with self.assertRaisesRegex(RuntimeError, "en cours"):
            signing_keys.restrict(self.path, "essai", SUSPENDED, "x", won[0])

    def test_command_line(self):
        self.assertEqual(quiet("verify", "--registry", self.path)[0], 0)
        self.assertEqual(quiet("audit", "--registry", self.path)[0], 0)
        self.assertIn(MARK, quiet("inventory", "--registry", self.path)[1])
        before = self.path.read_bytes()
        command = ("restrict", "essai", "--statut", REVOKED, "--motif", "essai", "--registry", self.path)
        self.assertEqual(quiet(*command)[0], 0)
        self.assertEqual(quiet("restrict", "absente", *command[2:])[0], 2)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(quiet(*command, "--write")[0], 0)
        self.assertIn(REVOKED, quiet("audit", "--registry", self.path)[1])
        self.path.write_text(json.dumps(registry(key(approuve_par="agent"))), encoding="utf-8")
        self.assertEqual(quiet("verify", "--registry", self.path)[0], 1)
        self.assertEqual(quiet("audit", "--registry", self.path)[0], 1)
        self.assertEqual(quiet("verify", "--registry", self.path.parent / "absent")[0], 2)

    def test_base_revision(self):
        root = self.path.parent / "dépôt"
        place = root / "dev-accelerator/v50/TRUSTED-SIGNING-KEYS.json"
        place.parent.mkdir(parents=True)
        place.write_text(json.dumps(registry(Drift.dead)), encoding="utf-8")

        def git(*args):
            identity = [
                "-c",
                "user.name=t",
                "-c",
                "user.email=t@example.invalid",
                "-c",
                "commit.gpgsign=false",
            ]
            subprocess.run(["git", "-C", str(root), *identity, *args], check=True, capture_output=True)  # noqa: S603, S607

        git("init", "-q")
        git("commit", "-q", "--allow-empty", "-m", "vide")
        git("add", "-A")
        git("commit", "-qm", "registre")
        self.assertEqual(signing_keys.base_registry(root, "HEAD"), registry(Drift.dead))
        self.assertEqual(signing_keys.base_registry(root, "HEAD~1"), {"keys": []})
        with self.assertRaises(ValueError):
            signing_keys.base_registry(root, "absente")


class Published(unittest.TestCase):
    def test_registry(self):
        data, _ = signing_keys.load()
        self.assertEqual(signing_keys.validate(data), [])
        self.assertNotIn(TRUSTED, {x["statut"] for x in data["keys"]})
        self.assertEqual(decide(data, "9CADCCB9C9881EDC", "minisign")[0], COMPROMISED)
        with mock.patch.object(signing_keys, "base_registry", return_value=copy.deepcopy(data)):
            self.assertEqual(quiet("verify", "--base", "main")[0], 0)

    def test_cve_is_known_without_a_fix(self):
        _, facts, gaps = cves.assess(cves.load(), "CVE-2026-161333")
        self.assertEqual((facts["cwe"], facts["derniere_affectee"], gaps), (["CWE-321"], "26.11.25", []))
        self.assertNotIn("corrige", facts)


def answers(**changes):
    """Réponses simulées des trois sources. Une valeur None simule une panne."""
    version = {"version": "0", "lessThanOrEqual": "2.0"}
    cna = {
        "cveMetadata": {"state": "PUBLISHED", "datePublished": "2026-12-29T01:00:00Z"},
        "containers": {
            "cna": {
                "affected": [{"versions": [version]}],
                "problemTypes": [{"descriptions": [{"cweId": "CWE-321"}, {"description": "texte"}]}],
                "metrics": [{"cvssV3_1": {}}, {"cvssV4_0": {"baseScore": 7.7}}],
            }
        },
    }
    osv = {
        "published": "2026-12-29",
        "database_specific": {"cwe_ids": ["CWE-321"]},
        "affected": [
            {"ranges": [{"type": "SEMVER", "events": [{"introduced": "0"}, {"last_affected": "2.0"}]}]}
        ],
    }
    nvd = {
        "vulnerabilities": [
            {
                "cve": {
                    "vulnStatus": "Received",
                    "weaknesses": [{"description": [{"value": "CWE-321"}, {"value": "NVD-noinfo"}]}],
                    "metrics": {"cvssMetricV40": [{"cvssData": {"baseScore": 7.7}}]},
                }
            }
        ]
    }
    table = {"cveawg": cna, "osv": osv, "nvd": nvd} | changes

    def get(url, body=None):
        data = next(v for k, v in table.items() if k in url)
        if data is None:
            raise OSError("panne")
        return copy.deepcopy(data), None

    return get


class Advisories(unittest.TestCase):
    name = "CVE-2026-0001"

    def assess(self, now=NOW, **changes):
        cache = cves.refresh([self.name], answers(**changes), NOW)
        return cves.assess(cache, self.name, now)

    def test_agreement(self):
        status, facts, _ = self.assess()
        self.assertEqual((status, facts["cvss4"], facts["derniere_affectee"]), (cves.CONFIRMED, 7.7, "2.0"))

    def test_unavailable(self):
        self.assertEqual(self.assess(osv=None, nvd=None)[0], cves.CONFIRMED)
        status, facts, _ = self.assess(cveawg=None)
        self.assertEqual((status, facts["cwe"]), (cves.UNVERIFIED, ["CWE-321"]))
        self.assertEqual(
            self.assess(cveawg=None, osv=None, nvd={"vulnerabilities": []}), (cves.UNVERIFIED, {}, [])
        )
        self.assertEqual(cves.assess(None, self.name)[0], cves.UNVERIFIED)

    def test_contradiction(self):
        event = {"extracted_events": [{"fixed": "3.0"}, {"last_affected": "1.0"}]}
        other = {"affected": [{"ranges": [{"type": "GIT", "database_specific": event}]}], "withdrawn": "2026"}
        status, facts, gaps = self.assess(osv=other)
        self.assertEqual((status, facts["derniere_affectee"], len(gaps)), (cves.CONTRADICTORY, "2.0", 2))

    def test_stale_cache_keeps_known_facts(self):
        status, facts, _ = self.assess(now=NOW + timedelta(days=8))
        self.assertEqual((status, facts["etat"]), (cves.STALE, "PUBLISHED"))
        self.assertEqual(self.assess(now=NOW - timedelta(days=1))[0], cves.STALE)

    def test_a_failed_refresh_loses_nothing(self):
        first = cves.refresh([self.name, "CVE-2026-0002"], answers(), NOW)
        later = NOW + timedelta(days=8)
        lost = answers(cveawg=None, osv=None, nvd=None)
        cache = cves.refresh([self.name], lost, later, first)
        self.assertEqual(set(cache["cves"]), {self.name, "CVE-2026-0002"})
        for name in cache["cves"]:
            status, facts, _ = cves.assess(cache, name, later)
            self.assertEqual((status, facts["cvss4"]), (cves.STALE, 7.7))
        cache = cves.refresh([self.name], answers(), later, cache)
        self.assertEqual(cves.assess(cache, self.name, later)[0], cves.CONFIRMED)
        self.assertEqual(
            cves.refresh([self.name], lost, NOW, {"fetched_at": "x", "cves": {"y": None}})["cves"]["y"],
            {"lu_le": "x"},
        )
        cache["fetched_at"] = "2027-01-07T12:00:00"
        self.assertEqual(cves.assess(cache, self.name, later)[0], cves.CONFIRMED)

    def test_command_line(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "cache.json"
            with (
                mock.patch.object(advisories, "fetch", answers()),
                contextlib.redirect_stdout(io.StringIO()) as out,
                contextlib.redirect_stderr(io.StringIO()),
            ):
                self.assertEqual(cves.main(["refresh", self.name, "--cache", str(path)]), 0)
                self.assertEqual(cves.main(["show", "--cache", str(path)]), 0)
                self.assertEqual(cves.main(["show", "CVE-2026-9999", "--cache", str(path)]), 1)
                self.assertEqual(cves.main(["refresh", "x; rm", "--cache", str(path)]), 2)
            self.assertIn(cves.CONFIRMED, out.getvalue())
            path.write_text('{"schema": 2, "fetched_at": "2026-12-30T00:00:00+00:00"}', encoding="utf-8")
            self.assertIsNone(cves.load(path))
            self.assertIsNone(cves.load(path.parent / "absent"))

    def test_only_known_hosts(self):
        with self.assertRaises(ValueError):
            advisories.fetch("https://example.invalid/api")


if __name__ == "__main__":
    unittest.main()
