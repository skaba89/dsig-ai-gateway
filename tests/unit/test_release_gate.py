"""V19 : porte de mise en production (REC tolérante, PRD stricte)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import release_gate  # noqa: E402

D = "sha256:" + "a" * 64
COMMIT = "b" * 40
HOST = "c" * 64


def manifest(signed=True, trivy="PASS", ref_suffix=f"@{D}"):
    img = lambda n: {"ref": f"ghcr.io/skaba89/dsig-ai-{n}{ref_suffix}", "trivy": trivy,  # noqa: E731
                     "sbom_sha256": "b" * 64, "signed": signed}
    return {"version": "0.5.0", "commit": COMMIT, "images": {"gateway": img("gateway"), "ml": img("ml")}}


@pytest.fixture
def env(tmp_path, monkeypatch):
    state = tmp_path / "state"
    state.mkdir()
    pub = tmp_path / "cosign.pub"
    pub.write_text("-----BEGIN PUBLIC KEY-----\nx\n-----END PUBLIC KEY-----\n")
    monkeypatch.setattr(release_gate, "host_fingerprint", lambda: HOST)
    return state, pub


def qualified(state, verdict="GO", **overrides):
    report = {"verdict": verdict, "mode": "release", "execution": "target", "commit": COMMIT,
              "profile": "ultra-lite", "host": HOST, "gateway_image": manifest()["images"]["gateway"]["ref"],
              "steps": release_gate.REQUIRED_OVH_STEPS}
    (state / "ovh-qualification-20261209T100000Z.json").write_text(json.dumps(report | overrides))


def runner(cosign=0, budget=0, calls=None):
    def run(cmd):
        if calls is not None:
            calls.append(cmd)
        return cosign if cmd[0] == "cosign" else budget
    return run


def test_prd_allowed_only_with_verified_signature_qualification_and_budget(env):
    state, pub = env
    qualified(state)
    calls = []
    r = release_gate.evaluate(manifest(), "prd", state_dir=state, pubkey=pub, run=runner(calls=calls))
    assert r["verdict"] == "ALLOWED" and r["blocking"] == []
    cosign = [c for c in calls if c[0] == "cosign"]
    assert len(cosign) == 2 and all("--key" in c and c[-1].endswith(D) for c in cosign)
    assert all(f"git_sha={COMMIT}" in c for c in cosign)


@pytest.mark.parametrize(("kwargs", "run", "needle"), [
    ({"signed": False}, runner(), "signature"),
    ({}, runner(cosign=1), "signature"),                       # signature annoncée mais invalide
    ({"ref_suffix": ":0.5.0"}, runner(), "empreinte"),         # étiquette mobile refusée
    ({"trivy": "FAIL"}, runner(), "Trivy"),
    ({}, runner(budget=1), "budget"),
])
def test_prd_refusals(env, kwargs, run, needle):
    state, pub = env
    qualified(state)
    r = release_gate.evaluate(manifest(**kwargs), "prd", state_dir=state, pubkey=pub, run=run)
    assert r["verdict"] == "REFUSED" and any(needle in b for b in r["blocking"]), r


def test_prd_refused_without_go_qualification(env):
    state, pub = env
    assert release_gate.evaluate(manifest(), "prd", state_dir=state, pubkey=pub, run=runner())["verdict"] == "REFUSED"
    qualified(state, "NO-GO")
    r = release_gate.evaluate(manifest(), "prd", state_dir=state, pubkey=pub, run=runner())
    assert any("qualification" in b for b in r["blocking"])


@pytest.mark.parametrize("override", [
    {"mode": "audit"}, {"mode": "build"}, {"execution": "ci"},
    {"steps": {"audit": "PASS", "memory_budget": "GO"}},
    {"commit": "d" * 40}, {"gateway_image": "ghcr.io/skaba89/dsig-ai-gateway@sha256:" + "d" * 64},
    {"profile": "enterprise"}, {"host": "d" * 64},
])
def test_prd_requires_complete_matching_target_evidence(env, override):
    state, pub = env
    qualified(state, **override)
    verdict = release_gate.evaluate(manifest(), "prd", state_dir=state, pubkey=pub, run=runner())
    assert verdict["verdict"] == "REFUSED" and "qualification OVH" in verdict["blocking"][0]


def test_prd_rejects_malformed_latest_report_and_manifest_without_commit(env):
    state, pub = env
    qualified(state)
    (state / "ovh-qualification-20261209T110000Z.json").write_text("{invalide")
    evidence = manifest()
    del evidence["commit"]
    verdict = release_gate.evaluate(evidence, "prd", state_dir=state, pubkey=pub, run=runner())
    assert verdict["verdict"] == "REFUSED"
    assert any("commit complet" in issue for issue in verdict["blocking"])
    assert any("qualification OVH absente" in issue for issue in verdict["blocking"])


def test_rec_tolerates_unsigned_and_unqualified_but_warns(env):
    state, pub = env
    r = release_gate.evaluate(manifest(signed=False), "rec", state_dir=state, pubkey=pub, run=runner())
    assert r["verdict"] == "ALLOWED" and len(r["warnings"]) == 3   # 2 signatures + qualification


def test_rec_still_requires_digest_scan_and_budget(env):
    state, pub = env
    for m, run in ((manifest(ref_suffix=":latest"), runner()), (manifest(trivy="FAIL"), runner()),
                   (manifest(), runner(budget=1))):
        assert release_gate.evaluate(m, "rec", state_dir=state, pubkey=pub, run=run)["verdict"] == "REFUSED"


def test_missing_public_key_means_unsigned(tmp_path, env):
    state, _ = env
    qualified(state)
    r = release_gate.evaluate(manifest(), "prd", state_dir=state, pubkey=tmp_path / "absente.pub", run=runner())
    assert r["verdict"] == "REFUSED"


def test_cli_writes_pinned_env_file_only_when_allowed(tmp_path, env, monkeypatch):
    state, pub = env
    monkeypatch.setattr(release_gate, "_run", runner())
    m = tmp_path / "release.json"
    m.write_text(json.dumps(manifest(signed=False)))
    out = tmp_path / "release-rec.env"
    args = [str(m), "--env", "rec", "--out", str(out), "--state-dir", str(state), "--pubkey", str(pub)]
    assert release_gate.main(args) == 0
    assert out.read_text() == (f"GATEWAY_IMAGE=ghcr.io/skaba89/dsig-ai-gateway@{D}\n"
                               f"ML_IMAGE=ghcr.io/skaba89/dsig-ai-ml@{D}\n")
    out.unlink()
    args[2] = "prd"
    assert release_gate.main(args) == 1 and not out.exists()
    m.write_text("{pas du json")
    assert release_gate.main(args) == 2


@pytest.mark.skipif(os.name == "nt" or not shutil.which("bash"), reason="script de qualification Linux")
@pytest.mark.parametrize(("confirmed", "execution"), [(False, "target"), (True, "ci"), (True, "target")])
def test_qualification_script_records_which_image_and_steps_were_exercised(tmp_path, confirmed, execution):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    for name in ("24-ovh-qualification.sh", "release_gate.py"):
        shutil.copyfile(ROOT / "scripts" / name, scripts / name)
    (scripts / "lib.sh").write_text(
        "set -euo pipefail\nPROFILE=ultra-lite\nGATEWAY_PORT=18080\n"
        "log() { :; }\ndie() { printf '%s\\n' \"$*\" >&2; exit 1; }\n"
        f"git() {{ if [[ $1 == rev-parse ]]; then echo {COMMIT}; fi; }}\n"
        "compose() { printf '%064d\\n' 1; }\n"
        "docker() { printf '%s\\n' \"$TEST_GATEWAY_REF\"; }\n"
        "curl() { :; }\n"
    )
    for name in ("00-audit-vps", "20-memory-budget", "23-saas-regression", "10-backup", "21-ai-watchdog",
                 "22-inference-measure", "05-security"):
        (scripts / f"{name}.sh").write_text("exit 0\n")
    gateway_ref = manifest()["images"]["gateway"]["ref"]
    run_env = {**os.environ, "CONFIRM_OVH": "yes" if confirmed else "no", "QUALIFICATION_EXISTING_RELEASE": "yes",
               "QUALIFICATION_KEY": "synthetic-test", "TEST_GATEWAY_REF": gateway_ref,
               "GITHUB_ACTIONS": "true" if execution == "ci" else "false"}
    subprocess.run(["bash", "scripts/24-ovh-qualification.sh"], cwd=tmp_path, env=run_env, check=True)  # noqa: S603,S607
    report = release_gate.latest_qualification(tmp_path / "state")
    assert report["commit"] == COMMIT and report["execution"] == execution
    if confirmed:
        assert report["mode"] == "release" and report["gateway_image"] == gateway_ref
        assert report["steps"] == release_gate.REQUIRED_OVH_STEPS
    else:
        assert report["mode"] == "audit" and report["steps"]["install"] == "SKIPPED"
        assert not report["gateway_image"]
