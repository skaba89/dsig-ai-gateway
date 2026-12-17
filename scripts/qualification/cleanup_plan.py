#!/usr/bin/env python3
"""R03/R06 - Plan de nettoyage Docker : SIMULATION UNIQUEMENT.

Ce script ne supprime rien et n'a pas de mode << appliquer >>. Il classe chaque
image, volume et entree de cache dans l'une des categories de la politique :

  CONSERVER      utilise par un conteneur en marche, ou image de retour arriere ;
  CANDIDAT       non reference, re-telechargeable ou reconstructible (apres verification) ;
  EXTERNALISER   a deplacer hors du VPS (cache de construction -> runners GitHub) ;
  ARCHIVER       (reserve aux fichiers, voir SAFE-CLEANUP-PLAN.md) ;
  INTERDIT       suppression interdite sans accord explicite (donnees, PostgreSQL, volumes) ;
  INCONNU        proprietaire ou usage non etabli : enquete avant toute decision.

Il produit la liste EXACTE des objets (identifiants complets) et une estimation
BASSE du gain (somme des tailles uniques). Les commandes proposees sont commentees
et ciblees ; jamais ``prune``, jamais ``down -v``.

Usage :
  cleanup_plan.py collect --out state/plan.json        # lit Docker (lecture seule)
  cleanup_plan.py plan state/plan.json [--keep 1] [--md plan.md]
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

CATS = ("CONSERVER", "CANDIDAT", "EXTERNALISER", "ARCHIVER", "INTERDIT", "INCONNU")
ROLLBACK_TAG = re.compile(r"(rollback|previous|backup|stable|release)", re.I)
DATA_VOL = re.compile(r"(pg|postgres|db|data|minio|storage|redis|models|ollama|backup|uploads?)", re.I)
_UNITS = {"B": 1, "kB": 1e3, "KB": 1e3, "MB": 1e6, "GB": 1e9, "TB": 1e12}


def to_bytes(s: str) -> int:
    m = re.fullmatch(r"\s*([\d.]+)\s*([kKMGT]?B)\s*", s or "")
    return int(float(m.group(1)) * _UNITS[m.group(2)]) if m else 0


def human(b: float) -> str:
    for u in ("B", "kB", "MB", "GB"):
        if abs(b) < 1000:
            return f"{b:.0f} {u}" if u == "B" else f"{b:.1f} {u}"
        b /= 1000
    return f"{b:.1f} TB"


@dataclass
class Item:
    kind: str  # image | volume | cache
    id: str
    name: str
    category: str
    reason: str
    unique_bytes: int
    command: str = ""


def classify(snapshot: dict[str, Any], keep: int = 1) -> list[Item]:
    """Fonction pure : ``snapshot`` = sortie de ``collect``."""
    df = snapshot["system_df"]
    ctrs = snapshot["containers"]  # [{id, name, image_id, running, volumes:[...]}]
    running_imgs = {c["image_id"] for c in ctrs if c["running"]}
    stopped_imgs = {c["image_id"] for c in ctrs if not c["running"]}
    vol_users: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for c in ctrs:
        for v in c.get("volumes", []):
            vol_users[v].append(c)

    items: list[Item] = []
    images = df.get("Images") or []
    # depots ayant une version en service : les versions non referencees les plus
    # recentes (keep) sont conservees comme retour arriere N-1.
    by_repo: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for im in images:
        by_repo[im["Repository"]].append(im)
    rollback_ids: set[str] = set()
    for repo, ims in by_repo.items():
        if repo == "<none>" or not any(i["ID"] in running_imgs for i in ims):
            continue
        idle = sorted(
            (i for i in ims if i["ID"] not in running_imgs | stopped_imgs),
            key=lambda i: i["CreatedAt"],
            reverse=True,
        )
        rollback_ids.update(i["ID"] for i in idle[:keep])

    seen: set[str] = set()
    for im in images:
        iid, ref = im["ID"], f"{im['Repository']}:{im['Tag']}"
        uniq = to_bytes(im.get("UniqueSize", "0B"))
        dup = iid in seen
        seen.add(iid)
        if iid in running_imgs:
            cat, why = "CONSERVER", "utilisee par un conteneur en marche"
        elif ROLLBACK_TAG.search(im["Tag"]):
            cat, why = "INTERDIT", "etiquette de retour arriere"
        elif iid in stopped_imgs:
            cat, why = "INCONNU", "utilisee par un conteneur arrete : statuer d'abord sur le conteneur"
        elif iid in rollback_ids:
            cat, why = "CONSERVER", f"retour arriere N-1 (keep={keep}) du depot {im['Repository']}"
        else:
            cat, why = "CANDIDAT", "non referencee ; re-telechargeable ou reconstructible"
        cmd = f"# docker image rm {ref if im['Tag'] != '<none>' else iid}" if cat == "CANDIDAT" else ""
        items.append(
            Item(
                "image",
                iid,
                ref,
                cat,
                why + (" (etiquette en double)" if dup else ""),
                0 if dup else uniq,
                cmd,
            )
        )

    for v in df.get("Volumes") or []:
        name, size = v["Name"], to_bytes(v.get("Size", "0B"))
        users = vol_users.get(name, [])
        anon = "com.docker.volume.anonymous" in (v.get("Labels") or "")
        if any(c["running"] for c in users):
            cat, why = "CONSERVER", "monte par un conteneur en marche"
        elif users:
            cat, why = "INCONNU", "monte par un conteneur arrete : " + ", ".join(c["name"] for c in users)
        elif DATA_VOL.search(name) or anon:
            cat, why = (
                "INTERDIT",
                "volume de donnees possible (PostgreSQL, objets, modeles) : accord explicite",
            )
        else:
            cat, why = "INCONNU", "orphelin sans indice : verifier le contenu (sans l'afficher)"
        items.append(Item("volume", name, name, cat, why, size))

    cache = df.get("BuildCache") or []
    idle = [c for c in cache if c.get("InUse") != "true"]
    if cache:
        items.append(
            Item(
                "cache",
                "build-cache",
                f"{len(cache)} entrees ({len(idle)} inactives)",
                "EXTERNALISER",
                "construire sur les runners GitHub ; purge globale interdite par DSIG",
                sum(to_bytes(c.get("Size", "0B")) for c in idle if c.get("Shared") != "true"),
            )
        )
    return items


def summary(items: list[Item]) -> dict[str, dict[str, int]]:
    out = {c: {"objets": 0, "octets": 0} for c in CATS}
    for i in items:
        out[i.category]["objets"] += 1
        out[i.category]["octets"] += i.unique_bytes
    return out


def to_markdown(items: list[Item]) -> str:
    s = summary(items)
    lines = [
        "# Plan de nettoyage (SIMULATION, rien n'a ete supprime)",
        "",
        "| Categorie | Objets | Taille unique (estimation basse) |",
        "|---|---:|---:|",
    ]
    lines += [f"| {c} | {s[c]['objets']} | {human(s[c]['octets'])} |" for c in CATS]
    for c in CATS:
        rows = [i for i in items if i.category == c]
        if not rows:
            continue
        lines += [
            "",
            f"## {c}",
            "",
            "| Type | Objet | Identifiant | Taille | Motif |",
            "|---|---|---|---:|---|",
        ]
        lines += [
            f"| {i.kind} | `{i.name}` | `{i.id[:19]}` | {human(i.unique_bytes)} | {i.reason} |" for i in rows
        ]
    cmds = [i.command for i in items if i.command]
    if cmds:
        lines += [
            "",
            "## Commandes proposees (commentees, a decommenter UNE PAR UNE apres accord)",
            "",
            "```bash",
            *cmds,
            "```",
        ]
    return "\n".join(lines) + "\n"


def _docker(*args: str) -> str:
    return subprocess.run(  # noqa: S603 - binaire docker, arguments en liste
        ["docker", *args],  # noqa: S607
        capture_output=True,
        text=True,
        timeout=300,
        check=True,
    ).stdout


def collect() -> dict[str, Any]:
    """Lecture seule. N'utilise jamais ``buildx history`` (fait planter dockerd 29.1.3)."""
    df = json.loads(_docker("system", "df", "-v", "--format", "{{json .}}"))
    ids = _docker("ps", "-aq", "--no-trunc").split()
    ctrs = []
    if ids:
        for c in json.loads(_docker("inspect", *ids)):
            ctrs.append(
                {
                    "id": c["Id"],
                    "name": c["Name"].lstrip("/"),
                    "image_id": c["Image"],
                    "running": bool(c["State"].get("Running")),
                    "volumes": [m["Name"] for m in c.get("Mounts", []) if m.get("Type") == "volume"],
                }
            )
    # ``system df`` affiche <none> pour une image sans etiquette ; ``image ls`` garde le depot.
    repos: dict[str, str] = {}
    for line in _docker("image", "ls", "-a", "--no-trunc", "--format", "{{json .}}").splitlines():
        r = json.loads(line)
        if r.get("Repository", "<none>") != "<none>":
            repos.setdefault(
                r["ID"] if r["ID"].startswith("sha256:") else "sha256:" + r["ID"], r["Repository"]
            )
    for im in df.get("Images") or []:
        if not im["ID"].startswith("sha256:"):
            im["ID"] = "sha256:" + im["ID"]
        if im.get("Repository", "<none>") == "<none>" and im["ID"] in repos:
            im["Repository"] = repos[im["ID"]]
    return {"system_df": df, "containers": ctrs}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect")
    c.add_argument("--out", type=Path, required=True)
    p = sub.add_parser("plan")
    p.add_argument("snapshot", type=Path)
    p.add_argument("--keep", type=int, default=1, help="versions N-1 conservees par depot en service")
    p.add_argument("--md", type=Path)
    p.add_argument("--json", type=Path)
    a = ap.parse_args(argv)
    if a.cmd == "collect":
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(json.dumps(collect(), indent=1))
        print(f"instantane ecrit : {a.out}")
        return 0
    items = classify(json.loads(a.snapshot.read_text()), a.keep)
    md = to_markdown(items)
    if a.md:
        a.md.write_text(md)
    if a.json:
        a.json.write_text(
            json.dumps({"summary": summary(items), "items": [asdict(i) for i in items]}, indent=1)
        )
    print(md if not a.md else "\n".join(md.splitlines()[:10]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
