"""Avis de sécurité : cache daté, OSV et avis de l'éditeur. Donnée absente ou périmée : UNKNOWN.

OSV seul ne suffit pas : au 28 décembre 2026 il voit 4 des 41 avis publiés par le dépôt de mcp-server-git et
ignore GHSA-wmqp-mjqx-wrvr. Seuls des noms de paquets publics sont envoyés, jamais une configuration ni une
version installée.
"""

import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .versions import InvalidVersion, in_range

UTC = timezone.utc  # noqa: UP017 (datetime.UTC n'existe qu'à partir de Python 3.11)

MAX_AGE = timedelta(days=7)
OSV = "https://api.osv.dev/v1/query"
GITHUB = "https://api.github.com/repos/{}/security-advisories?state=published&per_page=100"
HOSTS = (
    "https://api.osv.dev/",
    "https://api.github.com/",
    "https://cveawg.mitre.org/",
    "https://services.nvd.nist.gov/",
    "https://raw.githubusercontent.com/ossf/malicious-packages/main/",
    "https://osv-vulnerabilities.storage.googleapis.com/PyPI/",
    "https://pypi.org/pypi/",
    "https://pypi.org/integrity/",
    "https://registry.npmjs.org/",
)
ECOSYSTEMS = {"pypi": ("PyPI", "pip"), "npm": ("npm", "npm")}
SEVERITIES = ("low", "medium", "high", "critical")
CLEAN, VULNERABLE, UNKNOWN = "CLEAN", "VULNERABLE", "UNKNOWN"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None


def fetch(url, body=None):
    """(JSON, URL suivante). HTTPS vers des hôtes fixes, sans redirection."""
    if not url.startswith(HOSTS):
        raise ValueError("hôte non autorisé")
    headers = {
        "User-Agent": "dev-accelerator",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    if url.startswith("https://api.github.com/") and os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = "Bearer " + os.environ["GITHUB_TOKEN"]
    request = urllib.request.Request(  # noqa: S310
        url,
        data=json.dumps(body).encode() if body else None,  # noqa: S310
        headers=headers,
    )
    with urllib.request.build_opener(_NoRedirect).open(request, timeout=30) as answer:
        following = re.search(r'<([^>]+)>;\s*rel="next"', answer.headers.get("Link") or "")
        return json.load(answer), following[1] if following else None


def _severity(value):
    value = str(value or "").lower().replace("moderate", "medium")
    return value if value in SEVERITIES else "high"  # gravité inconnue : traitée comme élevée


def _plain(name):
    return re.sub(r"[-_.]+", "-", str(name)).lower()


def _osv(ecosystem, package, get):
    body = {"package": {"name": package, "ecosystem": ECOSYSTEMS[ecosystem][0]}}
    while True:
        data, _ = get(OSV, body)
        for vuln in data.get("vulns") or []:
            if vuln.get("withdrawn"):
                continue
            ranges = []
            for item in vuln.get("affected") or []:
                # Un avis peut toucher plusieurs paquets : ne garder que les plages de celui-ci.
                if _plain((item.get("package") or {}).get("name") or package) != _plain(package):
                    continue
                ranges += list(item.get("versions") or [])
                for span in item.get("ranges") or []:
                    if span.get("type") not in ("ECOSYSTEM", "SEMVER"):
                        continue
                    low = None
                    for event in span.get("events") or []:
                        if "introduced" in event:
                            low = event["introduced"]
                        for name, sign in (("fixed", "<"), ("last_affected", "<=")):
                            if name in event:
                                start = f">= {low}, " if low not in (None, "0") else ""
                                ranges.append(f"{start}{sign} {event[name]}")
                                low = None
                    if low is not None:
                        ranges.append(f">= {low}" if low != "0" else "")
            level = (vuln.get("database_specific") or {}).get("severity")
            yield {
                "id": vuln["id"],
                "severity": _severity(level),
                "source": "osv",
                "range": "" if "" in ranges or not ranges else " || ".join(sorted(set(ranges))),
                "url": f"https://osv.dev/vulnerability/{vuln['id']}",
            }
        if not data.get("next_page_token"):
            return
        body["page_token"] = data["next_page_token"]


def _publisher(ecosystem, package, repository, get):
    url = GITHUB.format(repository)
    while url:
        rows, url = get(url)
        for item in rows:
            if item.get("withdrawn_at"):
                continue
            for part in item.get("vulnerabilities") or []:
                target = part.get("package") or {}
                if target.get("ecosystem") == ECOSYSTEMS[ecosystem][1] and target.get("name") == package:
                    yield {
                        "id": item["ghsa_id"],
                        "severity": _severity(item.get("severity")),
                        "source": "éditeur",
                        "range": part.get("vulnerable_version_range") or "",
                        "url": item["html_url"],
                    }


def refresh(components, get=fetch, now=None):
    """Nouveau cache. Une source en échec rend le paquet incomplet, donc UNKNOWN."""
    packages = {}
    for item in components:
        ecosystem, package = item["ecosystem"], item["package"]
        if ecosystem not in ECOSYSTEMS or item["class"] == "interne":
            continue
        found, complete = [], True
        repository = re.fullmatch(r"https://github\.com/([\w.-]+/[\w.-]+?)(?:\.git)?/?", item["repository"])
        sources = [lambda e=ecosystem, p=package: _osv(e, p, get)]
        if repository:
            sources.append(lambda e=ecosystem, p=package, r=repository[1]: _publisher(e, p, r, get))
        else:
            complete = False
        for source in sources:
            try:
                found += list(source())
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                complete = False
        packages[f"{ecosystem}/{package}"] = {
            "complete": complete,
            "advisories": sorted(found, key=lambda x: (x["id"], x["range"])),
        }
    now = now or datetime.now(UTC)
    return {"schema": 1, "fetched_at": now.isoformat(timespec="seconds"), "packages": packages}


def load(path):
    """Cache, ou None s'il est absent ou illisible."""
    try:
        data = json.loads(Path(path).read_text("utf-8"))
        datetime.fromisoformat(data["fetched_at"]).astimezone(UTC)
        return data if data["schema"] == 1 and isinstance(data["packages"], dict) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def assess(cache, ecosystem, package, version, now=None, max_age=MAX_AGE):
    """(statut, avis applicables). Un avis connu l'emporte sur un cache périmé."""
    entry = (cache or {}).get("packages", {}).get(f"{ecosystem}/{package}")
    if not entry:
        return UNKNOWN, []
    hits, unsure = [], not entry.get("complete")
    for advisory in entry["advisories"]:
        try:
            if in_range(version, advisory["range"], "semver" if ecosystem == "npm" else "pep440"):
                hits.append(advisory)
        except InvalidVersion:
            unsure = True
    if hits:
        return VULNERABLE, hits
    age = (now or datetime.now(UTC)) - datetime.fromisoformat(cache["fetched_at"])
    if unsure or not timedelta(minutes=-10) <= age <= max_age:
        return UNKNOWN, []
    return CLEAN, []
