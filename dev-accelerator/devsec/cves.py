"""Avis identifiés (CVE) lus chez le CNA, OSV et NVD, avec cache daté et contradictions signalées.

OSV et NVD recopient en général le CNA : trois sources concordantes ne font pas trois enquêtes. Seul
l'identifiant public est envoyé, jamais une configuration ni une version installée.
"""

import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import advisories
from .redact import redact, redact_obj

UTC = timezone.utc  # noqa: UP017 (Python 3.10)
CACHE = Path(__file__).resolve().parents[1] / "v50/cve-cache.json"
MAX_AGE = timedelta(days=7)
CONFIRMED, CONTRADICTORY, UNVERIFIED, STALE = "CONFIRMED", "CONTRADICTORY", "UNVERIFIED", "STALE"
_ID = re.compile(r"CVE-\d{4}-\d{4,}\Z")


def _cna(name, get):
    data, _ = get(f"https://cveawg.mitre.org/api/cve/{name}")
    meta, body = data["cveMetadata"], data["containers"]["cna"]
    versions = [v for x in body.get("affected") or [] for v in x.get("versions") or []]
    metrics = [x["cvssV4_0"] for x in body.get("metrics") or [] if "cvssV4_0" in x]
    return {
        "etat": meta["state"],
        "publie": meta.get("datePublished", "")[:10],
        "cwe": sorted(
            {
                d["cweId"]
                for x in body.get("problemTypes") or []
                for d in x.get("descriptions") or []
                if "cweId" in d
            }
        ),
        "cvss4": metrics[0]["baseScore"] if metrics else None,
        "derniere_affectee": next((v["lessThanOrEqual"] for v in versions if "lessThanOrEqual" in v), None),
        "corrige": next((v["lessThan"] for v in versions if "lessThan" in v), None),
    }


def _osv(name, get):
    data, _ = get(f"https://api.osv.dev/v1/vulns/{name}")
    spans = [r for x in data.get("affected") or [] for r in x.get("ranges") or []]
    found = [y for r in spans for y in (r.get("database_specific") or {}).get("extracted_events") or []]
    events = found or [y for r in spans if r.get("type") != "GIT" for y in r.get("events") or []]
    return {
        "etat": "REJECTED" if data.get("withdrawn") else "PUBLISHED",
        "publie": data.get("published", "")[:10],
        "cwe": sorted((data.get("database_specific") or {}).get("cwe_ids") or []),
        "derniere_affectee": next((x["last_affected"] for x in events if "last_affected" in x), None),
        "corrige": next((x["fixed"] for x in events if "fixed" in x), None),
    }


def _nvd(name, get):
    data, _ = get(f"https://services.nvd.nist.gov/rest/json/cves/2.0?cveId={name}")
    item = data["vulnerabilities"][0]["cve"]
    metrics = (item.get("metrics") or {}).get("cvssMetricV40") or []
    return {
        "etat": "REJECTED" if item.get("vulnStatus") == "Rejected" else "PUBLISHED",
        "analyse": item.get("vulnStatus"),
        "publie": item.get("published", "")[:10],
        "cwe": sorted(
            {
                d["value"]
                for x in item.get("weaknesses") or []
                for d in x.get("description") or []
                if d["value"].startswith("CWE-")
            }
        ),
        "cvss4": metrics[0]["cvssData"]["baseScore"] if metrics else None,
    }


SOURCES = {"cna": _cna, "osv": _osv, "nvd": _nvd}


def refresh(names, get=None, now=None, old=None):
    """Nouveau cache. Une source en échec garde ses anciens faits et leur ancienne date, sinon None."""
    get, old = get or advisories.fetch, old or {}
    stamp = (now or datetime.now(UTC)).isoformat(timespec="seconds")
    rows = {k: {"lu_le": old["fetched_at"]} | (v or {}) for k, v in (old.get("cves") or {}).items()}
    for name in names:
        if not _ID.match(name):
            raise ValueError("identifiant CVE invalide")
        before = rows.get(name) or {}
        rows[name] = {}
        for source, read in SOURCES.items():
            try:
                rows[name][source] = read(name, get)
            except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError):
                rows[name][source] = before.get(source)
                if before.get(source):
                    rows[name]["lu_le"] = before["lu_le"]
    return {"schema": 1, "fetched_at": stamp, "cves": rows}


def assess(cache, name, now=None, max_age=MAX_AGE):
    """(statut, faits, écarts). Un avis connu reste affiché même périmé."""
    rows = ((cache or {}).get("cves") or {}).get(name) or {}
    known = {k: rows[k] for k in SOURCES if rows.get(k)}
    facts, gaps = {}, []
    for field in ("etat", "cwe", "cvss4", "derniere_affectee", "corrige"):
        values = {k: v[field] for k, v in known.items() if v.get(field) not in (None, [], "")}
        if values:
            facts[field] = values.get("cna", next(iter(values.values())))
            if len({json.dumps(x) for x in values.values()}) > 1:
                gaps.append(f"{field} : " + ", ".join(f"{k}={v}" for k, v in sorted(values.items())))
    if "cna" not in known:
        return UNVERIFIED, facts, gaps
    if gaps:
        return CONTRADICTORY, facts, gaps
    read = datetime.fromisoformat(rows.get("lu_le") or cache["fetched_at"])
    age = (now or datetime.now(UTC)) - (read if read.tzinfo else read.replace(tzinfo=UTC))
    if not timedelta(minutes=-10) <= age <= max_age:
        return STALE, facts, gaps
    return CONFIRMED, facts, gaps


def load(path=CACHE):
    try:
        data = json.loads(Path(path).read_text("utf-8"))
        datetime.fromisoformat(data["fetched_at"]).astimezone(UTC)
        return data if data["schema"] == 1 and isinstance(data["cves"], dict) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def main(argv=None):
    parser = argparse.ArgumentParser(prog="dsig advisories", description=__doc__)
    parser.add_argument("action", choices=["show", "refresh"])
    parser.add_argument("cve", nargs="*")
    parser.add_argument("--cache", type=Path, default=CACHE)
    args = parser.parse_args(argv)
    cache = load(args.cache)
    names = args.cve or sorted((cache or {}).get("cves") or {})
    try:
        if args.action == "refresh":
            cache = refresh(names, old=cache)
            text = json.dumps(cache, ensure_ascii=False, indent=1) + "\n"
            args.cache.write_text(text, encoding="utf-8", newline="\n")
    except (OSError, ValueError) as error:
        print(redact(error), file=sys.stderr)
        return 2
    rows = []
    for name in names:
        status, facts, gaps = assess(cache, name)
        rows.append({"cve": name, "statut": status, "faits": facts, "contradictions": gaps})
    print(json.dumps(redact_obj(rows), ensure_ascii=False, indent=1))
    return int(any(x["statut"] != CONFIRMED for x in rows) or not rows)


if __name__ == "__main__":
    sys.exit(main())
