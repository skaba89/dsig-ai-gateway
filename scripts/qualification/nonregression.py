#!/usr/bin/env python3
"""Q06 - Non-regression des applications DSIG pendant l'usage de l'IA.

Sondes LEGERES (par defaut 10 requetes GET par cible, 1 par seconde) : ce
n'est pas un test de charge. Mesure statut, latence p50/p95, sante, nombre de
redemarrages, CPU et memoire des conteneurs de chaque application.

  nonregression.py snapshot --label baseline --out base.json [--apps apps.json]
  nonregression.py compare base.json during.json [--max-p95-ratio 1.5] [--out verdict.json]

Le verdict est FAIL si une application devient indisponible, si un conteneur
redemarre ou devient unhealthy, ou si la latence p95 se degrade au-dela du seuil
(avec une tolerance absolue pour les latences tres faibles).
"""

from __future__ import annotations

import argparse
import json
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import qlib  # noqa: E402

# URL reelles hors du depot (public) ; modele : tests/qualification/apps.example.json
DEFAULT_APPS = Path(__file__).resolve().parents[2] / "state" / "qualification-apps.json"


def probe(url: str, n: int, pause: float, timeout: float = 10.0) -> dict[str, Any]:
    if not url.startswith(("http://127.0.0.1", "https://", "http://localhost")):
        raise ValueError(f"URL refusee : {url}")
    ctx = ssl.create_default_context()
    lat, codes, errors = [], [], []
    for i in range(n):
        req = urllib.request.Request(url, headers={"User-Agent": "dsig-qualification-probe/1"})  # noqa: S310
        t = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:  # noqa: S310
                r.read(65536)
                codes.append(r.status)
        except urllib.error.HTTPError as e:
            codes.append(e.code)
        except (OSError, TimeoutError) as e:
            codes.append(0)
            errors.append(type(e).__name__)
        lat.append(time.monotonic() - t)
        if i < n - 1:
            time.sleep(pause)
    return {
        "url": url,
        "codes": sorted(set(codes)),
        "ok": sum(200 <= c < 400 for c in codes),
        "n": n,
        "errors": sorted(set(errors)),
        "latency_s": qlib.summarize(lat),
    }


def container_stats(names: list[str]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    if not names:
        return out
    raw = qlib.docker("stats", "--no-stream", "--format", "{{json .}}", *names, check=False, timeout=60)
    for line in raw.splitlines():
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        out[d["Name"]] = {"cpu_pct": float(d["CPUPerc"].rstrip("%") or 0), "mem": d["MemUsage"]}
    return out


def snapshot(apps: dict[str, Any], n: int, pause: float, label: str) -> dict[str, Any]:
    containers = {c.name: c for c in qlib.list_containers()}
    res: dict[str, Any] = {"label": label, "apps": {}}
    for app, spec in apps.items():
        projects = set(spec.get("compose_projects", []))
        cs = [c for c in containers.values() if c.project in projects]
        stats = container_stats([c.name for c in cs if c.state == "running"])
        res["apps"][app] = {
            "containers": {
                c.name: {
                    "state": c.state,
                    "health": c.health,
                    "restarts": c.restarts,
                    **stats.get(c.name, {}),
                }
                for c in cs
            },
            "probes": [probe(u, n, pause) for u in spec.get("urls", [])],
        }
    res["host"] = {
        "mem_available_mib": qlib.meminfo()["MemAvailable"] // qlib.MIB,
        "psi_memory": qlib.psi("memory"),
        "oom_kills": qlib.oom_kills(),
    }
    return res


def compare(base: dict[str, Any], cur: dict[str, Any], max_ratio: float, abs_tol: float) -> dict[str, Any]:
    verdict: dict[str, Any] = {"apps": {}, "pass": True}
    for app, b in base["apps"].items():
        c = cur["apps"].get(app)
        issues: list[str] = []
        if c is None:
            issues.append("absente de la mesure")
        else:
            for name, bc in b["containers"].items():
                cc = c["containers"].get(name)
                if cc is None:
                    issues.append(f"{name} disparu")
                    continue
                if bc["state"] == "running" and cc["state"] != "running":
                    issues.append(f"{name} {bc['state']}->{cc['state']}")
                if bc["health"] == "healthy" and cc["health"] != "healthy":
                    issues.append(f"{name} sante {bc['health']}->{cc['health']}")
                if cc["restarts"] > bc["restarts"]:
                    issues.append(f"{name} redemarrages {bc['restarts']}->{cc['restarts']}")
            for bp in b["probes"]:
                cp = next((p for p in c["probes"] if p["url"] == bp["url"]), None)
                if cp is None:
                    issues.append(f"{bp['url']} non mesuree")
                    continue
                if cp["ok"] < bp["ok"]:
                    issues.append(f"{bp['url']} reponses OK {bp['ok']}->{cp['ok']}/{cp['n']}")
                b95, c95 = bp["latency_s"]["p95"], cp["latency_s"]["p95"]
                if b95 is not None and c95 is not None and c95 > max(b95 * max_ratio, b95 + abs_tol):
                    issues.append(f"{bp['url']} p95 {b95:.3f}s->{c95:.3f}s")
        verdict["apps"][app] = {"pass": not issues, "issues": issues}
        verdict["pass"] &= not issues
    if cur["host"]["oom_kills"] > base["host"]["oom_kills"]:
        verdict["pass"] = False
        verdict["oom"] = f"oom_kill {base['host']['oom_kills']}->{cur['host']['oom_kills']}"
    return verdict


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("snapshot")
    s.add_argument("--label", default="baseline")
    s.add_argument("--apps", default=str(DEFAULT_APPS))
    s.add_argument("--requests", type=int, default=10)
    s.add_argument("--pause", type=float, default=1.0)
    s.add_argument("--out", required=True)
    c = sub.add_parser("compare")
    c.add_argument("base")
    c.add_argument("current")
    c.add_argument("--max-p95-ratio", type=float, default=1.5)
    c.add_argument("--abs-tolerance-s", type=float, default=0.15)
    c.add_argument("--out")
    a = ap.parse_args(argv)
    if a.cmd == "snapshot":
        if a.requests > 30 or a.pause < 0.5:
            ap.error("sondes plafonnees : 30 requetes, 2 req/s maximum")
        apps = {k: v for k, v in json.loads(Path(a.apps).read_text()).items() if not k.startswith("_")}
        p = qlib.write_evidence(a.out, "nonregression-snapshot", snapshot(apps, a.requests, a.pause, a.label))
        print(p)
        return 0
    base, cur = (json.loads(Path(x).read_text()) for x in (a.base, a.current))
    v = compare(base, cur, a.max_p95_ratio, a.abs_tolerance_s)
    v |= {"baseline": a.base, "current": a.current}
    if a.out:
        qlib.write_evidence(a.out, "nonregression-verdict", v)
    for app, r in v["apps"].items():
        print(
            f"[{'PASS' if r['pass'] else 'FAIL'}] {app}"
            + ("" if r["pass"] else " : " + "; ".join(r["issues"]))
        )
    print("VERDICT:", "PASS" if v["pass"] else "FAIL")
    return 0 if v["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
