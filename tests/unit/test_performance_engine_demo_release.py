"""Exercise the candidate release/rollback guard with fake Docker only."""
from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "performance_engine_demo_release.sh"
OLD, NEW = "sha256:" + "a" * 64, "sha256:" + "b" * 64


class DemoReleaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.log = self.root / "calls"
        self.env = {**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}", "FAKE_CALLS": str(self.log),
                    "FAKE_OLD": OLD, "FAKE_NEW": NEW}
        self.env.pop("DSIG_CONFIRM_DEMO_RELEASE", None)
        self._command("hostname", '#!/bin/sh\necho demo-host\n')
        self._command("docker", '''#!/bin/bash
set -eu
printf '%s\\n' "$*" >> "$FAKE_CALLS"
case "$*" in
  *"config --format json"*)
    if [[ ${FAKE_UNSAFE:-} == yes ]]; then
      echo '{"services":{"ollama":{"ports":[{"host_ip":"0.0.0.0"}]}}}'
    else
      echo '{"services":{"gateway":{"ports":[{"host_ip":"127.0.0.1"}],"environment":{"SECRET":"test-fake-only"}},"ollama":{}}}'
    fi;;
  *"ps -q"*) echo fake-container;;
  *"com.docker.compose.project"*) echo "${FAKE_PROJECT:-engine-demo}";;
  *"com.docker.compose.service"*"{{.Image}}"*) echo "gateway $FAKE_OLD";;
  *"com.docker.compose.service"*) echo "gateway";;
  *"HostConfig.Memory"*)
    if [[ ${FAKE_RUNTIME_UNSAFE:-} == yes ]]; then
      echo '12884901888 8000000000 "host" null'
    else
      echo '12884901888 8000000000 "bridge" {"8080/tcp":[{"HostIp":"127.0.0.1","HostPort":"18080"}]}'
    fi;;
  *".Config.Env"*) printf 'AI_MODEL=qwen3:8b\\nAI_ALLOWED_MODELS=qwen3:8b\\nAI_NUM_THREAD=8\\nUNKNOWN=never-print-secret\\n';;
  *"image inspect --format"*) echo "$FAKE_NEW";;
  *"inspect --format {{.Image}}"*) echo "$FAKE_OLD";;
  *"image inspect"*) :;;
  *"tag "*) :;;
  *" up -d "*) :;;
  *" ps "*) :;;
  *) exit 99;;
esac
''')
        for file in ("demo.env", "demo.yaml"):
            (self.root / file).touch()

    def _command(self, name, contents):
        path = self.bin / name
        path.write_text(contents)
        path.chmod(0o700)

    def invoke(self, mode, image=NEW, *, project="engine-demo", confirmation=False):
        env = self.env.copy()
        if confirmation:
            env["DSIG_CONFIRM_DEMO_RELEASE"] = "I_CONFIRM_SYNTHETIC_DEMO"
        return subprocess.run(["bash", str(SCRIPT), mode, "contabo", "demo-host", project, "gateway", str(image),
                               str(self.root / "state"), str(self.root / "demo.env"), str(self.root / "demo.yaml")],
                              env=env, text=True, capture_output=True, timeout=10)

    def test_plan_and_confirmation_do_not_mutate(self):
        r = self.invoke("plan")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("test-fake-only", r.stdout)
        self.assertEqual(self.invoke("apply").returncode, 2)
        self.assertNotIn(" up -d ", self.log.read_text())
        self.assertNotIn("tag ", self.log.read_text())
        self.assertFalse((self.root / "state").exists())

    def test_apply_and_rollback_only_scoped_fake_compose(self):
        r = self.invoke("apply", confirmation=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        snap = next((self.root / "state").glob("*-rollback.*"))
        self.assertEqual(snap.read_text().splitlines(), ["demo-host", "engine-demo", "gateway", "contabo", OLD])
        self.assertEqual(snap.stat().st_mode & 0o777, 0o600)
        r = self.invoke("rollback", snap, confirmation=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        logs = self.log.read_text()
        self.assertIn(f"tag {NEW}", logs)
        self.assertIn(f"tag {OLD}", logs)
        up = [line for line in logs.splitlines() if " up -d " in line]
        self.assertEqual(len(up), 2)
        self.assertTrue(all("-p engine-demo" in line and "--no-deps --no-build --pull never gateway" in line for line in up))
        self.assertNotIn(" down ", logs)

    def test_runtime_inspect_explicit_and_no_secret_output(self):
        self.env["DSIG_INSPECT_DEMO_RUNTIME"] = "I_CONFIRM_SYNTHETIC_DEMO"
        r = self.invoke("plan")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('"AI_MODEL": "qwen3:8b"', r.stdout)
        self.assertIn('"memory_limit_bytes": 12884901888', r.stdout)
        self.assertNotIn("never-print-secret", r.stdout)
        self.env["FAKE_RUNTIME_UNSAFE"] = "yes"
        self.assertNotEqual(self.invoke("plan").returncode, 0)
        self.assertNotIn(" up -d ", self.log.read_text())

    def test_reject_unsafe_ports_wrong_project_and_mutable_image(self):
        self.assertEqual(self.invoke("plan", project="production").returncode, 2)
        self.env["FAKE_UNSAFE"] = "yes"
        self.assertNotEqual(self.invoke("plan").returncode, 0)
        self.env.pop("FAKE_UNSAFE")
        self.env["FAKE_PROJECT"] = "production"
        self.assertEqual(self.invoke("apply", confirmation=True).returncode, 2)
        self.env.pop("FAKE_PROJECT")
        self.assertEqual(self.invoke("plan", "gateway:latest").returncode, 2)
        self.assertNotIn(" up -d ", self.log.read_text())
