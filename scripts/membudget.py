#!/usr/bin/env python3
"""Budget mémoire de la Gateway sur l'hôte partagé (stdlib uniquement).

Formule (documentée dans docs/DEPLOY-OVH.md) :

    budget_ia   = Σ mem_limit des services IA du profil (pire cas : un
                  conteneur peut croître jusqu'à sa limite)
    surcoût     = OVERHEAD_PER_CONTAINER_MIB × nombre de conteneurs
                  (shim containerd, pile réseau, tampons noyau)
    réserve     = max(RESERVE_MIN_MIB = 3 Gio, RESERVE_PCT × MemTotal)
                  (marge conservée pour les SaaS DSIG et le cache disque)
    requis      = budget_ia + surcoût + réserve
    GO          ⇔ MemAvailable ≥ requis

Lorsque les services IA tournent déjà, leur consommation actuelle est rendue
à MemAvailable avant la comparaison (sinon un redémarrage serait refusé à
cause de sa propre consommation).

Les seuils ne peuvent être que relevés : une variable d'environnement qui
tente de passer sous le plancher est refusée (pas de GO obtenu en abaissant
la réserve).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

# 3 Gio : le VPS n'a pas de swap et a subi un OOM global le 2026-12-07 (audit
# indépendant docs/qualification/AUDIT-Q01.md §7). L'ancien plancher de 1 Gio
# (≈ 1,14 Gio avec 10 %) ne protégeait pas les SaaS co-hébergés.
RESERVE_MIN_MIB = 3072
RESERVE_PCT = 0.10
OVERHEAD_PER_CONTAINER_MIB = 64

# Services IA par profil et limite par défaut si la configuration n'en donne pas.
PROFILES: dict[str, dict[str, str]] = {
    "ultra-lite": {"ollama": "3g", "gateway": "512m"},
    "enterprise": {"ollama": "3g", "gateway": "512m", "postgres": "768m", "valkey": "256m",
                   "worker": "1g"},
}

_UNITS = {"": 1, "b": 1, "k": 1024, "m": 1024**2, "g": 1024**3}


class BudgetError(ValueError):
    pass


def to_mib(value: str | int) -> int:
    """'3g', '512m', '3221225472', 3221225472 -> MiB (arrondi supérieur)."""
    if isinstance(value, int):
        return -(-value // 1024**2)
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([bkmg]?)i?b?\s*", str(value).lower())
    if not m:
        raise BudgetError(f"limite mémoire illisible : {value!r}")
    n = float(m.group(1)) * _UNITS[m.group(2)]
    return -(-int(n) // 1024**2)


def read_meminfo(path: Path) -> dict[str, int]:
    out: dict[str, int] = {}
    for line in path.read_text().splitlines():
        k, _, v = line.partition(":")
        if v.strip().endswith("kB"):
            out[k.strip()] = int(v.split()[0])
    for key in ("MemTotal", "MemAvailable"):
        if key not in out:
            raise BudgetError(f"{key} absent de {path}")
    return out


def limits_from_compose(config: dict, profile: str) -> dict[str, int]:
    """Limites effectives (MiB) des services IA, lues dans ``docker compose config``."""
    services = config.get("services", {})
    out = {}
    for name, default in PROFILES[profile].items():
        raw = services.get(name, {}).get("mem_limit") or default
        out[name] = to_mib(raw)
    return out


def floor_env(name: str, floor: float) -> float:
    raw = os.getenv(name)
    if raw in (None, ""):
        return floor
    val = float(raw)
    if val < floor:
        raise BudgetError(f"{name}={raw} est sous le plancher {floor} : refusé")
    return val


def compute(meminfo: dict[str, int], limits: dict[str, int], running_mib: int = 0) -> dict:
    total = meminfo["MemTotal"] // 1024
    available = meminfo["MemAvailable"] // 1024
    reserve_min = floor_env("DSIG_RESERVE_MIN_MIB", RESERVE_MIN_MIB)
    reserve_pct = floor_env("DSIG_RESERVE_PCT", RESERVE_PCT)
    overhead_each = floor_env("DSIG_OVERHEAD_PER_CONTAINER_MIB", OVERHEAD_PER_CONTAINER_MIB)
    reserve = int(max(reserve_min, reserve_pct * total))
    ai_budget = sum(limits.values())
    overhead = int(overhead_each * len(limits))
    required = ai_budget + overhead + reserve
    effective = available + max(0, running_mib)
    return {
        "mem_total_mib": total,
        "mem_available_mib": available,
        "ai_running_mib": running_mib,
        "effective_available_mib": effective,
        "services_mib": limits,
        "ai_budget_mib": ai_budget,
        "overhead_mib": overhead,
        "reserve_mib": reserve,
        "required_mib": required,
        "margin_mib": effective - required,
        "verdict": "GO" if effective >= required else "NO-GO",
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--profile", choices=sorted(PROFILES), default="ultra-lite")
    ap.add_argument("--meminfo", default="/proc/meminfo")
    ap.add_argument("--compose-config", help="sortie JSON de 'docker compose config --format json'")
    ap.add_argument("--running-mib", type=int, default=0,
                    help="mémoire déjà consommée par les services IA de ce projet")
    a = ap.parse_args(argv)
    try:
        cfg = json.loads(Path(a.compose_config).read_text()) if a.compose_config else {}
        report = compute(read_meminfo(Path(a.meminfo)), limits_from_compose(cfg, a.profile),
                         a.running_mib)
    except (BudgetError, OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"verdict": "ERROR", "error": str(exc)}))
        return 2
    report["profile"] = a.profile
    print(json.dumps(report))
    return 0 if report["verdict"] == "GO" else 1


if __name__ == "__main__":
    sys.exit(main())
