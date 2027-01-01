"""Porte MCP : seuls passent les serveurs du registre, en version exacte, qualifiée et sans avis."""

import argparse
import json
import re
import shutil
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from . import advisories, configs, quarantine
from .redact import redact, redact_obj
from .skills import human
from .versions import InvalidVersion, compare, in_range, is_prerelease

UTC = timezone.utc  # noqa: UP017 (datetime.UTC n'existe qu'à partir de Python 3.11)

FOLDER = Path(__file__).resolve().parents[1] / "v48"
REGISTER, CACHE = FOLDER / "MCP-SECURITY-REGISTER.json", FOLDER / "advisories-cache.json"
CLASSES = ("officiel", "communautaire", "interne")
STATUSES = ("DISCOVERED", "UNDER_REVIEW", "QUARANTINED", "APPROVED", "REJECTED", "DEPRECATED", "REVOKED")
TEXT = ("name", "ecosystem", "package", "publisher", "repository", "license", "status", "class", "cost")
# Une exception locale ne peut jamais réadmettre une dépendance refusée par le registre de quarantaine.
NEVER_EXEMPT = ("registre-invalide", "configuration-illisible", "exception-invalide", "quarantaine")
EXCEPTION_DAYS = 30
_MCP_NAME = re.compile(
    # Les SDK comptent aussi : un avis sur le transport HTTP touche tout serveur construit avec eux.
    r"(?:^|/)(?:mcp-server-|server-|mcp-)|-mcp(?:-server)?$|^@modelcontextprotocol/|^(?:fast)?mcp$"
)


def _day(value):
    return date.fromisoformat(str(value))


def _scheme(ecosystem):
    return "semver" if ecosystem == "npm" else "pep440"


def validate(register, today=None):
    """Liste des défauts du registre. Aucune approbation implicite."""
    today, problems, seen = today or datetime.now(UTC).date(), [], set()
    if (
        not isinstance(register, dict)
        or register.get("schema") != 1
        or not isinstance(register.get("components"), list)
        or not isinstance(register.get("exceptions"), list)
    ):
        return ["structure"]
    for item in register["components"]:
        name = item.get("name") if isinstance(item, dict) else None
        if not name or name in seen:
            problems.append("composant sans nom ou en double")
            continue
        seen.add(name)
        problems += [
            f"{name} : champ {x}" for x in TEXT if not isinstance(item.get(x), str) or not item[x].strip()
        ]
        if item.get("class") not in CLASSES or item.get("status") not in STATUSES:
            problems.append(f"{name} : classe ou statut inconnu")
        if not isinstance(item.get("transports"), list) or not isinstance(item.get("permissions"), dict):
            problems.append(f"{name} : transports ou permissions")
        if not str(item.get("repository", "")).startswith("https://"):
            problems.append(f"{name} : provenance non identifiable")
        approved = item.get("approved_versions")
        if not isinstance(approved, list):
            problems.append(f"{name} : approved_versions")
            continue
        if item.get("status") == "APPROVED" and not approved:
            problems.append(f"{name} : approuvé sans version")
        for entry in approved:
            try:
                compare(entry["version"], entry["version"], _scheme(item.get("ecosystem")))
                if _day(entry["qualified_at"]) > today or not human(entry["approved_by"]):
                    raise ValueError
                if not entry["sha256"] or not all(re.fullmatch("[0-9a-f]{64}", x) for x in entry["sha256"]):
                    raise ValueError
            except (KeyError, TypeError, ValueError, AttributeError):
                problems.append(f"{name} : version approuvée sans preuve complète")
    return problems


def exceptions(register, today=None):
    """(exceptions valides, défauts). Une exception est justifiée, approuvée et dure 30 jours au plus."""
    today, valid, bad = today or datetime.now(UTC).date(), [], []
    for item in register.get("exceptions") or []:
        try:
            start, end = _day(item["created"]), _day(item["expires"])
            good = (
                len(item["reason"].strip()) >= 20
                and human(item["approved_by"])
                and item["version"]
                and item["rule"] not in NEVER_EXEMPT
                and start <= today
                and 0 <= (end - start).days <= EXCEPTION_DAYS
            )
        except (KeyError, TypeError, ValueError, AttributeError):
            good = False
        if not good:
            bad.append("exception incomplète, trop longue ou non autorisée")
        elif today <= end:  # expirée : simplement sans effet
            valid.append(item)
    return valid, bad


def check(component, register, cache, today=None, now=None):
    """Règles violées par un composant {ecosystem, package, version, transport, tools, hashes}."""
    refused = _quarantined(component)
    return ([("quarantaine", refused)] if refused else []) + _check(component, register, cache, today, now)


def _quarantined(component):
    """Motif de refus du registre de quarantaine, sinon None. Registre illisible : refus."""
    if not component.get("package"):
        return None
    try:
        status, reason, _ = quarantine.decide(
            quarantine.current(),
            component.get("ecosystem"),
            component["package"],
            component.get("version"),
            component.get("hashes") or (),
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return "registre de quarantaine illisible"
    return f"{status} : {reason}" if status in quarantine.REFUSED else None


def _check(component, register, cache, today=None, now=None):
    package, version = component.get("package"), component.get("version")
    entry = (
        next(
            (
                x
                for x in register["components"]
                if (x["ecosystem"], x["package"]) == (component.get("ecosystem"), package)
            ),
            None,
        )
        if package
        else None
    )
    if not entry:
        return [("non-approuve", "absent du registre")]
    found, scheme = [], _scheme(entry["ecosystem"])
    if entry["status"] != "APPROVED":
        found.append(("non-approuve", f"statut {entry['status']}"))
    if component.get("transport") and component["transport"] not in entry["transports"]:
        found.append(("permission-non-autorisee", f"transport {component['transport']}"))
    allowed = entry["permissions"].get("tools")
    if allowed is not None:
        tools = component.get("tools")
        extra = sorted(set(tools) - set(allowed)) if tools is not None else None
        if extra is None or extra:
            found.append(
                (
                    "permission-non-autorisee",
                    "outils non restreints" if extra is None else "outils " + ", ".join(map(redact, extra)),
                )
            )
    if not version:
        return [*found, ("version-absente", "version exacte requise")]
    try:
        if in_range(version, entry.get("forbidden") or "< 0", scheme):
            found.append(("version-interdite", str(version)))
        if is_prerelease(version, scheme):
            found.append(("preversion", str(version)))
        qualified = next(
            (x for x in entry["approved_versions"] if not compare(x["version"], version, scheme)), None
        )
    except InvalidVersion:
        return [*found, ("version-absente", "version illisible ou flottante")]
    if not qualified:
        # Plus récente ne veut pas dire approuvée.
        found.append(("version-non-qualifiee", str(version)))
    elif component.get("hashes") and not set(component["hashes"]) <= set(qualified["sha256"]):
        found.append(("empreinte", "différente du registre"))
    status, hits = advisories.assess(cache, entry["ecosystem"], package, version, now)
    if hits:
        worst = max((x["severity"] for x in hits), key=advisories.SEVERITIES.index)
        found.append(
            (
                "vulnerable-critique" if worst == "critical" else "vulnerable",
                f"{worst} : " + ", ".join(sorted({x["id"] for x in hits})),
            )
        )
    elif status == advisories.UNKNOWN and entry["class"] != "interne":
        found.append(("avis-inconnus", "UNKNOWN : données absentes, incomplètes ou de plus de 7 jours"))
    return found


def dependencies(root):
    """Paquets MCP épinglés ou non dans les manifestes suivis par Git."""
    exe = shutil.which("git")
    listing = (
        subprocess.run(  # noqa: S603
            [exe, "-C", str(root), "ls-files", "-z"],  # noqa: S603 - sans shell
            capture_output=True,
        )
        if exe
        else None
    )
    names = (
        listing.stdout.decode("utf-8", "replace").split("\0") if listing and not listing.returncode else []
    )
    for name in names:
        base = name.rsplit("/", 1)[-1]
        path = Path(root) / name
        if re.fullmatch(r"requirements[\w.-]*\.(txt|in)", base):
            text = path.read_text("utf-8", "replace").replace("\\\n", " ")
            for line in text.splitlines():
                match = re.match(r"\s*([A-Za-z0-9][\w.-]*)(?:\[[^\]]*\])?\s*(?:(==)\s*([^\s;#]+))?", line)
                package = re.sub(r"[-_.]+", "-", match[1]).lower() if match else ""
                if _MCP_NAME.search(package):
                    yield {
                        "source": name,
                        "ecosystem": "pypi",
                        "package": package,
                        "version": match[3],
                        "hashes": re.findall(r"--hash=sha256:([0-9a-f]{64})", line),
                    }
        elif base in ("package-lock.json", "npm-shrinkwrap.json"):
            try:
                locked = json.loads(path.read_text("utf-8")).get("packages") or {}
                for place, entry in locked.items():
                    package = entry.get("name") or place.rpartition("node_modules/")[2]
                    if "node_modules/" in place and _MCP_NAME.search(package):
                        yield {
                            "source": name,
                            "ecosystem": "npm",
                            "package": package,
                            "version": entry.get("version"),
                        }
            except (OSError, ValueError, AttributeError):
                yield {"source": name, "ecosystem": "npm", "package": None, "version": None}
        elif base == "package.json":
            try:
                data = json.loads(path.read_text("utf-8"))
                for field in ("dependencies", "devDependencies", "optionalDependencies"):
                    for package, version in (data.get(field) or {}).items():
                        if _MCP_NAME.search(package):
                            exact = re.fullmatch(r"\d+\.\d+\.\d+[\w.+-]*", str(version))
                            yield {
                                "source": name,
                                "ecosystem": "npm",
                                "package": package,
                                "version": version if exact else None,
                            }
            except (OSError, ValueError, AttributeError):
                yield {"source": name, "ecosystem": "npm", "package": None, "version": None}


def drift(before, after):
    """Droits élargis dans le registre sans nouvelle qualification datée et approuvée."""
    old = {x["name"]: x for x in before.get("components", [])}
    for item in after["components"]:
        previous = old.get(item["name"])
        if (
            previous
            and item["status"] == "APPROVED"
            and any(
                previous.get(x) != item.get(x) for x in ("permissions", "transports", "repository", "package")
            )
        ):
            dates = {x["qualified_at"] for x in item["approved_versions"]}
            if dates <= {x["qualified_at"] for x in previous.get("approved_versions", [])}:
                yield item["name"]


def base_register(root, ref):
    """Registre de la branche de base, ou un registre vide s'il n'y existait pas."""
    path = REGISTER.relative_to(FOLDER.parents[1]).as_posix()
    done = subprocess.run(  # noqa: S603
        [shutil.which("git"), "-C", str(root), "show", f"{ref}:{path}"],  # noqa: S603
        capture_output=True,
    )
    if done.returncode:
        known = subprocess.run(  # noqa: S603
            [
                shutil.which("git"),
                "-C",
                str(root),
                "rev-parse",
                "--verify",
                "-q",  # noqa: S603
                "--end-of-options",
                ref + "^{commit}",
            ],
            capture_output=True,
        )
        if known.returncode:
            raise ValueError("référence de base introuvable")
        return {"components": []}
    return json.loads(done.stdout)


def gate(root, register, cache, home=None, project_only=True, base=None, today=None, now=None):
    """Rapport de la porte. bloquant est vide si, et seulement si, tout est approuvé."""
    problems = validate(register, today)
    if problems:
        return {
            "bloquant": [{"regle": "registre-invalide", "detail": x} for x in problems],
            "exempte": [],
            "examines": 0,
        }
    valid, bad = exceptions(register, today)
    blocking = [{"regle": "exception-invalide", "detail": x} for x in bad]
    servers, unreadable = configs.discover(root, home, project_only)
    blocking += [{"regle": "configuration-illisible", "source": x["source"]} for x in unreadable]
    items = [
        {
            "source": x.source,
            "nom": x.name,
            "ecosystem": x.ecosystem,
            "package": x.package,
            "version": x.version,
            "transport": x.transport,
            "tools": x.raw.get("enabled_tools"),
        }
        for x in servers
    ]
    items += list(dependencies(root))
    exempt = []
    for item in items:
        # Une dépendance déclarée n'a pas d'outils : la restriction porte sur les serveurs configurés.
        subject = item if "nom" in item else item | {"tools": []}
        for rule, detail in check(subject, register, cache, today, now):
            row = {
                "regle": rule,
                "detail": detail,
                "source": item["source"],
                "paquet": item["package"],
                "version": item["version"],
            }
            waived = any(
                (x["rule"], x["package"], x["version"]) == (rule, item["package"], item["version"])
                for x in valid
            )
            (exempt if waived else blocking).append(row)
    if base is not None:
        blocking += [
            {
                "regle": "permission-modifiee",
                "paquet": x,
                "detail": "droits changés sans nouvelle qualification",
            }
            for x in drift(base, register)
        ]
    return redact_obj({"bloquant": blocking, "exempte": exempt, "examines": len(items)})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check", "validate", "refresh"])
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--register", type=Path, default=REGISTER)
    parser.add_argument("--cache", type=Path, default=CACHE)
    parser.add_argument("--mode", choices=["bloquant", "audit"], default="bloquant")
    parser.add_argument("--tout", action="store_true", help="inclure les configurations de l'utilisateur")
    parser.add_argument("--base", help="référence Git pour détecter un élargissement de droits")
    args = parser.parse_args(argv)
    try:
        register = json.loads(args.register.read_text("utf-8"))
        base = base_register(args.root, args.base) if args.base else None
    except (OSError, ValueError):
        print(
            json.dumps(
                {"bloquant": [{"regle": "registre-invalide", "detail": "illisible"}]}, ensure_ascii=False
            )
        )
        return 2
    if args.action == "validate":
        found = validate(register) + exceptions(register)[1]
        print(json.dumps({"defauts": found}, ensure_ascii=False))
        return int(bool(found))
    if args.action == "refresh":
        cache = advisories.refresh(register["components"])
        args.cache.write_text(
            json.dumps(cache, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n"
        )
        missing = [k for k, v in cache["packages"].items() if not v["complete"]]
        print(json.dumps({"paquets": len(cache["packages"]), "incomplets": missing}, ensure_ascii=False))
        return int(bool(missing))
    report = gate(args.root, register, advisories.load(args.cache), project_only=not args.tout, base=base)
    print(json.dumps(report | {"mode": args.mode}, ensure_ascii=False, indent=1))
    return int(bool(report["bloquant"]) and args.mode == "bloquant")


if __name__ == "__main__":
    sys.exit(main())
