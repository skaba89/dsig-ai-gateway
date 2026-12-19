"""P04 model qualification is strict and does not change runtime settings."""
from __future__ import annotations

import copy
import io
import sys
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "scripts/qualification"))
import check_model_profile as profile  # noqa: E402
import qualify  # noqa: E402


class StrictQualification(unittest.TestCase):
    def test_exact_oracles(self):
        cases = {case[0]: case[2:] for case in qualify.CASES}
        for case, valid, invalid in (
            ("arith", "4", "14"),
            ("arith2", "45.", "450"),
            ("capitale", "Conakry", "Pas Conakry"),
            ("traduction", "Hello!", "ships"),
            ("extraction_date", "15 mars 2026", "115 mars 2026"),
            ("extraction_montant", "48\u202f500\u00a0000 GNF", "148500000"),
            ("sentiment", "NÉGATIF", "non négatif"),
            ("oui_non", "Non", "non conforme"),
        ):
            with self.subTest(case=case):
                self.assertTrue(qualify.judge(valid, *cases[case]))
                self.assertFalse(qualify.judge(invalid, *cases[case]))
        self.assertFalse(qualify.judge(None, ["4"], []))

    def test_local_transport_cannot_redirect_or_use_proxy(self):
        with patch.object(urllib.request, "build_opener") as make_opener:
            req = urllib.request.Request("http://127.0.0.1:18080/v1/chat")
            qualify.local_open(req, 5)
            proxy, redirect = make_opener.call_args.args
            self.assertEqual(proxy.proxies, {})
            self.assertIsNone(redirect.redirect_request(req, None, 307, "redirect", {}, "http://example.org"))
        for url in ("http://example.org/v1/chat", "http://127.0.0.1:80@example.org/v1/chat",
                    "http://127.0.0.1:80/v1/chat?redirect=x", "http://127.0.0.1:0/v1/chat"):
            with self.assertRaises(ValueError):
                qualify.local_open(urllib.request.Request(url), 5)

    def test_call_counts_malformed_json_and_network_failure(self):
        class Response(io.BytesIO):
            status = 200

        url = "http://127.0.0.1:18080/v1/chat"
        for raw in (b"not json", b"[]", b"null"):
            with patch.object(qualify, "local_open", return_value=Response(raw)):
                status, payload, _ = qualify.call(url, "fake", "prompt", "model")
                self.assertEqual((status, payload), (200, {}))
        with patch.object(qualify, "local_open", side_effect=TimeoutError):
            status, payload, _ = qualify.call(url, "fake", "prompt", "model")
            self.assertEqual((status, payload), (0, {}))

    def test_explicit_model_identity(self):
        self.assertTrue(qualify.valid_result(200, {"model": "small", "text": "4"}, "small", ["4"], []))
        self.assertFalse(qualify.valid_result(200, {"model": "big", "text": "4"}, "small", ["4"], []))
        self.assertFalse(qualify.valid_result(200, {"text": "4"}, None, ["4"], []))
        self.assertFalse(qualify.valid_result(429, {"model": "small", "text": "4"}, "small", ["4"], []))
        self.assertFalse(qualify.valid_result(200, ["4"], "small", ["4"], []))


DIGEST = "sha256:" + "a" * 64


def passing_report(model="reference"):
    rows = [{"case": case, "run": run, "status": 200, "ok": True,
             "model": model, "text": expected[0]}
            for run in range(1, 4) for case, _, expected, _ in qualify.CASES]
    return {"model": model, "requested_model": model, "runs": 3,
            "verdict": "PASS", "oracle_version": qualify.ORACLE_VERSION, "declared_model_digest": DIGEST,
            "cases": len(rows), "passed": len(rows), "results": rows}


def registry_row(name="reference", defaults=None):
    return {"name": name, "engine": "ollama", "enabled": True,
            "tasks": ["chat"], "memory_mib": 5000,
            "default_for": ["chat"] if defaults is None else defaults}


class StaticProfile(unittest.TestCase):
    def test_strict_report_rechecks_answers_coverage_and_model(self):
        report = passing_report()
        self.assertTrue(profile.strict_report_passes(report, "reference", DIGEST))
        for change in (lambda r: r.pop("oracle_version"),
                       lambda r: r.update(requested_model=None),
                       lambda r: r.update(declared_model_digest="b" * 64),
                       lambda r: r["results"][0].update(text="14"),
                       lambda r: r["results"][0].update(model="fallback"),
                       lambda r: r["results"].__setitem__(1, r["results"][0]),
                       lambda r: r.update(runs=1)):
            broken = copy.deepcopy(report)
            change(broken)
            self.assertFalse(profile.strict_report_passes(broken, "reference", DIGEST))

    def test_profile_requires_declared_model_and_measured_peak(self):
        registry = {"models": [registry_row()]}
        p = profile.check_profile(registry, "reference", ["reference"], ["reference"],
                                  [passing_report()], {"reference": 4500}, 10000, 8000, digests={"reference": DIGEST})
        self.assertEqual(p, [])
        self.assertIn("memory_peak_not_measured:reference",
                      profile.check_profile(registry, "reference", ["reference"], ["reference"],
                                            [passing_report()], {}, 10000, 8000))
        self.assertIn("registry_underestimates_measured_peak:reference",
                      profile.check_profile(registry, "reference", ["reference"], ["reference"],
                                            [passing_report()], {"reference": 5500}, 10000, 8000))
        self.assertIn("insufficient_memory:reference",
                      profile.check_profile(registry, "reference", ["reference"], ["reference"],
                                            [passing_report()], {"reference": 4500}, 7000, 8000))

    def test_missing_model_is_rejected_even_when_installed(self):
        registry = {"models": [registry_row()]}
        p = profile.check_profile(registry, "unknown", ["unknown"], ["unknown"], [], {}, 20000, 12288)
        self.assertIn("not_in_registry:unknown", p)

    def test_no_hidden_default_or_fallback(self):
        reference = registry_row()
        reference["fallback"] = "small"
        registry = {"models": [reference, registry_row("small", [])]}
        p = profile.check_profile(registry, "small", ["reference", "small"], ["reference", "small"],
                                  [passing_report("small")], {"small": 4000, "reference": 4000}, 10000, 8000)
        self.assertIn("registry_chat_default_conflicts_with_declared_default", p)
        self.assertIn("automatic_fallback_configured:reference", p)
        self.assertIn("strict_report_missing_or_failed:reference", p)

    def test_embedding_model_cannot_be_a_generation_candidate(self):
        registry = {"models": [registry_row("bge-m3:latest")]}
        p = profile.check_profile(registry, "bge-m3:latest", ["bge-m3:latest"], [], [], {}, 10000, 8000)
        self.assertEqual(p, ["embedding_model_in_generation:bge-m3:latest"])


if __name__ == "__main__":
    unittest.main()
