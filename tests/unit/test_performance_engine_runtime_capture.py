from __future__ import annotations

import argparse
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import performance_engine_runtime_capture as runtime  # noqa: E402


class RuntimeCaptureTests(unittest.TestCase):
    def test_fixture_cgroup_v2_numbers_only(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            group = root / "demo-ollama"
            group.mkdir()
            (group / "cpu.stat").write_text("usage_usec 12345\nsecret not-a-number\n")
            (group / "memory.current").write_text("1234\n")
            (group / "memory.max").write_text("max\n")
            (group / "memory.events").write_text("oom 5\noom_kill 1\n")
            self.assertEqual(runtime.cgroup_arg(f"ollama={group}", root), ("ollama", group))
            result = runtime.cgroup_snapshot(group)
            self.assertEqual(result["memory_current_bytes"], 1234)
            self.assertIsNone(result["memory_max_bytes"])
            self.assertEqual(result["cpu_stat"], {"usage_usec": 12345})
            self.assertNotIn("secret", json.dumps(result))
            with self.assertRaises(argparse.ArgumentTypeError):
                runtime.cgroup_arg(f"ollama={root}", root)

    def test_interval_formula_and_reset_not_zero(self):
        def sample(t, total, idle, usage, oom):
            return {"offset_s": t, "host": {"cpu_total_ticks": total, "cpu_idle_ticks": idle,
                                            "memory_kib": {"MemAvailable": 100}},
                    "cgroups": {"ollama": {"cpu_stat": {"usage_usec": usage},
                                           "memory_current_bytes": 100, "memory_events": {"oom": oom}}}}
        rows = [sample(0, 100, 50, 1_000_000, 3), sample(1, 200, 80, 2_500_000, 4),
                sample(2, 300, 100, 10, 0)]
        runtime.derive(rows)
        self.assertEqual(rows[1]["host_cpu_percent"], 70)
        self.assertEqual(rows[1]["cgroups"]["ollama"]["cpu_core_percent"], 150)
        self.assertIsNone(rows[2]["cgroups"]["ollama"]["cpu_core_percent"])
        report = runtime.summary(rows, ["ollama"])
        self.assertIsNone(report["cgroups"]["ollama"]["events_delta"]["oom"])
        self.assertEqual(report["cgroups"]["ollama"]["peak_memory_bytes"], 100)

    @unittest.skipUnless(Path("/proc/stat").exists(), "Linux procfs only")
    def test_real_local_read_only_host_sampling_not_contabo(self):
        report = runtime.capture(0.25, 0.25, {}, "test-run")
        self.assertEqual(report["capture_status"], "CAPTURED")
        self.assertGreaterEqual(len(report["samples"]), 2)
        self.assertGreater(report["summary"]["min_host_mem_available_kib"], 0)
        self.assertFalse(report["production_qualified"])
