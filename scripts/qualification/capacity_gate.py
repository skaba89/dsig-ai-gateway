#!/usr/bin/env python3
"""R29 - Gate de capacite disque avant un deploiement (lecture seule).

Calcule le PIC temporaire d'un deploiement, pas seulement l'espace libre actuel :

  besoin = telechargement (couches compressees)
         + decompression (snapshots)
         + couches compressees conservees (magasin containerd : elles RESTENT sur disque)
         + migrations (espace temporaire PostgreSQL)
         + sauvegarde avant deploiement
         + rollback (image precedente a re-telecharger si elle n'est plus locale)
         + marge (journaux, fichiers temporaires)

Politique (configurable, voir docs/qualification/ressources/DISK-CAPACITY-GATE.md) :
  NORMAL   < 70 %          SURVEILLANCE 70-75 %
  ALERTE   >= 75 %         CRITIQUE     >= 85 % ou reserve cible non tenue
  BLOQUE   >= 90 % ou libre < plancher absolu : aucun nouveau deploiement.

Usage :
  capacity_gate.py --path / --pull-mib 250 --extract-mib 700 --backup-mib 300 [--json]
  capacity_gate.py --path / --image ghcr.io/org/app@sha256:...   (tailles lues localement si presentes)
Code retour : 0 NORMAL/SURVEILLANCE, 1 ALERTE, 2 CRITIQUE, 3 BLOQUE.
Aucune commande n'ecrit sur le disque ni ne modifie Docker.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, field

GIB = 1024**3
MIB = 1024**2
LEVELS = ("NORMAL", "SURVEILLANCE", "ALERTE", "CRITIQUE", "BLOQUE")
EXIT = {"NORMAL": 0, "SURVEILLANCE": 0, "ALERTE": 1, "CRITIQUE": 2, "BLOQUE": 3}


def _env_f(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass(frozen=True)
class Policy:
    watch_pct: float = _env_f("DSIG_DISK_WATCH_PCT", 70.0)
    alert_pct: float = _env_f("DSIG_DISK_ALERT_PCT", 75.0)
    critical_pct: float = _env_f("DSIG_DISK_CRITICAL_PCT", 85.0)
    block_pct: float = _env_f("DSIG_DISK_BLOCK_PCT", 90.0)
    reserve_gib: float = _env_f("DSIG_DISK_RESERVE_GIB", 20.0)  # cible quand la capacite le permet
    floor_gib: float = _env_f("DSIG_DISK_FLOOR_GIB", 5.0)  # plancher absolu (= vps_guard)
    margin_pct: float = _env_f("DSIG_DISK_MARGIN_PCT", 10.0)  # marge sur le besoin calcule
    extract_ratio: float = _env_f("DSIG_DISK_EXTRACT_RATIO", 2.5)  # si seule la taille compressee est connue


@dataclass
class Need:
    pull_mib: float = 0.0
    extract_mib: float = 0.0
    migration_mib: float = 0.0
    backup_mib: float = 0.0
    rollback_mib: float = 0.0
    logs_mib: float = 200.0

    def components(self, p: Policy) -> dict[str, float]:
        extract = self.extract_mib or self.pull_mib * p.extract_ratio
        c = {
            "telechargement": self.pull_mib,
            "decompression": extract,
            "migrations": self.migration_mib,
            "sauvegarde": self.backup_mib,
            "rollback": self.rollback_mib,
            "journaux": self.logs_mib,
        }
        c["marge"] = sum(c.values()) * p.margin_pct / 100
        return c

    def peak_mib(self, p: Policy) -> float:
        return sum(self.components(p).values())


@dataclass
class Verdict:
    level: str
    total_gib: float
    used_gib: float
    free_gib: float
    used_pct: float
    peak_need_gib: float
    projected_free_gib: float
    projected_pct: float
    reserve_target_gib: float
    components_mib: dict[str, float]
    reasons: list[str] = field(default_factory=list)


def classify_pct(pct: float, p: Policy) -> str:
    if pct >= p.block_pct:
        return "BLOQUE"
    if pct >= p.critical_pct:
        return "CRITIQUE"
    if pct >= p.alert_pct:
        return "ALERTE"
    if pct >= p.watch_pct:
        return "SURVEILLANCE"
    return "NORMAL"


def effective_reserve(total_gib: float, p: Policy) -> float:
    """20 Gio << lorsque la capacite le permet >> : jamais plus de 20 % du disque."""
    return min(p.reserve_gib, 0.20 * total_gib)


def evaluate(total_b: int, used_b: int, free_b: int, need: Need, p: Policy) -> Verdict:
    """Fonction pure. ``free_b`` = espace disponible pour l'utilisateur (df Avail)."""
    total, used, free = total_b / GIB, used_b / GIB, free_b / GIB
    usable = used + free  # df : Size - reserve root ; pourcentage calcule comme df
    pct = 100 * used / usable if usable else 100.0
    peak = need.peak_mib(p) / 1024
    proj_free = free - peak
    proj_pct = 100 * (used + peak) / usable if usable else 100.0
    reserve = effective_reserve(total, p)
    reasons: list[str] = []
    lvl_now = classify_pct(pct, p)
    lvl_proj = classify_pct(proj_pct, p)
    level = max(lvl_now, lvl_proj, key=LEVELS.index)
    reasons.append(f"occupation actuelle {pct:.1f} % ({lvl_now}), au pic {proj_pct:.1f} % ({lvl_proj})")
    if proj_free < p.floor_gib:
        level = "BLOQUE"
        reasons.append(f"libre au pic {proj_free:.1f} Gio < plancher {p.floor_gib:g} Gio")
    elif proj_free < reserve:
        level = max(level, "CRITIQUE", key=LEVELS.index)
        reasons.append(f"libre au pic {proj_free:.1f} Gio < reserve cible {reserve:.1f} Gio")
    return Verdict(
        level,
        round(total, 2),
        round(used, 2),
        round(free, 2),
        round(pct, 1),
        round(peak, 2),
        round(proj_free, 2),
        round(proj_pct, 1),
        round(reserve, 1),
        {k: round(v, 1) for k, v in need.components(p).items()},
        reasons,
    )


def local_image_mib(ref: str) -> tuple[float, bool] | None:
    """Taille d'une image deja presente localement (aucun telechargement)."""
    try:
        out = subprocess.run(  # noqa: S603 - binaire docker, arguments en liste
            ["docker", "image", "inspect", "-f", "{{.Size}}", ref],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0 or not out.stdout.strip().isdigit():
        return None
    return int(out.stdout.strip()) / MIB, True


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--path", default="/")
    ap.add_argument("--image", action="append", default=[], help="image a deployer (repetable)")
    ap.add_argument("--pull-mib", type=float, default=0.0, help="taille compressee a telecharger")
    ap.add_argument("--extract-mib", type=float, default=0.0, help="taille decompressee (sinon ratio)")
    ap.add_argument("--migration-mib", type=float, default=0.0)
    ap.add_argument("--backup-mib", type=float, default=0.0, help="sauvegarde locale avant deploiement")
    ap.add_argument("--rollback-mib", type=float, default=0.0, help="0 si l'image precedente reste locale")
    ap.add_argument("--logs-mib", type=float, default=200.0)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)

    need = Need(a.pull_mib, a.extract_mib, a.migration_mib, a.backup_mib, a.rollback_mib, a.logs_mib)
    notes = []
    for ref in a.image:
        found = local_image_mib(ref)
        if found:
            notes.append(f"{ref} : deja locale, aucun telechargement compte")
        else:
            notes.append(f"{ref} : absente localement ; fournir --pull-mib (taille du manifeste)")
    du = shutil.disk_usage(a.path)
    v = evaluate(du.total, du.used, du.free, need, Policy())
    v.reasons.extend(notes)
    if a.json:
        print(json.dumps(asdict(v), ensure_ascii=False, indent=2))
    else:
        print(
            f"[{v.level}] {a.path} : {v.used_pct} % utilise, {v.free_gib} Gio libres ; "
            f"pic du deploiement {v.peak_need_gib} Gio -> {v.projected_free_gib} Gio libres "
            f"({v.projected_pct} %), reserve cible {v.reserve_target_gib} Gio"
        )
        for r in v.reasons:
            print(f"  - {r}")
    return EXIT[v.level]


if __name__ == "__main__":
    sys.exit(main())
