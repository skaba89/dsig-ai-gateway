"""Avis de paquets malveillants (MAL-…) : faits lus chez OpenSSF et OSV, datés, comparés, jamais déduits.

OSV republie OpenSSF : deux sources concordantes ne font pas deux enquêtes, les découvreurs sont donc cités.
Seul l'identifiant public de l'avis est envoyé. Aucun paquet n'est téléchargé, importé ni exécuté.
"""

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import advisories

UTC = timezone.utc  # noqa: UP017 (Python 3.10)
FACTS = Path(__file__).resolve().parents[1] / "v51/MALICIOUS-PACKAGE-REGISTRY.json"
MAX_AGE = timedelta(days=30)
CONFIRMED, WITHDRAWN = "CONFIRMED", "WITHDRAWN"
CONTRADICTORY, UNVERIFIED, STALE = "CONTRADICTORY", "UNVERIFIED", "STALE"
OPENSSF = "https://raw.githubusercontent.com/ossf/malicious-packages/main/osv/malicious/pypi/{}/{}.json"
# L'export public d'OSV sert le même avis quand l'API n'est pas joignable.
OSV = ("https://api.osv.dev/v1/vulns/{}", "https://osv-vulnerabilities.storage.googleapis.com/PyPI/{}.json")
_ID = re.compile(r"MAL-\d{4}-\d+\Z")


def _facts(data, name):
    """Faits utiles d'un avis au format OSV. Un avis portant un autre identifiant est refusé."""
    if data["id"] != name:
        raise ValueError("identifiant différent de celui demandé")
    affected = [x for x in data["affected"] if x["package"]["ecosystem"] == "PyPI"]
    packages = {re.sub(r"[-_.]+", "-", x["package"]["name"]).lower() for x in affected}
    if len(packages) != 1:
        raise ValueError("un seul paquet PyPI attendu")
    marks = [x.get("database_specific") or {} for x in affected]
    files = [y for x in marks for y in (x.get("indicators") or {}).get("package_integrity") or []]
    origins = (data.get("database_specific") or {}).get("malicious-packages-origins") or []
    return {
        "etat": "WITHDRAWN" if data.get("withdrawn") else "PUBLISHED",
        "paquet": packages.pop(),
        # Sans liste de versions, un avis OSV de ce dépôt couvre tout le paquet.
        "versions": sorted({v for x in affected for v in x.get("versions") or []}),
        "publie": data["published"][:10],
        "modifie": data["modified"][:10],
        "decouvreurs": sorted({x["source"] for x in origins}),
        "sha256": sorted({x["hashes"]["sha256"] for x in files}),
    }


def _read(source, name, package, get):
    urls = [OPENSSF.format(package, name)] if source == "openssf" else [x.format(name) for x in OSV]
    for url in urls:
        try:
            return _facts(get(url)[0], name)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return None


def refresh(wanted, get=None, now=None, old=None):
    """Nouveaux faits pour {avis: paquet}. Une source muette garde ses anciens faits et leur date."""
    get, rows = get or advisories.fetch, dict((old or {}).get("avis") or {})
    now = (now or datetime.now(UTC)).isoformat(timespec="seconds")
    for name, package in wanted.items():
        if not _ID.match(name) or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", package):
            raise ValueError("identifiant ou nom de paquet invalide")
        before = rows.get(name) or {}
        found = {source: _read(source, name, package, get) for source in ("openssf", "osv")}
        fresh = all(found.values())
        rows[name] = {k: v or before.get(k) for k, v in found.items()}
        rows[name]["lu_le"] = now if fresh else before.get("lu_le", now)
    return {"schema": 1, "avis": dict(sorted(rows.items()))}


def assess(facts, name, now=None, max_age=MAX_AGE):
    """(statut, faits, écarts). Une source absente ou contradictoire ne confirme jamais un avis."""
    row = ((facts or {}).get("avis") or {}).get(name) or {}
    known = {k: row[k] for k in ("openssf", "osv") if row.get(k)}
    if not known:
        return UNVERIFIED, {}, []
    seen = known.get("openssf") or known["osv"]
    gaps = [k for k in ("etat", "paquet", "versions") if len({str(x[k]) for x in known.values()}) > 1]
    if gaps:
        return CONTRADICTORY, seen, gaps
    if len(known) < 2:
        return UNVERIFIED, seen, []
    if seen["etat"] == "WITHDRAWN":
        return WITHDRAWN, seen, []
    age = (now or datetime.now(UTC)) - datetime.fromisoformat(row["lu_le"])
    return (CONFIRMED if timedelta(minutes=-10) <= age <= max_age else STALE), seen, []
