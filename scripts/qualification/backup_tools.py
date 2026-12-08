#!/usr/bin/env python3
"""Q05 - Outils de sauvegarde : manifeste, retention GFS, inventaire des modeles, RPO/RTO.

backup_tools.py manifest <staging_dir> --source DIR --out manifest.json
backup_tools.py retention <dir> [--daily 7 --weekly 4 --monthly 6] [--delete]
backup_tools.py models-inventory < manifests.ndjson > models.json
backup_tools.py restore-report --manifest m.json --started T0 --out r.json [--checks c.json]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import qlib  # noqa: E402

NAME_RE = re.compile(r"^dsig-ai-(\d{8}T\d{6}Z)\.tar\.(gpg|age)$")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_ts(s: str) -> datetime:
    return datetime.strptime(s, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)


def gfs_keep(stamps: list[datetime], daily: int, weekly: int, monthly: int) -> set[datetime]:
    """Grand-pere/pere/fils : la plus recente de chaque jour/semaine/mois retenu."""
    keep: set[datetime] = set()
    ordered = sorted(stamps, reverse=True)
    for count, key in (
        (daily, lambda d: d.date()),
        (weekly, lambda d: d.isocalendar()[:2]),
        (monthly, lambda d: (d.year, d.month)),
    ):
        seen: list[Any] = []
        for d in ordered:
            k = key(d)
            if k in seen:
                continue
            if len(seen) >= count:
                break
            seen.append(k)
            keep.add(d)
    if ordered:
        keep.add(ordered[0])  # la plus recente n'est jamais supprimee
    return keep


def cmd_manifest(a: argparse.Namespace) -> int:
    staging = Path(a.staging)
    files = sorted(p for p in staging.rglob("*") if p.is_file() and p.name != "manifest.json")
    doc = {
        "format": "dsig-ai-backup/1",
        "created_at": a.created_at or qlib.utcnow(),
        "source_dir": a.source,
        "source_version": a.source_version,
        "components": [
            {"path": str(p.relative_to(staging)), "bytes": p.stat().st_size, "sha256": sha256(p)}
            for p in files
        ],
        "notes": a.note or [],
    }
    Path(a.out).write_text(json.dumps(doc, indent=2, ensure_ascii=False))
    return 0


def cmd_retention(a: argparse.Namespace) -> int:
    d = Path(a.dir)
    found: dict[datetime, list[Path]] = {}
    for p in d.iterdir():
        m = NAME_RE.match(p.name)
        if m:
            found.setdefault(parse_ts(m.group(1)), []).append(p)
    keep = gfs_keep(list(found), a.daily, a.weekly, a.monthly)
    drop = sorted(set(found) - keep)
    for ts in sorted(found, reverse=True):
        print(("GARDE  " if ts in keep else "PURGE  ") + ts.strftime("%Y%m%dT%H%M%SZ"))
    if a.delete:
        for ts in drop:
            stem = ts.strftime("dsig-ai-%Y%m%dT%H%M%SZ")
            for p in d.glob(stem + "*"):  # archive + .sha256 + .manifest.json
                p.unlink()
    return 0


def cmd_models_inventory(_: argparse.Namespace) -> int:
    """Lit sur stdin des blocs 'chemin<TAB>json-manifest' et produit l'inventaire."""
    out = []
    for line in sys.stdin:
        if "\t" not in line:
            continue
        path, raw = line.rstrip("\n").split("\t", 1)
        parts = path.strip("/").split("/")
        name = f"{parts[-2]}:{parts[-1]}"
        m = json.loads(raw)
        layers = [
            {
                "mediaType": layer["mediaType"].rsplit(".", 1)[-1],
                "digest": layer["digest"],
                "bytes": layer["size"],
            }
            for layer in m.get("layers", [])
        ]
        out.append(
            {
                "model": name,
                "config_digest": m.get("config", {}).get("digest"),
                "total_gib": round(sum(x["bytes"] for x in layers) / qlib.GIB, 3),
                "layers": layers,
            }
        )
    json.dump(sorted(out, key=lambda x: x["model"]), sys.stdout, indent=2)
    return 0


def cmd_restore_report(a: argparse.Namespace) -> int:
    m = json.loads(Path(a.manifest).read_text())
    started = parse_ts(a.started)
    now = datetime.now(UTC)
    created = datetime.strptime(m["created_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    checks = json.loads(Path(a.checks).read_text()) if a.checks else {}
    data = {
        "backup_created_at": m["created_at"],
        "restore_started_at": started.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "rto_measured_s": round((now - started).total_seconds(), 1),
        "rpo_backup_age_s": round((started - created).total_seconds(), 1),
        "components": [c["path"] for c in m["components"]],
        "checks": checks,
        "pass": all(v is True for v in checks.values()) if checks else False,
    }
    qlib.write_evidence(a.out, "restore-test", data)
    print(json.dumps(data, indent=2, ensure_ascii=False))
    return 0 if data["pass"] else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("manifest")
    m.add_argument("staging")
    m.add_argument("--source", required=True)
    m.add_argument("--source-version", default="")
    m.add_argument("--created-at")
    m.add_argument("--note", action="append")
    m.add_argument("--out", required=True)
    r = sub.add_parser("retention")
    r.add_argument("dir")
    r.add_argument("--daily", type=int, default=7)
    r.add_argument("--weekly", type=int, default=4)
    r.add_argument("--monthly", type=int, default=6)
    r.add_argument("--delete", action="store_true")
    sub.add_parser("models-inventory")
    rr = sub.add_parser("restore-report")
    rr.add_argument("--manifest", required=True)
    rr.add_argument("--started", required=True)
    rr.add_argument("--checks")
    rr.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    return {
        "manifest": cmd_manifest,
        "retention": cmd_retention,
        "models-inventory": cmd_models_inventory,
        "restore-report": cmd_restore_report,
    }[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
