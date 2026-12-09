"""V19 : porte de mise en production (REC tolérante, PRD stricte)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import release_gate  # noqa: E402

D = "sha256:" + "a" * 64


def manifest(signed=True, trivy="PASS", ref_suffix=f"@{D}"):
    img = lambda n: {"ref": f"ghcr.io/skaba89/dsig-ai-{n}{ref_suffix}", "trivy": trivy,  # noqa: E731
                     "sbom_sha256": "b" * 64, "signed": signed}
    return {"version": "0.5.0", "images": {"gateway": img("gateway"), "ml": img("ml")}}


@pytest.fixture
def env(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    pub = tmp_path / "cosign.pub"
    pub.write_text("-----BEGIN PUBLIC KEY-----\nx\n-----END PUBLIC KEY-----\n")
    return state, pub


def qualified(state, verdict="GO"):
    (state / "ovh-qualification-20261209T100000Z.json").write_text(json.dumps({"verdict": verdict}))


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
