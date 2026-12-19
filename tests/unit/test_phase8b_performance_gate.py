"""Contract tests only: mocked Docker/HTTP, not measurements on a VPS."""
from __future__ import annotations

import sys
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import phase8b_performance_gate as gate  # noqa: E402

PROJECT = "phase8b-test-demo"
TARGET = "http://127.0.0.1:19080"
GW = "a" * 64
OL = "b" * 64


def rows_for_gate(repeat: int = 2) -> list:
    rows = []
    for phase, proto, c, n in [
        ("cold", "legacy", 1, 1),
        *[("warm", p, c, c * repeat) for p in ("legacy", "sse") for c in (1, 2)],
    ]:
        rows.extend({"phase": phase, "protocol": proto, "concurrency": c,
                     "model": gate.MODEL, "outcome": "ok", "latency_s": 2.0,
                     "ttft_s": 0.3 if proto == "sse" else None,
                     "completion_tokens": 10, "effective_tokens_s": 5.0} for _ in range(n))
    return rows


class GateTests(unittest.TestCase):
    def test_complete_replays_pass_all_groups(self):
        groups, ok = gate.summarize_gate(rows_for_gate(), 2)
        self.assertTrue(ok)
        self.assertEqual(len(groups), 5)
        self.assertEqual(sum(r["success"] for r in groups), 13)
        self.assertEqual(groups[-1]["latency_s"], {"n": 4, "p50": 2.0, "p95": 2.0})

    def test_no_pass_with_missing_samples_or_wrong_model_or_timeout(self):
        for mutation in ({"latency_s": 999}, {"ttft_s": None}, {"outcome": "client_timeout"},
                         {"model": "qwen3:4b-q4_K_M"}, {"completion_tokens": None}):
            rows = rows_for_gate()
            rows[-1].update(mutation)
            _, ok = gate.summarize_gate(rows, 2)
            self.assertFalse(ok)
        self.assertFalse(gate.summarize_gate(rows_for_gate()[:-1], 2)[1])
        self.assertFalse(gate.summarize_gate([], 2)[1])

    def test_memory_observation_fail_closed(self):
        for n in (None, 0, 3 * 1024**2 - 1):
            with self.assertRaises(gate.Refused):
                gate.verify_resource_sample({"host": {"memory_kib": {"MemAvailable": n}}})
        with self.assertRaises(gate.Refused):
            gate.validate_peak_resources({"cgroups": {"gateway": {"peak_memory_bytes": 1,
                                             "events_delta": {"oom": 0, "oom_kill": None}}}})


class IsolationTests(unittest.TestCase):
    def fixtures(self):
        net = PROJECT + "-private"
        gw = {"id": GW, "pid": 1, "started": "candidate", "restarts": 0,
              "memory_bytes": 512 * 1024**2, "nano_cpus": 500_000_000,
              "networks": {net: {}}, "ports": {"8000/tcp": [{"HostIp": "127.0.0.1", "HostPort": "19080"}]},
              "mounts": [{"Type": "bind", "RW": False}]}
        ol = {"id": OL, "pid": 2, "started": "candidate", "restarts": 0,
              "memory_bytes": 4 * 1024**3, "nano_cpus": 2_000_000_000,
              "networks": {net: {"Aliases": ["ollama"]}},
              "ports": {"11434/tcp": [{"HostIp": "127.0.0.1", "HostPort": "19081"}]},
              "mounts": [{"Type": "volume", "RW": True, "Destination": "/root/.ollama",
                          "Name": PROJECT + "-models"}]}
        return gw, ol

    def audit(self, gw, ol, participants=None, backend="OLLAMA_URL=http://ollama:11434"):
        if participants is None:
            participants = {GW: {}, OL: {}}
        with (patch.object(gate, "container", side_effect=[gw, ol]),
              patch.object(gate, "formatted", return_value=[True, "bridge", participants]),
              patch.object(gate, "docker", return_value=backend)):
            return gate.verify_isolation(PROJECT, TARGET)

    def test_isolated_manual_compose_labels_and_loopback(self):
        self.assertEqual(self.audit(*self.fixtures())["ollama"]["id"], OL)

    def test_wrong_port_and_production_volume_and_foreign_member_refused(self):
        gw, ol = self.fixtures()
        gw["ports"]["8000/tcp"][0]["HostPort"] = "19082"
        with self.assertRaises(gate.Refused):
            self.audit(gw, ol)
        gw, ol = self.fixtures()
        ol["mounts"][0]["Name"] = "dsig-ai-gateway_models"
        with self.assertRaises(gate.Refused):
            self.audit(gw, ol)
        with self.assertRaises(gate.Refused):
            self.audit(*self.fixtures(), participants={GW: {}, OL: {}, "c" * 64: {}})
        with self.assertRaises(gate.Refused):
            self.audit(*self.fixtures(), backend="OLLAMA_URL=http://production:11434")

    def test_production_project_and_unlabelled_refused_before_docker(self):
        with patch.object(gate, "docker") as cli, self.assertRaises(gate.Refused):
            gate.verify_isolation("dsig-ai-gateway", TARGET)
        cli.assert_not_called()

    def test_non_loopback_published_port_rejected(self):
        values = [True, 1, "x", False, 0, 512 * 1024**2, 500_000_000, "candidate",
                  {"8000/tcp": [{"HostIp": "0.0.0.0", "HostPort": "19080"}]}, {}, []]
        with (patch.object(gate, "docker", return_value=GW),
              patch.object(gate, "formatted", return_value=values), self.assertRaises(gate.Refused)):
            gate.container(PROJECT, "gateway")


class RunTests(unittest.IsolatedAsyncioTestCase):
    async def test_pre_warmed_engine_refused_without_network_request(self):
        gw, ol = IsolationTests().fixtures()
        containers = {"gateway": gw, "ollama": ol}
        report = {"samples": []}
        with (patch.object(gate, "verify_isolation", return_value=containers),
              patch.object(gate, "cgroups", return_value={}),
              patch.object(gate.runtime, "snapshot", return_value={
                  "host": {"memory_kib": {"MemAvailable": 12 * 1024**2}}, "cgroups": {},
              }),
              patch.object(gate, "residency", return_value={gate.MODEL}),
              patch.object(gate.httpx, "AsyncClient") as client):
            with self.assertRaisesRegex(gate.Refused, "candidate_model_already_loaded"):
                await gate.run(Namespace(project=PROJECT, target=TARGET), [], report)
            client.assert_not_called()


if __name__ == "__main__":
    unittest.main()
