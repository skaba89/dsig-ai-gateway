"""Identité des serveurs MCP : éditeur, dépôt, paquet et affiliation déclarés, confrontés aux preuves.

Un nom proche ou une marque dans un nom n'est qu'un signal. Seule une attestation de publication (PEP 740 ou
npm) relie un paquet à son dépôt ; les liens d'une page de projet sont écrits par celui qui publie.
"""

import argparse
import base64
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlsplit

from . import advisories, configs, mcpgate, quarantine
from .redact import redact, redact_obj
from .versions import InvalidVersion, in_range

UTC = timezone.utc  # noqa: UP017 (Python 3.10)
FACTS = Path(__file__).resolve().parents[1] / "v51/MCP-PROVENANCE.json"
OFFICIAL, COMMUNITY, INTERNAL = "OFFICIAL_VERIFIED", "COMMUNITY_VERIFIED", "INTERNAL_DSIG"
UNVERIFIED, SUSPICIOUS, BLOCKED = "UNVERIFIED", "SUSPICIOUS", "BLOCKED"
# Marque citée dans un nom : organisations GitHub qui peuvent s'en réclamer.
BRANDS = {
    "metamask": {"metamask"},
    "okx": {"okx"},
    "phantom": {"phantom"},
    "rabby": {"rabbyhub"},
    "github": {"github"},
    "stripe": {"stripe"},
    "supabase": {"supabase", "supabase-community"},
    "docker": {"docker"},
    "azure": {"azure", "microsoft"},
    "microsoft": {"microsoft"},
    "snowflake": {"snowflakedb", "snowflake-labs"},
    "anthropic": {"anthropics"},
    "openai": {"openai"},
    "modelcontextprotocol": {"modelcontextprotocol"},
}


def repository(url):
    """« propriétaire/dépôt » en minuscules, pour GitHub seulement."""
    pattern = r"(?:git\+)?(?:https|ssh|git)://(?:git@)?github\.com/([\w.-]+)/([\w.-]+)"
    match = re.match(pattern, str(url or ""))
    return f"{match[1]}/{re.sub(r'[.]git$', '', match[2])}".lower() if match else None


def _statement(payload):
    return json.loads(base64.b64decode(payload))


def _absent(error):
    """404 : aucune attestation publiée. Toute autre panne ne prouve rien et garde les faits précédents."""
    if isinstance(error, OSError) and getattr(error, "code", None) != 404:
        raise error


def _pypi(name, version, get):
    data, _ = get(f"https://pypi.org/pypi/{quote(name)}/json")
    info = data["info"]
    version = version or info["version"]
    links = sorted({repository(x) for x in (info.get("project_urls") or {}).values()} - {None})
    files, proven = data["releases"].get(version) or [], set()
    for item in files:
        try:
            url = f"https://pypi.org/integrity/{quote(name)}/{quote(version)}/{quote(item['filename'])}/provenance"
            publishers = [x["publisher"] for x in get(url)[0]["attestation_bundles"]]
            # « exemple/serveurs » sur une autre forge n'est pas le même dépôt.
            found = {str(x["repository"]).lower() for x in publishers}
            if not found or any(x["kind"] != "GitHub" for x in publishers):
                raise ValueError
        except (OSError, ValueError, KeyError, TypeError) as error:
            _absent(error)
            return version, links, None, files  # un seul fichier sans attestation suffit à ne rien prouver
        proven |= found
    return version, links, sorted(proven) if files else None, files


def _npm(name, version, get):
    data, _ = get(f"https://registry.npmjs.org/{quote(name, safe='@')}")
    version = version or data["dist-tags"]["latest"]
    item = data["versions"][version]
    source = item.get("repository") or {}
    link = repository(source.get("url") if isinstance(source, dict) else source)
    try:
        found = get(f"https://registry.npmjs.org/-/npm/v1/attestations/{quote(name, safe='@')}@{version}")[0]
        proven = set()
        for item in found["attestations"]:
            if "slsa.dev/provenance" in item["predicateType"]:
                body = _statement(item["bundle"]["dsseEnvelope"]["payload"])["predicate"]
                flow = body["buildDefinition"]["externalParameters"]["workflow"]
                proven.add(repository(flow["repository"]))
        proven = sorted(proven - {None}) or None
    except (OSError, ValueError, KeyError, TypeError) as error:
        _absent(error)
        proven = None
    return version, [link] if link else [], proven, []


def refresh(components, get=None, now=None, old=None):
    """Provenance publiée des composants du registre MCP. Seuls des noms publics sont envoyés."""
    get, rows = get or advisories.fetch, dict((old or {}).get("paquets") or {})
    stamp = (now or datetime.now(UTC)).isoformat(timespec="seconds")
    for item in components:
        if item["class"] == "interne" or item["ecosystem"] not in ("pypi", "npm"):
            continue
        reader = _pypi if item["ecosystem"] == "pypi" else _npm
        version = (item.get("candidate") or {}).get("version")
        try:
            version, links, proven, files = reader(item["package"], version, get)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue  # les faits précédents et leur date restent
        name = f"{item['ecosystem']}/{item['package']}"
        before = rows.get(name) or {}
        rows[name] = {
            "version": version,
            "liens": links,
            "attestation": proven,
            "sha256": sorted(x["digests"]["sha256"] for x in files),
            "lu_le": stamp,
        }
        # Une provenance qui change reste signalée jusqu'à son retour ou au retrait de « avant ».
        known = before.get("avant", before.get("attestation"))
        if known and known != proven:
            rows[name]["avant"] = known
    return {"schema": 1, "paquets": dict(sorted(rows.items()))}


def distance(one, two, limit=2):
    """Nombre de modifications entre deux noms, plafonné. Une inversion de lettres compte pour une."""
    if abs(len(one) - len(two)) > limit:
        return limit + 1
    before, row = [], list(range(len(two) + 1))
    for i, a in enumerate(one, 1):
        older, before, row = before, row, [i]
        for j, b in enumerate(two, 1):
            row.append(min(before[j] + 1, row[-1] + 1, before[j - 1] + (a != b)))
            if i > 1 and j > 1 and a == two[j - 2] and one[i - 2] == b:
                row[-1] = min(row[-1], older[j - 2] + 1)
    return min(row[-1], limit + 1)


def _core(name):
    """Nom sans les mots communs à tous les serveurs MCP."""
    words = re.split(r"[-_./@]+", name.lower())
    return "-".join(x for x in words if x not in ("mcp", "server", "the", "official", "")) or name


def lookalikes(ecosystem, package, known):
    """Noms approuvés ou connus qu'un paquet peut faire confondre. Jamais une preuve de malveillance."""
    mine = quarantine.normalize(ecosystem, package)
    for other in sorted(known):
        theirs = quarantine.normalize(ecosystem, other)
        if mine == theirs:
            continue
        flat = [re.sub(r"[-_./@]", "", x) for x in (mine, theirs)]
        near = 1 if min(map(len, flat)) < 8 else 2
        if flat[0] == flat[1] or distance(*flat, near) <= near or _core(mine) == _core(theirs):
            yield other


def signals(item, fact, known=()):
    """(contradiction, motif) relevés entre ce qui est déclaré et ce qui est publié."""
    package, owner = item["package"], (repository(item.get("repository")) or "/").split("/")[0]
    declared = repository(item.get("repository"))
    fact = fact or {}
    proven = fact.get("attestation")
    if declared and proven and proven != [declared]:
        yield True, "attestation d'un autre dépôt que celui déclaré"
    if declared and fact.get("liens") and declared not in fact["liens"]:
        yield True, "dépôt déclaré absent des liens du paquet"
    words = set(re.split(r"[-_./@]+", package.lower()))
    for brand in sorted(words & BRANDS.keys()):
        if not proven or not {x.split("/")[0] for x in proven} & BRANDS[brand]:
            yield bool(owner != "" and owner not in BRANDS[brand]), f"affiliation à {brand} non démontrée"
    for other in lookalikes(item["ecosystem"], package, known):
        yield False, f"nom proche de {other}"
    mail = str(item.get("contact") or "").rpartition("@")[2].lower()
    site = urlsplit(str(item.get("homepage") or "")).hostname or ""
    if mail and site and mail != site and not site.endswith("." + mail) and not mail.endswith("." + site):
        yield False, "domaine du contact différent de celui du site"


def classify(item, fact, registry, known=(), version=None):
    """(classe, motifs) d'un composant du registre MCP. Aucune classe ne vaut approbation d'usage.

    version : celle qui sera vraiment lancée. Les preuves d'une autre version ne comptent pas pour elle.
    """
    candidate, fact = item.get("candidate") or {}, fact or {}
    version = version or candidate.get("version") or fact.get("version")
    marks = (candidate.get("sha256") or ()) if version == candidate.get("version") else ()
    status, reason, _ = quarantine.decide(registry, item["ecosystem"], item["package"], version, marks)
    if status in (quarantine.BLOCKED, quarantine.REVOKED, quarantine.QUARANTINED):
        return BLOCKED, [reason]
    if item.get("status") in ("REJECTED", "REVOKED"):
        return BLOCKED, [f"statut {item['status']} dans le registre MCP"]
    found = list(signals(item, fact, known))
    if status == quarantine.SUSPICIOUS:
        found.append((True, reason))
    if "avant" in fact:
        found.append((True, "changement de provenance depuis la dernière lecture"))
    published = set(fact.get("sha256") or [])
    if published and set(marks) - published and fact.get("version") == version:
        found.append((True, "empreinte différente de celle publiée"))
    reasons = [x for _, x in found]
    if any(x for x, _ in found):
        return SUSPICIOUS, reasons
    if item.get("class") == "interne":
        return INTERNAL, reasons
    if fact and version != fact.get("version"):
        return UNVERIFIED, [*reasons, "provenance lue pour une autre version"]
    if (fact.get("attestation") or []) != [repository(item.get("repository"))]:
        return UNVERIFIED, [*reasons, "aucune attestation reliant le paquet à son dépôt"]
    if item.get("class") == "officiel":
        return OFFICIAL, reasons
    if item.get("status") == "APPROVED":
        return COMMUNITY, reasons
    return UNVERIFIED, [*reasons, "serveur communautaire non relu"]


_INDEX = {
    "--index-url",
    "-i",
    "--extra-index-url",
    "--index",
    "--default-index",
    "--registry",
    "-f",
    "--find-links",
}
_LAUNCHERS = {"uvx", "uv", "npx", "pipx", "bunx", "pnpx"}
_PLAIN = {"-y", "--yes", "-q", "--quiet", "--isolated", "--no-cache", "--offline"}
_PLAIN |= {"--prefer-offline", "--prefer-online", "--silent", "-s", "--"}
_BROAD = re.compile(
    r"(?:.*=)?(?:/|~|/home|/Users|/root|[A-Za-z]:|\$\{?HOME\}?|%USERPROFILE%|\$\{?env:USERPROFILE\}?)[\\/]*"
)
_CODE = re.compile(
    r"(UV|PIP|PIPX|NPM_CONFIG|LD|DYLD)_\w+|NODE_(OPTIONS|PATH|EXTRA_CA_CERTS)|PATH|BASH_ENV|"
    r"PYTHON(?!UNBUFFERED\Z|IOENCODING\Z|UTF8\Z|DONTWRITEBYTECODE\Z)\w+"
)


def _launcher(tool, args):
    """Options du lanceur, avant le paquet : seules celles qui ne changent pas le code lancé passent."""
    args, chosen, i = list(args), 0, 0
    while i < len(args):
        name, _, value = args[i].partition("=")
        if not name.startswith("-"):
            if i == 0 and (tool, name) in (("uv", "tool"), ("pipx", "run")) or (i == 1 and args[0] == "tool"):
                i += 1
                continue
            return
        value, step = (value, 1) if value else (args[i + 1] if i + 1 < len(args) else "", 2)
        package = name in ("--from", "--spec", "--package") or (name == "-p" and tool in ("npx", "pnpx"))
        if name in _PLAIN:
            step = 1
        elif package:
            chosen += 1
            if chosen > 1:
                yield "plusieurs paquets demandés au lanceur"
        elif name in ("-p", "--python") and re.fullmatch(r"\d+(\.\d+)*", value):
            pass
        elif name in _INDEX:
            yield "source de paquets non standard"
        else:
            yield f"option du lanceur non relue : {name[:20]}"
            step = 1
        i += step


def _command(server):
    """Motifs tirés de la commande elle-même : ce qui change le code lancé ou ouvre tout le compte."""
    words = server.argv
    if words and re.search(r"[\\/]", words[0]):
        yield "lanceur désigné par un chemin : il peut masquer le vrai"
    whole = isinstance(server.raw.get("command"), str) and re.search(
        r"[&|;<>^`\n]|\$\(", server.raw["command"]
    )
    if whole or (words != configs._words(server.raw) and any(re.search(r"[&|<>^]", x) for x in words)):
        yield "caractère interprété par le shell : une autre commande peut suivre"
    tool = re.sub(r"\.(exe|cmd)\Z", "", re.split(r"[\\/]", words[0])[-1].lower()) if words else ""
    if tool in _LAUNCHERS:
        yield from _launcher(tool, words[1:])
    if any(_CODE.fullmatch(str(x).upper()) for x in server.raw.get("env") or {}):
        yield "variable d'environnement qui peut changer le code lancé"
    if any(_BROAD.fullmatch(x) for x in words[1:]):
        yield "accès à tout le compte ou au disque"


def _same(ecosystem, one, two):
    """Même version : 1.0 et 1.0.0 sont égales pour Python."""
    try:
        return one == two or (ecosystem == "pypi" and in_range(one, f"=={two}"))
    except InvalidVersion:
        return False


def admit(server, register, registry, facts=None):
    """Motifs refusant une configuration MCP déclarée. Vide : elle peut être présentée à la porte MCP."""
    reasons = list(_command(server))
    if server.transport == "inconnu":
        reasons.append("adresse et commande ensemble, ou transport indéterminé")
    elif server.transport in ("http", "sse"):
        if not server.loopback:
            reasons.append("serveur distant : éditeur et authentification à vérifier par une personne")
    elif not server.package:
        reasons.append("commande sans paquet identifiable")
    if server.package:
        mine = [x for x in register["components"] if x["ecosystem"] == server.ecosystem]
        name = quarantine.normalize(server.ecosystem, server.package)
        item = next((x for x in mine if quarantine.normalize(x["ecosystem"], x["package"]) == name), None)
        subject = item or {"ecosystem": server.ecosystem, "package": server.package, "class": "communautaire"}
        fact = ((facts or {}).get("paquets") or {}).get(f"{server.ecosystem}/{server.package}")
        reviewed = ((item or {}).get("candidate") or {}).get("version")
        same = bool(server.version and reviewed) and _same(server.ecosystem, server.version, reviewed)
        version = reviewed if same else server.version
        level, why = classify(subject, fact, registry, {x["package"] for x in mine}, version)
        status, reason, _ = quarantine.decide(registry, server.ecosystem, server.package, server.version)
        if status in quarantine.REFUSED:
            level, why = BLOCKED, [reason]
        if not item:
            reasons.append("absent du registre MCP")
        elif server.version and not same:
            reasons.append("version différente de celle relue")
        if level in (UNVERIFIED, SUSPICIOUS, BLOCKED):
            reasons += [f"{level} : {x}" for x in why]
        try:
            in_range(server.version or "", "", "semver" if server.ecosystem == "npm" else "pep440")
        except InvalidVersion:
            reasons.append("version non verrouillée")
    return redact_obj(reasons)


def report(root, register, registry, facts, home=None):
    servers, problems = configs.discover(root, home, project_only=home is None)
    known = {(x["ecosystem"], x["package"]) for x in register["components"]}
    rows = []
    for item in register["components"]:
        fact = ((facts or {}).get("paquets") or {}).get(f"{item['ecosystem']}/{item['package']}")
        near = {y for x, y in known if x == item["ecosystem"]}
        # Les composants du registre se ressemblent entre eux par construction : comparés, jamais signalés.
        level, why = classify(item, fact, registry, () if item["class"] == "officiel" else near)
        rows.append(
            {"nom": item["name"], "paquet": item["package"], "editeur_declare": item["publisher"]}
            | {"classe": level, "motifs": why, "statut_registre": item["status"]}
        )
    asked = [x.public() | {"refus": admit(x, register, registry, facts)} for x in servers]
    return redact_obj({"composants": rows, "configurations": asked, "illisibles": problems})


def main(argv=None):
    parser = argparse.ArgumentParser(prog="dsig mcp identity", description=__doc__)
    parser.add_argument("action", choices=["verify", "refresh"])
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--register", type=Path, default=mcpgate.REGISTER)
    parser.add_argument("--faits", type=Path, default=FACTS)
    args = parser.parse_args(argv)
    try:
        register = json.loads(args.register.read_text("utf-8"))
        facts = json.loads(args.faits.read_text("utf-8")) if args.faits.is_file() else None
        if args.action == "refresh":
            facts = refresh(register["components"], old=facts)
            text = json.dumps(facts, ensure_ascii=False, indent=1) + "\n"
            args.faits.write_text(text, encoding="utf-8", newline="\n")
        data = report(args.root, register, quarantine.current(), facts)
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(redact(error), file=sys.stderr)
        return 2
    print(json.dumps(data, ensure_ascii=False, indent=1))
    bad = any(x["classe"] in (SUSPICIOUS, BLOCKED) for x in data["composants"])
    return int(bad or any(x["refus"] for x in data["configurations"]) or bool(data["illisibles"]))


if __name__ == "__main__":
    sys.exit(main())
