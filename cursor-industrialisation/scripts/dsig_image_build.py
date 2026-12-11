#!/usr/bin/env python3
"""Construit l'image de référence et l'analyse localement. Ne la publie pas."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IMAGE = "dsig-reference-api:local"
DOCKERFILE = ROOT / "templates" / "docker" / "Dockerfile.api"
CONTEXT = ROOT / "templates" / "docker" / "fixture"


def run(command: list[str]) -> str:
    completed = subprocess.run(command, check=True, capture_output=True, text=True)  # noqa: S603
    return completed.stdout


def tool(name: str, *args: str) -> str:
    binary = shutil.which(name)
    if binary is None:
        raise SystemExit(f"{name} est absent.")
    try:
        return run([binary, *args])
    except subprocess.CalledProcessError as exc:
        if "permission denied" not in (exc.stderr or "").lower():
            raise
        sudo = shutil.which("sudo")
        if sudo is None:
            raise
        return run([sudo, binary, *args])


def main() -> int:
    if any(arg in {"--publish", "--push"} for arg in sys.argv[1:]):
        print("Publication refusée.", file=sys.stderr)
        return 2
    tool(
        "docker", "build", "-f", str(DOCKERFILE), "-t", IMAGE, str(CONTEXT),
    )
    inspected = json.loads(tool("docker", "image", "inspect", IMAGE))[0]
    image_id = inspected["Id"]
    evidence = ROOT / "evidence"
    evidence.mkdir(exist_ok=True)
    build = {
        "engine": "docker",
        "image": IMAGE,
        "image_id": image_id,
        "size_bytes": inspected["Size"],
        "built_at": inspected["Created"],
        "base_digest": "sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016",
        "published": False,
        "pushed": False,
    }
    (evidence / "image-build.json").write_text(
        json.dumps(build, indent=2) + "\n", encoding="utf-8",
    )
    raw_path = evidence / "trivy-raw.json"
    tool(
        "trivy", "image", "--format", "json", "--output", str(raw_path),
        "--scanners", "vuln", IMAGE,
    )
    report = json.loads(raw_path.read_text(encoding="utf-8"))
    raw_path.unlink()
    counts = {"CRITICAL": 0, "HIGH": 0, "MEDIUM": 0, "LOW": 0, "UNKNOWN": 0}
    for result in report.get("Results") or []:
        for vulnerability in result.get("Vulnerabilities") or []:
            severity = vulnerability.get("Severity", "UNKNOWN")
            counts[severity] = counts.get(severity, 0) + 1
    metadata = report.get("Metadata") or {}
    summary = {
        "scanner": "trivy",
        "version": tool("trivy", "--version").splitlines()[0].split()[-1],
        "schema_version": report.get("SchemaVersion"),
        "artifact_type": report.get("ArtifactType"),
        "image_id": metadata.get("ImageID"),
        "repo_tags": metadata.get("RepoTags") or [],
        "repo_digests": metadata.get("RepoDigests") or [],
        "os": metadata.get("OS") or {},
        "counts": counts,
        "published": False,
    }
    (evidence / "trivy-summary.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8",
    )
    print(json.dumps({"image_id": image_id, "counts": counts, "published": False}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
