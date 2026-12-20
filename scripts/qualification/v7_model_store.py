#!/usr/bin/env python3
"""Copy only verified, already present Ollama model files to a new isolated directory."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

SOURCE = "dsig-ai-gateway-ollama-1"
GATEWAY = "dsig-ai-gateway-gateway-1"
MODEL_LIMITS_GIB = {"gsp-qwen3:1.7b": 4, "qwen3:0.6b": 3, "qwen3:1.7b": 4, "qwen3:4b": 6, "qwen3:8b": 10}
COPY_MODELS = frozenset(MODEL_LIMITS_GIB) | {"bge-m3:latest"}
GIB = 1024**3
DIGEST = re.compile(r"[a-f0-9]{64}\Z")
DOCKER = ["/usr/bin/docker", "--host", "unix:///var/run/docker.sock"]
Guard = Callable[[], None]


class Refused(RuntimeError):
    """An isolation, integrity or resource guard failed."""


class SafetyStop(Refused):
    """Stop the entire campaign, not just the current model."""


def require(condition: bool, code: str) -> None:
    if not condition:
        raise Refused(code)


def docker_environment() -> dict[str, str]:
    """Pin the local daemon without inheriting conflicting CLI overrides."""
    return {key: value for key, value in os.environ.items()
            if key not in {
                "DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_API_VERSION",
                "ALL_PROXY", "all_proxy", "HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy",
            }}


def docker(*args: str, timeout: int = 20) -> str:
    # Only read-only commands may be retried; mutations are never replayed.
    attempts = 3 if args and args[0] in {"inspect", "info", "version"} else 1
    for attempt in range(attempts):
        try:
            result = subprocess.run(  # noqa: S603 - fixed daemon and executable, no shell
                [*DOCKER, *args],
                capture_output=True,
                text=True,
                timeout=timeout,
                check=True,
                env=docker_environment(),
            )
            return result.stdout.strip()
        except subprocess.CalledProcessError as exc:
            detail = exc.stderr or ""
            print(f"Docker {args[0]} rc={exc.returncode}: {detail}", file=sys.stderr)
            transient = any(marker in detail.lower() for marker in (
                "connection reset by peer", "connection refused",
                "temporary failure", "context deadline exceeded",
            ))
            if not transient or attempt + 1 == attempts:
                raise Refused("docker_command_failed") from exc
        except subprocess.TimeoutExpired as exc:
            print(f"Docker {args[0]} timeout: {exc.stderr!r}", file=sys.stderr)
            if attempt + 1 == attempts:
                raise Refused("docker_command_failed") from exc
        except OSError as exc:
            print(f"Docker {args[0]} OS error: {exc}", file=sys.stderr)
            raise Refused("docker_command_failed") from exc
        time.sleep(0.5 * (attempt + 1))
    raise Refused("docker_command_failed")


def snapshot() -> list[dict[str, Any]]:
    fields = [
        ".Name",
        ".Id",
        ".State.Status",
        ".State.Health.Status",
        ".State.StartedAt",
        ".RestartCount",
        ".Image",
    ]
    data = []
    for name in (SOURCE, GATEWAY):
        template = "[" + ",".join("{{json " + f + "}}" for f in fields) + "]"
        try:
            row = json.loads(docker("inspect", "--type=container", "--format", template, name))
        except (ValueError, Refused) as exc:
            raise SafetyStop("production_snapshot_unavailable") from exc
        if len(row) != 7 or row[0] != "/" + name or row[2:4] != ["running", "healthy"]:
            raise SafetyStop("production_not_healthy")
        data.append(
            dict(zip(("name", "id", "status", "health", "started_at", "restarts", "image"), row, strict=True))
        )
    return data


def mem_available() -> int:
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) * 1024
    raise SafetyStop("host_memavailable_missing")


def sha256(path: Path, guard: Guard | None = None) -> str:
    digest = hashlib.sha256()
    next_check = time.monotonic()
    with path.open("rb") as stream:
        while chunk := stream.read(8 * 1024**2):
            digest.update(chunk)
            if guard and time.monotonic() >= next_check:
                guard()
                next_check = time.monotonic() + 2
    return digest.hexdigest()


def source_models_path(source: str) -> str:
    require(source == SOURCE, "unsupported_model_source")
    # Never print or retrieve unrelated environment variables.
    template = (
        '{{range .Config.Env}}{{if eq (index (split . "=") 0) "OLLAMA_MODELS"}}{{println .}}{{end}}{{end}}'
    )
    value = docker("inspect", "--type=container", "--format", template, source)
    if value:
        require(value.startswith("OLLAMA_MODELS="), "unknown_model_source_path")
    path = value.removeprefix("OLLAMA_MODELS=") if value else "/root/.ollama/models"
    require(
        re.fullmatch(r"/(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+", path) is not None
        and all(part not in {".", ".."} for part in path.split("/")),
        "invalid_model_source_path",
    )
    return path


def copy_file(
    source: str, root: str, relative: str, destination: Path, guard: Guard, *, allow_missing: bool = False
) -> bool:
    """Read-only docker cp; never follow source symlinks, never unpack arbitrary archives."""
    require(source == SOURCE and not destination.exists() and not destination.is_symlink(), "unsafe_copy")
    destination.parent.mkdir(parents=True, exist_ok=True)
    process = subprocess.Popen(  # noqa: S603 - fixed daemon/executable, validated source and relative paths
        [*DOCKER, "cp", f"{source}:{root}/{relative}", str(destination)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        env=docker_environment(),
    )
    try:
        deadline = time.monotonic() + 900
        while True:
            guard()
            if shutil.disk_usage(destination.parent).free < 8 * GIB:
                raise SafetyStop("disk_reserve_breached_during_copy")
            require(time.monotonic() < deadline, "model_file_copy_timeout")
            try:
                _, error = process.communicate(timeout=2)
                guard()
                break
            except subprocess.TimeoutExpired:
                continue
        if process.returncode == 0:
            return True
        if allow_missing and b"could not find the file" in error.lower():
            require(not destination.exists() and not destination.is_symlink(), "unexpected_partial_manifest")
            return False
        print(f"Docker cp rc={process.returncode}: {error.decode(errors='replace')}", file=sys.stderr)
        raise Refused("model_file_copy_failed")
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()


def verify_regular(path: Path, *, max_bytes: int | None = None) -> int:
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode), "model_file_not_regular")
    require(max_bytes is None or info.st_size <= max_bytes, "model_manifest_too_large")
    return info.st_size


def unique_object(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in items:
        require(key not in result, "duplicate_manifest_key")
        result[key] = value
    return result


def manifest_blobs(manifest: bytes) -> dict[str, int]:
    obj = json.loads(manifest, object_pairs_hook=unique_object)
    require(isinstance(obj, dict) and obj.get("schemaVersion") == 2, "unsupported_manifest")
    layers = obj.get("layers")
    require(isinstance(layers, list) and 1 <= len(layers) <= 128, "invalid_manifest_layers")
    blobs: dict[str, int] = {}
    for entry in [obj.get("config"), *layers]:
        require(isinstance(entry, dict), "invalid_manifest_entry")
        value = entry.get("digest")
        size = entry.get("size")
        require(
            isinstance(value, str)
            and value.startswith("sha256:")
            and DIGEST.fullmatch(value[7:]) is not None,
            "invalid_blob_digest",
        )
        require(type(size) is int and 0 <= size <= 30 * GIB, "invalid_blob_size")
        digest = value[7:]
        require(digest not in blobs or blobs[digest] == size, "conflicting_blob_size")
        blobs[digest] = size
    return blobs


def copy_model(
    source: str, root: str, model: str, stage: Path, guard: Guard, *, copier: Callable[..., bool] = copy_file
) -> dict[str, Any]:
    """Stage must be a fresh empty directory controlled by the caller."""
    require(model in COPY_MODELS and source == SOURCE, "unapproved_model_or_source")
    require(stage.is_dir() and not stage.is_symlink() and not any(stage.iterdir()), "model_stage_not_fresh")
    name, tag = model.split(":")
    manifest_rel = f"manifests-v2/ollama.com/library/{name}/{tag}"
    manifest_path = stage / manifest_rel
    present = copier(source, root, manifest_rel, manifest_path, guard, allow_missing=True)
    if present:
        require(manifest_path.is_symlink(), "unsupported_v2_manifest_type")
        link = str(manifest_path.readlink())
        prefix = "../../../../blobs/sha256-"
        require(
            link.startswith(prefix) and DIGEST.fullmatch(link[len(prefix) :]) is not None,
            "unsafe_v2_manifest_target",
        )
        manifest_digest = link[len(prefix) :]
        blob_rel = f"blobs/sha256-{manifest_digest}"
        target = stage / blob_rel
        copier(source, root, blob_rel, target, guard)
        verify_regular(target, max_bytes=1024**2)
        require(
            sha256(target) == manifest_digest and manifest_path.resolve() == target.resolve(),
            "v2_manifest_digest_mismatch",
        )
        manifest_bytes = target.read_bytes()
        version = "v2"
    else:
        manifest_rel = f"manifests/registry.ollama.ai/library/{name}/{tag}"
        manifest_path = stage / manifest_rel
        copier(source, root, manifest_rel, manifest_path, guard)
        verify_regular(manifest_path, max_bytes=1024**2)
        manifest_bytes = manifest_path.read_bytes()
        manifest_digest = hashlib.sha256(manifest_bytes).hexdigest()
        version = "v1"
    blobs = manifest_blobs(manifest_bytes)
    for digest, expected_size in blobs.items():
        relative = f"blobs/sha256-{digest}"
        target = stage / relative
        if not target.exists():
            if shutil.disk_usage(stage).free < expected_size + 8 * GIB:
                raise SafetyStop("disk_reserve_insufficient")
            copier(source, root, relative, target, guard)
        guard()
        require(
            verify_regular(target) == expected_size and sha256(target, guard) == digest,
            "blob_integrity_failed",
        )
        guard()
    return {
        "model": model,
        "layout": version,
        "manifest_sha256": manifest_digest,
        "blobs": blobs,
        "verified": True,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=[SOURCE], default=SOURCE)
    parser.add_argument("--model", choices=sorted(COPY_MODELS), required=True)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if (
        args.destination.exists()
        or args.destination.is_symlink()
        or args.output.exists()
        or args.output.is_symlink()
    ):
        parser.error("destination and report must not exist")
    require(os.geteuid() == 0, "root_required_for_model_file_copy")
    before = snapshot()

    def guard() -> None:
        if snapshot() != before or mem_available() < 3 * GIB:
            raise SafetyStop("production_or_memory_guard_failed")

    # Exclusive creation; no existing directory is ever modified or removed.
    args.destination.mkdir(mode=0o700)
    try:
        report = copy_model(args.source, source_models_path(args.source), args.model, args.destination, guard)
        guard()
        report["production_snapshot"] = "PASS"
        fd = os.open(args.output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(report, stream, indent=2)
            stream.write("\n")
        print(f"Verified {args.model}: {report['layout']} / {report['manifest_sha256']}")
        return 0
    except BaseException:
        # Only the fresh isolated path created above; never a source path or Docker volume.
        shutil.rmtree(args.destination)
        raise


if __name__ == "__main__":
    raise SystemExit(main())
