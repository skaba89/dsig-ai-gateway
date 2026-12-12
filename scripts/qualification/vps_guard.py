#!/usr/bin/env python3
"""Q03 - Garde-fou du VPS pendant la qualification IA.

Surveille RAM disponible, pression memoire (PSI), CPU, disque, OOM et etat des
conteneurs. En cas de depassement CRITIQUE et seulement avec ``--enforce`` :
  1. decharge les modeles Ollama (keep_alive=0) ;
  2. arrete (``docker stop``, jamais ``rm``/``down``) les services lourds
     (ollama, worker, ml-worker) du SEUL projet Compose ``dsig-ai-gateway`` ;
     la passerelle reste en marche (/readyz 503 => mode degrade des SaaS).
Les autres applications DSIG ne sont jamais touchees.

Usage :
  vps_guard.py check   [--json] [--enforce] [--baseline f.json]
  vps_guard.py watch   [--interval 2] [--enforce] [--until-file f] [--max-seconds N]
  vps_guard.py baseline --out f.json
Code retour : 0 OK, 1 WARN, 2 CRIT.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import qlib  # noqa: E402


@dataclass(frozen=True)
class Thresholds:
    reserve_mib: int = int(os.environ.get("QUAL_RESERVE_MIB", 3072))  # reserve imposee : 3 Gio
    warn_mib: int = int(os.environ.get("QUAL_WARN_MIB", 3584))
    psi_some_avg10_warn: float = 10.0
    psi_full_avg10_crit: float = 5.0
    cpu_warn_pct: float = 90.0
    # CPU CRIT desactivable (QUAL_CPU_CRIT_PCT=101) pour le timer permanent : un pic
    # d'une seconde ne doit pas arreter l'IA ; utile en revanche pendant un banc.
    cpu_crit_pct: float = float(os.environ.get("QUAL_CPU_CRIT_PCT", 98.0))
    # Expression reguliere (noms de conteneurs) : recettes jetables d'autres sessions,
    # recreees pendant un banc. Vide par defaut ; la valeur est consignee dans la preuve.
    ignore_containers: str = os.environ.get("QUAL_IGNORE_CONTAINERS", "")
    disk_min_free_gib: float = 5.0
    disk_max_used_pct: float = 92.0


@dataclass
class Finding:
    level: str  # OK | WARN | CRIT
    check: str
    detail: str


@dataclass
class Metrics:
    mem_available_mib: int
    psi_some_avg10: float | None
    psi_full_avg10: float | None
    cpu_busy_pct: float | None
    disks: list[dict[str, float]]
    oom_kills: int
    containers: list[dict[str, Any]] = field(default_factory=list)


def collect(cpu_interval: float = 1.0, with_containers: bool = True) -> Metrics:
    mi = qlib.meminfo()
    p = qlib.psi("memory")
    disks = [qlib.disk_free("/")]
    if Path("/var/lib/docker").exists():
        try:
            d = qlib.disk_free("/var/lib/docker")
            if d["total_gib"] != disks[0]["total_gib"]:
                disks.append(d)
        except PermissionError:
            pass
    containers = []
    if with_containers:
        try:
            containers = [asdict(c) | {"is_ai": c.is_ai} for c in qlib.list_containers()]
            for c in containers:
                c.pop("labels", None)
        except (RuntimeError, OSError) as e:
            containers = [{"error": str(e)}]
    return Metrics(
        mem_available_mib=mi["MemAvailable"] // qlib.MIB,
        psi_some_avg10=p.get("some", {}).get("avg10"),
        psi_full_avg10=p.get("full", {}).get("avg10"),
        cpu_busy_pct=qlib.cpu_busy_pct(cpu_interval) if cpu_interval > 0 else None,
        disks=disks,
        oom_kills=qlib.oom_kills(),
        containers=containers,
    )


def evaluate(m: Metrics, t: Thresholds, baseline: dict[str, Any] | None = None) -> list[Finding]:
    """Fonction pure : decide OK/WARN/CRIT a partir des mesures."""
    f: list[Finding] = []
    if m.mem_available_mib < t.reserve_mib:
        f.append(
            Finding(
                "CRIT", "memoire", f"MemAvailable {m.mem_available_mib} Mio < reserve {t.reserve_mib} Mio"
            )
        )
    elif m.mem_available_mib < t.warn_mib:
        f.append(Finding("WARN", "memoire", f"MemAvailable {m.mem_available_mib} Mio < {t.warn_mib} Mio"))
    if m.psi_full_avg10 is not None and m.psi_full_avg10 >= t.psi_full_avg10_crit:
        f.append(Finding("CRIT", "pression", f"PSI memory full avg10={m.psi_full_avg10}"))
    elif m.psi_some_avg10 is not None and m.psi_some_avg10 >= t.psi_some_avg10_warn:
        f.append(Finding("WARN", "pression", f"PSI memory some avg10={m.psi_some_avg10}"))
    if m.cpu_busy_pct is not None:
        if m.cpu_busy_pct >= t.cpu_crit_pct:
            f.append(Finding("CRIT", "cpu", f"CPU hote {m.cpu_busy_pct}%"))
        elif m.cpu_busy_pct >= t.cpu_warn_pct:
            f.append(Finding("WARN", "cpu", f"CPU hote {m.cpu_busy_pct}%"))
    for d in m.disks:
        if d["free_gib"] < t.disk_min_free_gib or d["used_pct"] > t.disk_max_used_pct:
            f.append(Finding("CRIT", "disque", f"{d['path']} libre {d['free_gib']} Gio ({d['used_pct']}%)"))
    if baseline:
        if baseline.get("oom_kills", -1) >= 0 and m.oom_kills > baseline["oom_kills"]:
            f.append(Finding("CRIT", "oom", f"oom_kill {baseline['oom_kills']} -> {m.oom_kills}"))
        before = {c["name"]: c for c in baseline.get("containers", []) if "name" in c}
        for c in m.containers:
            b = before.get(c.get("name", ""))
            if not b or c.get("is_ai"):
                continue
            if t.ignore_containers and re.search(t.ignore_containers, c["name"]):
                continue
            if b["state"] == "running" and c["state"] != "running":
                f.append(Finding("CRIT", "conteneur", f"{c['name']} : {b['state']} -> {c['state']}"))
            elif b["health"] == "healthy" and c["health"] == "unhealthy":
                f.append(Finding("CRIT", "conteneur", f"{c['name']} devenu unhealthy"))
            elif c["restarts"] > b["restarts"]:
                f.append(
                    Finding("CRIT", "conteneur", f"{c['name']} redemarre ({b['restarts']}->{c['restarts']})")
                )
    if not f:
        f.append(Finding("OK", "global", "dans les seuils"))
    return f


def debounce_cpu(findings: list[Finding], streak: int, needed: int) -> tuple[list[Finding], int]:
    """Surveillance continue : le CPU n'est CRIT qu'apres `needed` releves consecutifs.

    Seul le CPU est temporise ; memoire, pression, disque, OOM et conteneurs restent
    a effet immediat. Un pic isole est consigne en WARN.
    """
    hot = any(x.level == "CRIT" and x.check == "cpu" for x in findings)
    streak = streak + 1 if hot else 0
    if hot and streak < needed:
        findings = [
            Finding("WARN", "cpu", f"{x.detail} ({streak}/{needed})")
            if x.level == "CRIT" and x.check == "cpu"
            else x
            for x in findings
        ]
    return findings, streak


def level(findings: list[Finding]) -> int:
    lv = {f.level for f in findings}
    return 2 if "CRIT" in lv else 1 if "WARN" in lv else 0


# Services gourmands arretes en cas de crise. La passerelle reste en marche :
# /readyz passe a 503 et les applications DSIG basculent en mode degrade au lieu
# de recevoir des refus de connexion (choix aligne sur le garde-fou V11-A).
HEAVY_SERVICES = frozenset({"ollama", "worker", "ml-worker"})


def ai_targets(containers: list[qlib.Container], all_services: bool = False) -> list[qlib.Container]:
    """Seuls les conteneurs EN MARCHE du projet dsig-ai-gateway sont des cibles."""
    return [
        c
        for c in containers
        if c.project == qlib.AI_PROJECT
        and c.state == "running"
        and (all_services or c.service in HEAVY_SERVICES)
    ]


def protect(reason: str, ollama_url: str | None = None) -> dict[str, Any]:
    """Mise en securite : dechargement puis arret des seuls services IA."""
    actions: dict[str, Any] = {"reason": reason, "at": qlib.utcnow(), "unloaded": False, "stopped": []}
    try:
        url = qlib.discover_ollama_url(ollama_url)
        actions["unload_seconds"] = round(qlib.Ollama(url).unload_all(wait=15), 2)
        actions["unloaded"] = True
    except Exception as e:  # noqa: BLE001 - la mise en securite doit continuer
        actions["unload_error"] = str(e)
    targets = ai_targets(qlib.list_containers())
    for c in targets:
        if c.project != qlib.AI_PROJECT:  # double verrou
            continue
        qlib.docker("stop", "-t", "20", c.id, timeout=60)
        actions["stopped"].append(c.name)
    return actions


def _print(findings: list[Finding], m: Metrics, as_json: bool) -> None:
    if as_json:
        print(
            json.dumps(
                {"level": level(findings), "findings": [asdict(x) for x in findings], "metrics": asdict(m)},
                ensure_ascii=False,
            )
        )
        return
    for x in findings:
        print(f"[{x.level}] {x.check}: {x.detail}")
    print(
        f"MemAvailable={m.mem_available_mib}Mio PSI(some/full avg10)={m.psi_some_avg10}/"
        f"{m.psi_full_avg10} CPU={m.cpu_busy_pct}% OOM={m.oom_kills}"
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["check", "watch", "baseline"])
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--enforce", action="store_true", help="mettre en securite les services IA si CRIT")
    ap.add_argument("--baseline", help="etat de reference (conteneurs, OOM)")
    ap.add_argument("--out")
    ap.add_argument("--interval", type=float, default=2.0)
    ap.add_argument("--until-file", help="watch s'arrete quand ce fichier existe")
    ap.add_argument("--cpu-samples", type=int, default=5, help="releves CPU CRIT consecutifs (watch)")
    ap.add_argument("--max-seconds", type=float, default=0)
    ap.add_argument("--log", help="journal JSONL des mesures (watch)")
    ap.add_argument("--ollama-url", default=os.environ.get("OLLAMA_URL"))
    a = ap.parse_args(argv)
    t = Thresholds()

    if a.mode == "baseline":
        m = collect()
        out = Path(a.out or f"state/qualification/guard-baseline-{qlib.stamp()}.json")
        qlib.write_evidence(out, "guard-baseline", asdict(m) | {"thresholds": asdict(t)})
        print(out)
        return level(evaluate(m, t))

    base = json.loads(Path(a.baseline).read_text()) if a.baseline else None
    if a.mode == "check":
        m = collect()
        fs = evaluate(m, t, base)
        _print(fs, m, a.json)
        lv = level(fs)
        if lv == 2 and a.enforce:
            print(json.dumps(protect("; ".join(x.detail for x in fs if x.level == "CRIT"), a.ollama_url)))
        return lv

    # watch : echantillonnage continu, mise en securite au premier CRIT
    if base is None:
        m0 = collect()
        base = asdict(m0)
    t0 = time.monotonic()
    worst = 0
    cpu_streak = 0
    log = open(a.log, "a") if a.log else None  # noqa: SIM115
    try:
        while True:
            m = collect(cpu_interval=min(1.0, a.interval))
            fs, cpu_streak = debounce_cpu(evaluate(m, t, base), cpu_streak, a.cpu_samples)
            lv = level(fs)
            worst = max(worst, lv)
            if log:
                log.write(
                    json.dumps(
                        {
                            "t": qlib.utcnow(),
                            "level": lv,
                            "mem_available_mib": m.mem_available_mib,
                            "psi_full_avg10": m.psi_full_avg10,
                            "cpu": m.cpu_busy_pct,
                            "findings": [asdict(x) for x in fs if x.level != "OK"],
                        }
                    )
                    + "\n"
                )
                log.flush()
            if lv == 2:
                _print(fs, m, a.json)
                if a.enforce:
                    print(
                        json.dumps(
                            protect("; ".join(x.detail for x in fs if x.level == "CRIT"), a.ollama_url),
                            ensure_ascii=False,
                        )
                    )
                    return 2
            if a.until_file and Path(a.until_file).exists():
                break
            if a.max_seconds and time.monotonic() - t0 > a.max_seconds:
                break
            time.sleep(max(0.0, a.interval - 1.0))
    finally:
        if log:
            log.close()
    return worst


if __name__ == "__main__":
    sys.exit(main())
