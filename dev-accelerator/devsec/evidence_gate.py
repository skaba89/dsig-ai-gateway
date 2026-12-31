"""Porte des skills : aucune version acceptée sans dossier de revue complet et décision humaine.

Complète le registre V4.8 (skills.py) : il faut les deux. Un dossier vaut pour une version, une
empreinte et un assistant. Rien n'est exécuté : le code est lu, jamais importé.
"""

import argparse
import ast
import json
import re
import sys
from datetime import date
from pathlib import Path

from . import advisories, mcpgate, skills
from .redact import redact, redact_obj

BLOCK, REVIEW = skills.BLOCK, skills.REVIEW
DOSSIERS = skills.BASE / "v50/SKILL-REVIEW-EVIDENCE.json"
TYPES = ("skill officiel", "skill communautaire", "skill interne")
FIELDS = (
    "id",
    "type",
    "auteur",
    "editeur",
    "depot",
    "version",
    "commit",
    "sha256",
    "licence",
    "cout",
    "dependances",
    "scripts",
    "binaires",
    "permissions",
    "reseau",
    "compatibilite",
    "avis",
    "revue",
    "tests",
    "risques_residuels",
    "approuve_par",
    "date",
    "expire",
)
_CALLS = {
    "eval": "code dynamique",
    "exec": "code dynamique",
    "compile": "code dynamique",
    "__import__": "code dynamique",
    "os.system": "commande lancée",
    "os.popen": "commande lancée",
    "shutil.rmtree": "suppression de fichiers",
    "os.remove": "suppression de fichiers",
    "os.unlink": "suppression de fichiers",
    "os.chmod": "modification des permissions",
    "pickle.loads": "code dynamique",
    "marshal.loads": "code dynamique",
    "os.rename": "écriture de fichiers",
    "os.replace": "écriture de fichiers",
    "shutil.move": "écriture de fichiers",
    "asyncio.create_subprocess_shell": "commande lancée",
    "asyncio.create_subprocess_exec": "commande lancée",
    "asyncio.open_connection": "accès réseau",
}
_DYNAMIC = {"eval", "exec", "compile", "__import__", "__builtins__"}
_MODULES = {
    "subprocess": "commande lancée",
    "socket": "accès réseau",
    "urllib": "accès réseau",
    "http": "accès réseau",
    "requests": "accès réseau",
    "httpx": "accès réseau",
    "ftplib": "accès réseau",
    "smtplib": "accès réseau",
    "ctypes": "code natif",
    "importlib": "code dynamique",
    "runpy": "code dynamique",
    "multiprocessing": "commande lancée",
    "winreg": "registre Windows",
    "pty": "commande lancée",
    "pip": "commande lancée",
    "builtins": "code dynamique",
    "aiohttp": "accès réseau",
    "socketserver": "accès réseau",
    "paramiko": "accès réseau",
    "webbrowser": "accès réseau",
}
_TEXT = (
    ("code dynamique", r"\b(eval|new Function)\s*\(|\bInvoke-Expression\b|\biex\b"),
    ("commande lancée", r"child_process|\bStart-Process\b|\bexecSync\b"),
    (
        "accès réseau",
        r"\bfetch\s*\(|XMLHttpRequest|Net\.WebClient|\bhttps?\.request\b|\baxios\b|WebSocket|"
        r"[\"'](node:)?(net|tls|dgram|https?|http2)[\"']",
    ),
    (
        "suppression de fichiers",
        r"\bfs\.(rm|unlink|rmdir)|\b(rm|unlink|rmdir)(Sync)?\s*\(|\bRemove-Item\b|(?<!\w)rm\s+-",
    ),
    (
        "persistance",
        r"\bcrontab\b|\bsystemctl\s+enable|schtasks|CurrentVersion\\Run|New-Service|LaunchAgents|"
        r">>\s*~?/?\S*\.(bashrc|zshrc|profile)\b",
    ),
    ("modification des permissions", r"\bchmod\b|\bicacls\b|Set-ExecutionPolicy|Set-Acl"),
    ("variable d'environnement lue", r"process\.env\b|\$env:\w*(KEY|TOKEN|SECRET)|\benviron\b"),
)
_TEXT = tuple((label, re.compile(rule, re.I if label == "persistance" else 0)) for label, rule in _TEXT)
# Dépendances possibles que ce lecteur ne sait pas énumérer : l'analyse est alors déclarée incomplète.
_OTHER = re.compile(
    r"(pyproject\.toml|setup\.(py|cfg)|pipfile|environment\.ya?ml|cargo\.toml|go\.(mod|sum)|gemfile|composer\.json|"
    r"deno\.jsonc?|.*\.gemspec|package-lock\.json|npm-shrinkwrap\.json|pnpm-lock\.yaml|constraints.*\.txt)\Z"
)
# Seules ces formes sont lues. Tout autre fichier rend l'analyse incomplète, donc le skill refusé.
_PYTHON = re.compile(r"\.py[wi]?\Z", re.I)
_CODE = re.compile(r"\.(sh|bash|zsh|js|mjs|cjs|ts|ps1|psm1|bat|cmd)\Z", re.I)
_PROSE = re.compile(r"\.(md|txt|in|json|ya?ml|toml|csv)\Z|(?:\A|/)(LICEN[CS]E|NOTICE|README|AUTHORS)\Z", re.I)
_SHEBANG = re.compile(rb"#!\s*(/\S*/)?(env\s+)?(ba|z|da)?sh\b|#!\s*(/\S*/)?(env\s+)?(node|pwsh)\b")
_LIFECYCLE = ("preinstall", "install", "postinstall", "prepare", "prepublish")


def _dotted(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    return ".".join([node.id, *reversed(parts)]) if isinstance(node, ast.Name) else ""


def _writes(node, full):
    """Vrai si l'appel peut écrire un fichier. Un mode non littéral compte comme une écriture."""
    method = isinstance(node.func, ast.Attribute) and node.func.attr
    if method in ("write_text", "write_bytes"):
        return True
    if full not in ("open", "io.open", "os.fdopen") and method != "open":
        return False
    place = 1 if full in ("open", "io.open", "os.fdopen") else 0
    mode = next((x.value for x in node.keywords if x.arg == "mode"), None)
    mode = mode or (node.args[place] if len(node.args) > place else None)
    return mode is not None and (
        not isinstance(mode, ast.Constant) or bool(set("wax+") & set(str(mode.value)))
    )


def _python(text):
    """Comportements visibles dans l'arbre syntaxique, alias d'import compris."""
    tree, names = ast.parse(text), {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for item in node.names:
                names[item.asname or item.name.split(".")[0]] = (
                    item.name if item.asname else item.name.split(".")[0]
                )
        elif isinstance(node, ast.ImportFrom) and node.module:
            for item in node.names:
                names[item.asname or item.name] = f"{node.module}.{item.name}"
                if item.name == "*":  # les noms importés deviennent invisibles
                    yield "code dynamique"
    for full in names.values():
        if full.split(".")[0] in _MODULES:
            yield _MODULES[full.split(".")[0]]
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            first, _, rest = _dotted(node.func).partition(".")
            full = names.get(first, first) + ("." + rest if rest else "")
            if full in _CALLS:
                yield _CALLS[full]
            if re.match(r"os\.(exec|spawn|posix_spawn|startfile|fork)", full):
                yield "commande lancée"
            if isinstance(node.func, ast.Attribute) and node.func.attr in ("unlink", "rmdir", "rmtree"):
                yield "suppression de fichiers"
            if _writes(node, full):
                yield "écriture de fichiers"
            if full == "getattr" and not (len(node.args) > 1 and isinstance(node.args[1], ast.Constant)):
                yield "code dynamique"
        elif isinstance(node, ast.Attribute) and node.attr in ("environ", "getenv"):
            yield "variable d'environnement lue"
        elif isinstance(node, ast.Name) and node.id in _DYNAMIC:  # « f = eval » compte autant qu'un appel
            yield "code dynamique"


def _dependencies(name, text):
    """(écosystème, paquet, version) déclarés. Version None si elle n'est pas exacte."""
    base = name.rsplit("/", 1)[-1].lower()
    if _OTHER.match(base) or re.search(r"(?m)^# /// script\s*$", text):
        raise ValueError("manifeste non pris en charge")
    if base == "package.json":
        data = json.loads(text)
        for table in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies"):
            for package, spec in (data.get(table) or {}).items():
                yield "npm", package, spec if re.fullmatch(r"\d+\.\d+\.\d+[\w.-]*", str(spec)) else None
    elif re.search(r"(?i)(\A|/)requirements([\w.-]*|/[\w./-]+)\.(txt|in)\Z", name):
        for line in text.splitlines():
            line = line.split(" #")[0].strip()
            if not line or line.startswith(("#", "--hash=")):
                continue
            if line.startswith("-") or "://" in line or " @ " in line:
                raise ValueError("dépendance indirecte ou par adresse")
            match = re.match(r"\s*([A-Za-z0-9][\w.-]*)\s*(?:\[[^\]]*\])?\s*(?:==\s*([^\s;*]+))?", line)
            if match:
                yield "pypi", re.sub(r"[-_.]+", "-", match[1]).lower(), match[2]


def static(files):
    """Lecture statique : comportements, binaires, dépendances et anomalies, sans exécution."""
    seen, binaries, packages, odd = set(), [], set(), []
    for name, body in sorted(files.items()):
        if b"\0" in body[:8192] or body[:2] == b"MZ":
            binaries.append(name)
            continue
        text = body.decode("utf-8", "replace")
        try:
            shebang = body.startswith(b"#!")
            if _PYTHON.search(name) or re.match(rb"#!\s*(/\S*/)?(env\s+)?python", body):
                seen |= set(_python(text))
            elif _SHEBANG.match(body) or (_CODE.search(name) and not shebang):
                seen |= {label for label, rule in _TEXT if rule.search(text)}
            elif shebang or not _PROSE.search(name):
                raise ValueError("type de fichier non analysé")
            packages |= set(_dependencies(name, text))
            if name.lower().endswith("package.json") and set(json.loads(text).get("scripts") or {}) & set(
                _LIFECYCLE
            ):
                seen.add("commande lancée à l'installation")
        except (SyntaxError, ValueError, AttributeError, TypeError, RecursionError):
            odd.append(name)
    return {
        "comportements": sorted(seen),
        "binaires": binaries,
        "dependances": sorted(packages, key=str),
        "illisibles": odd,
    }


def _day(value):
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def incomplete(dossier, today=None):
    """Manques d'un dossier de revue, indépendamment du contenu examiné."""
    today = today or date.today()
    missing = [x for x in FIELDS if x not in dossier]
    if missing:
        return ["champs absents : " + ", ".join(missing)]
    errors = [
        f"{x} non renseigné" for x in ("auteur", "editeur", "cout") if not str(dossier[x] or "").strip()
    ]
    lists = ("dependances", "scripts", "binaires", "permissions", "avis", "tests", "risques_residuels")
    if any(not isinstance(dossier[x], list) for x in lists) or not isinstance(dossier["reseau"], bool):
        return [*errors, "champ de mauvais type"]
    if dossier["type"] not in TYPES:
        errors.append("type non couvert par cette porte")
    if not str(dossier["depot"]).startswith("https://") or not re.fullmatch(
        "[0-9a-f]{40}", str(dossier["commit"])
    ):
        errors.append("provenance : dépôt ou commit absent")
    if not dossier["version"]:
        errors.append("version absente")
    if dossier["licence"] in (None, "", "NOASSERTION", "UNKNOWN"):
        errors.append("licence non identifiée")
    review = dossier["revue"] if isinstance(dossier["revue"], dict) else {}
    if not review.get("rapport") or (_day(review.get("date")) or date.max) > today:
        errors.append("rapport de revue absent")
    tests = dossier["tests"]
    if not tests or any(
        not isinstance(x, dict) or x.get("statut") != "PASS" or not x.get("preuve") for x in tests
    ):
        errors.append("tests absents, sans preuve ou non réussis")
    if not dossier["risques_residuels"]:
        errors.append("risques résiduels non renseignés")
    if not skills.human(dossier["approuve_par"]):
        errors.append("approbation humaine absente")
    start, end = _day(dossier["date"]), _day(dossier["expire"])
    if not start or start > today:
        errors.append("date de qualification absente ou future")
    if not end or end < today:
        errors.append("qualification expirée ou sans échéance")
    return errors


def gate(name, files, dossiers, registry, cache, agent=None, today=None, now=None):
    """Motifs de refus. Une liste vide est la seule réponse positive."""
    reasons = [m for _, m in skills.judge(name, files, registry)]
    if skills.validate(registry, today):
        reasons.append("registre des skills invalide")
    mark, found, scanned = skills.digest(files), static(files), skills.scan(files)
    rows = [x for x in dossiers.get("dossiers") or [] if x.get("id") == name]
    exact = [x for x in rows if x.get("sha256") == mark]
    if len(exact) != 1:
        why = "contenu ou version jamais qualifié" if rows else "aucun dossier de revue"
        return list(dict.fromkeys([*reasons, why if len(exact) < 2 else "dossiers en double"]))
    item = exact[0]
    missing = incomplete(item, today)
    if missing:
        return list(dict.fromkeys([*reasons, *missing]))
    for field, label in (("scripts", "script absent"), ("permissions", "permission absente")):
        if set(scanned[field]) - set(item[field]):
            reasons.append(f"{label} du dossier")
    if scanned["reseau"] and not item["reseau"]:
        reasons.append("accès réseau absent du dossier")
    entry = next((x for x in registry["skills"] if x["id"] == name), {})
    if entry.get("version") != item.get("version"):
        reasons.append("version différente entre registre et dossier")
    allowed = set(item["revue"].get("comportements") or [])
    reasons += [f"comportement non examiné : {x}" for x in found["comportements"] if x not in allowed]
    if set(found["binaires"]) - set(item["binaires"]):
        reasons.append("binaire non déclaré")
    if found["illisibles"]:
        reasons.append("fichier illisible : analyse incomplète")
    declared = {(x["ecosysteme"], x["paquet"], x["version"]) for x in item["dependances"]}
    if set(found["dependances"]) - declared:
        reasons.append("dépendance non déclarée ou sans version exacte")
    if any(not x[2] for x in declared):  # sans version, aucun avis ne peut être écarté
        reasons.append("dépendance non déclarée ou sans version exacte")
    for ecosystem, package, version in sorted(declared, key=str):
        status, _ = advisories.assess(cache, ecosystem, package, version, now)
        if status != advisories.CLEAN:
            label = "vulnérable" if status == advisories.VULNERABLE else "non auditée"
            reasons.append(f"dépendance {label} : {package}")
    if agent and (item.get("compatibilite") or {}).get(agent) != "PASS":
        reasons.append(f"compatibilité {agent} non prouvée")
    return list(dict.fromkeys(reasons))


def main(argv=None):
    parser = argparse.ArgumentParser(prog="dsig skills", description=__doc__)
    parser.add_argument("action", choices=["review", "qualify"])
    parser.add_argument("dossier", type=Path, nargs="?", help="dossier du skill ; absent : catalogue DSIG")
    parser.add_argument("--nom")
    parser.add_argument("--assistant", choices=skills.AGENTS)
    args = parser.parse_args(argv)
    try:
        if args.dossier:
            table = {args.nom or args.dossier.resolve().name: skills.load(args.dossier)}
        else:
            table = skills.catalog()
        if args.action == "review":
            data = [
                {"skill": k, "sha256": skills.digest(v), **skills.scan(v), **static(v)}
                for k, v in table.items()
            ]
            code = 0
        else:
            dossiers = json.loads(DOSSIERS.read_text("utf-8"))
            registry = json.loads(skills.REGISTRY.read_text("utf-8"))
            cache = advisories.load(mcpgate.CACHE)
            data = []
            for name, files in table.items():
                reasons = gate(name, files, dossiers, registry, cache, args.assistant)
                data.append({"skill": name, "accepte": not reasons, "motifs": reasons})
            code = int(any(not x["accepte"] for x in data))
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(redact(error), file=sys.stderr)
        return 2
    print(json.dumps(redact_obj(data), ensure_ascii=False, indent=1))
    return code


if __name__ == "__main__":
    sys.exit(main())
