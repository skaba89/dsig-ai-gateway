"""Offline contract tests of staging and measurement; no Docker or production access."""

from __future__ import annotations

import hashlib
import io
import json
import shutil
import sys
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "qualification"))
import v7_model_store as store  # noqa: E402
import v7_multimodel as bench  # noqa: E402

MODEL = "gsp-qwen3:1.7b"
V1 = Path("manifests/registry.ollama.ai/library/gsp-qwen3/1.7b")
V2 = Path("manifests-v2/ollama.com/library/gsp-qwen3/1.7b")


def make_store(root: Path, version: str) -> tuple[str, str]:
    blobs = root / "blobs"
    blobs.mkdir(parents=True)
    payload = b"synthetic-model-fixture"
    digest = hashlib.sha256(payload).hexdigest()
    (blobs / f"sha256-{digest}").write_bytes(payload)
    entry = {"size": len(payload), "digest": f"sha256:{digest}"}
    manifest_bytes = json.dumps({"schemaVersion": 2, "config": entry, "layers": [entry]}).encode()
    manifest_hash = hashlib.sha256(manifest_bytes).hexdigest()
    if version == "v2":
        manifest = root / V2
        manifest.parent.mkdir(parents=True)
        (blobs / f"sha256-{manifest_hash}").write_bytes(manifest_bytes)
        manifest.symlink_to(f"../../../../blobs/sha256-{manifest_hash}")
    else:
        manifest = root / V1
        manifest.parent.mkdir(parents=True)
        manifest.write_bytes(manifest_bytes)
    return manifest_hash, digest


def stage_model(root: Path, stage: Path) -> dict:
    def copier(source, model_root, relative, destination, guard, *, allow_missing=False):
        assert source == store.SOURCE and model_root == "/root/.ollama/models"
        found = root / relative
        if not found.exists() and not found.is_symlink() and allow_missing:
            return False
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(found, destination, follow_symlinks=False)
        return True

    stage.mkdir()
    with patch.object(store.shutil, "disk_usage", return_value=Mock(free=100 * store.GIB)):
        return store.copy_model(
            store.SOURCE, "/root/.ollama/models", MODEL, stage, lambda: None, copier=copier
        )


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_verified_copy_preserves_layout_and_source(tmp_path, version):
    source = tmp_path / "source"
    stage = tmp_path / "stage"
    manifest, digest = make_store(source, version)
    result = stage_model(source, stage)
    assert result["verified"] and result["layout"] == version
    assert result["manifest_sha256"] == manifest
    assert store.sha256(stage / "blobs" / f"sha256-{digest}") == digest
    assert (stage / (V2 if version == "v2" else V1)).is_symlink() == (version == "v2")
    assert store.sha256(source / "blobs" / f"sha256-{digest}") == digest


def test_v2_traversal_refused_without_copying_target(tmp_path):
    source = tmp_path / "source"
    make_store(source, "v2")
    manifest = source / V2
    manifest.unlink()
    manifest.symlink_to("../../../../../../etc/passwd")
    with pytest.raises(store.Refused, match="unsafe_v2_manifest_target"):
        stage_model(source, tmp_path / "stage")


def test_corrupt_blob_refused(tmp_path):
    source = tmp_path / "source"
    _, digest = make_store(source, "v2")
    path = source / "blobs" / f"sha256-{digest}"
    path.write_bytes(b"!" * len(path.read_bytes()))
    with pytest.raises(store.Refused, match="blob_integrity_failed"):
        stage_model(source, tmp_path / "stage")


def test_corrupt_v2_manifest_does_not_fall_back(tmp_path):
    source = tmp_path / "source"
    manifest, _ = make_store(source, "v2")
    (source / "blobs" / f"sha256-{manifest}").write_text("{}")
    with pytest.raises(store.Refused, match="v2_manifest_digest_mismatch"):
        stage_model(source, tmp_path / "stage")


@pytest.mark.parametrize(
    "data", [b'{"schemaVersion":2,"schemaVersion":2}', b'{"schemaVersion":2,"config":{},"layers":[{}]}']
)
def test_invalid_manifest_is_rejected(data):
    with pytest.raises(store.Refused):
        store.manifest_blobs(data)


def test_existing_directory_never_modified(tmp_path):
    (tmp_path / "sentinel").write_text("immutable")
    copier = Mock()
    with pytest.raises(store.Refused, match="model_stage_not_fresh"):
        store.copy_model(store.SOURCE, "/root/.ollama/models", MODEL, tmp_path, lambda: None, copier=copier)
    copier.assert_not_called()
    assert (tmp_path / "sentinel").read_text() == "immutable"


def test_cpu_and_memory_reserve_fail_closed():
    before = [{"status": "running", "health": "healthy"}]
    with patch.object(bench, "snapshot", return_value=[]), pytest.raises(store.SafetyStop):
        bench.assert_production(before)
    with (
        patch.object(bench, "snapshot", return_value=before),
        patch.object(bench, "mem_available", return_value=3 * store.GIB - 1),
        pytest.raises(store.SafetyStop),
    ):
        bench.assert_production(before)


def test_production_container_never_removed_without_qualification_label():
    with patch.object(bench, "docker", return_value="production") as call:
        with pytest.raises(store.Refused, match="candidate_ownership_not_verified"):
            bench.cleanup_candidate("a" * 64, "dsig-v72-unique")
        assert call.call_count == 1
        assert call.call_args.args[0] == "inspect"


def test_api_refuses_host_namespace_before_request():
    with patch.object(bench, "ns_isolated", return_value=False), pytest.raises(store.Refused):
        bench.Api()


def test_stream_metrics_and_exact_score():
    row = {"id": "synthetic", "category": "currency", "text": "Devise GNF", "expected": {"currency": "GNF"}}
    chunks = [
        {"model": MODEL, "response": '{"currency":', "done": False},
        {"model": MODEL, "response": '"GNF"}', "done": False},
        {
            "model": MODEL,
            "response": "",
            "done": True,
            "eval_count": 8,
            "eval_duration": 2 * 10**9,
            "load_duration": 10**9,
        },
    ]
    raw = "".join(json.dumps(item) + "\n" for item in chunks).encode()
    with patch.object(bench, "ns_isolated", return_value=True):
        api = bench.Api()
    with patch.object(api, "request", return_value=io.BytesIO(raw)) as req:
        answer = api.run(MODEL, row)
    assert answer["correct"] is True and answer["tokens_per_s"] == 4
    assert answer["load_s"] == 1 and 0 <= answer["ttft_s"] <= answer["latency_s"]
    payload = req.call_args.args[1]
    assert "expected" not in payload and payload["stream"] is True and payload["model"] == MODEL


def test_wrong_model_or_incomplete_metrics_no_technical_pass():
    row = {"id": "synthetic", "category": "currency", "text": "Devise GNF", "expected": {"currency": "GNF"}}
    with patch.object(bench, "ns_isolated", return_value=True):
        api = bench.Api()
    for chunk in ({"model": "wrong", "done": True}, {"model": MODEL, "done": True, "response": "{}"}):
        raw = (json.dumps(chunk) + "\n").encode()
        with patch.object(api, "request", return_value=io.BytesIO(raw)):
            assert bench.sample(api, MODEL, row)["status"] == "ERROR"


def test_accuracy_denominator_includes_missing_and_errors():
    report = bench.summarize_accuracy(
        [
            {"category": "currency", "status": "OK", "correct": True},
            {"category": "currency", "status": "ERROR"},
            {"category": "currency", "status": "OK", "correct": False},
        ],
        expected=100,
    )
    assert report["executed"] == 3 and report["passed"] == 1 and report["errors"] == 1
    assert report["accuracy_all_cases"] == 0.01
    assert bench.quantiles([1.0, 2.0, 3.0]) == {"p50": 2.0, "p95": 3.0, "p99": 3.0, "max": 3.0}


def test_docker_environment_pins_local_daemon(monkeypatch):
    for key in ("DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_API_VERSION"):
        monkeypatch.setenv(key, "conflicting")
    monkeypatch.setenv("PATH", "/usr/bin")
    env = store.docker_environment()
    assert env["PATH"] == "/usr/bin"
    assert not {"DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_API_VERSION"} & env.keys()


@pytest.mark.parametrize(("command", "error", "attempts"), [
    ("inspect", "connection reset by peer", 3),
    ("inspect", "permission denied", 1),
    ("rm", "connection reset by peer", 1),
])
def test_docker_retry_is_bounded_and_read_only(command, error, attempts, capsys):
    failure = store.subprocess.CalledProcessError(1, ["docker"], stderr=error)
    with (
        patch.object(store.subprocess, "run", side_effect=failure) as run,
        patch.object(store.time, "sleep"),
        pytest.raises(store.Refused, match="docker_command_failed"),
    ):
        store.docker(command, "candidate")
    assert run.call_count == attempts
    assert error in capsys.readouterr().err
