"""Contrôle avant installation : refus d'une commande visant la quarantaine, et plan non exécutable.

Portée réelle : pycompat install et les commandes passées au crochet d'un assistant (hook.py). Une
installation lancée autrement, par une personne ou un script, n'est pas interceptée.
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path

from . import pydeps, quarantine
from .redact import redact, redact_obj

# Mesuré par install_lab : l'option --dry-run de pip prépare les métadonnées, donc exécute une archive source.
SAFE = ["--require-hashes", "--only-binary", ":all:", "--no-deps"]


_NPM = {"npm", "npx", "pnpm", "pnpx", "yarn", "bun", "bunx"}
_LAUNCH = {"uvx", "npx", "pnpx", "bunx"}
_TOOLS = _NPM | _LAUNCH | {"pip", "pipx", "uv", "poetry", "pdm", "pipenv"}
_ACTS = set(
    "install download wheel sync add run inject upgrade i in ins inst insta instal isnt isnta isntal isntall "
    "exec x dlx create update up upgrade it install-test a".split()
)
_ARCHIVE = re.compile(
    r"(?:\A|[/\\])([^/\\]+?)-(\d[^-/\\]*?)(?:-[^/\\]*)?\.(?:whl|tgz|zip|tar\.\w+)(?:[#?].*)?\Z"
)


class Doubt(str):
    """Motif d'un contrôle impossible, sans refus établi : une personne doit trancher."""


def _tool(word):
    word = re.sub(r"\.(exe|cmd|bat|ps1)\Z", "", re.split(r"[\\/]", word)[-1].lower())
    word = re.sub(r"\A-[a-z]*m(?=(pip|pipx|uv|poetry|pdm|pipenv)\Z)", "", word)  # python -mpip
    return "pip" if re.fullmatch(r"pip[\d.]*", word) else word


def _designated(ecosystem, word):
    """Noms qu'un mot de la commande peut désigner. Trop large par choix : seuls les refusés comptent."""
    word = word.partition("=")[2] if re.match(r"--[\w-]+=", word) else word
    for text in word.strip("\"'").split(","):
        text = text.split("npm:")[-1] if ecosystem == "npm" else text
        archive, git = (
            _ARCHIVE.search(text),
            re.search(r"(?:git\+\S*/([^/@#]+?)(?:\.git)?|([^/:]+?)\.git)(?:[@#].*)?\Z", text),
        )
        if ecosystem == "npm" and re.match(r"https?://", text):
            found = re.search(r"/((?:@|%40)[^/]+(?:/|%2f))?([^/]+)/-/[^/]+?-(\d[^/]*)\.tgz", text, re.I)
            if found:
                scope = re.sub("%40", "@", re.sub("(?i)%2f", "/", found[1] or ""))
                yield scope + found[2], found[3]
        if archive:
            yield archive[1], archive[2]
        elif git:
            yield git[1] or git[2], None
        found = re.fullmatch(
            r"(@[\w.-]+/)?([A-Za-z0-9][\w.-]*)(?:\[[^\]]*\])?\s*((?:@|[<>=!~;]).*)?", text, re.S
        )
        if found:
            exact = re.fullmatch(r"(?:@|===?)\s*v?(\d+(?:\.\d+)+[\w.+-]*)", found[3] or "")
            yield (found[1] or "") + found[2], exact[1] if exact else None


_LONG = re.compile(r"--(?:req(?!uire-)\w*|cons\w*|with-requirements)(?:=(.*))?")


def _loose(words):
    """(noms, fichiers) d'une commande d'installation, où que soient ses options et son verbe."""
    names, files = [], []
    for i, word in enumerate(words):
        tool, rest = _tool(word), words[i + 1 :]
        verbs = [x for x in rest if x in _ACTS]
        if tool not in _TOOLS or not (tool in _LAUNCH or verbs):
            continue
        ecosystem = "npm" if tool in _NPM else "pypi"
        names += [(ecosystem, *x) for item in rest for x in _designated(ecosystem, item)]
        if tool in ("pip", "uv") and verbs and verbs[0] != "run":  # « uv run pytest -rA » n'installe rien
            for j, item in enumerate(rest):
                found = re.fullmatch(r"-[A-Za-z]*[rc]|-[qvUI]*[rc](.+)", item)
                found = found or _LONG.fullmatch(item)  # pip accepte les options abrégées
                if found:
                    files.append(found[1] or (rest[j + 1] if j + 1 < len(rest) else ""))
                elif verbs[0] == "sync" and re.search(r"\.(txt|in|toml)\Z", item):
                    files.append(item)
    return names, files


def refusal(words, cwd=".", registry=None):
    """Motif de refus d'une commande simple, sinon None. Registre ou fichier illisible : refus.

    cwd : dossier, ou liste des dossiers où la commande peut s'exécuter.
    """
    packages, wanted = pydeps.requested(words)
    names, files = _loose(words)
    if not (packages or wanted or names or files):
        return None
    try:
        registry = quarantine.current() if registry is None else registry
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return "registre de quarantaine illisible, installation refusée"
    rows = [(x["ecosysteme"], x["nom"], x["version"], x["sha256"]) for x in packages]
    rows += [(*x, ()) for x in names]
    doubt = None
    folders = [cwd] if isinstance(cwd, (str, Path)) else cwd
    for name in dict.fromkeys(filter(None, [*wanted, *files])):
        name = re.sub(r"\A(?:\$PWD|\$\{PWD\})(?=/)", ".", name)
        places = [x for x in (Path(y) / os.path.expanduser(name) for y in folders) if x.is_file()]
        for place in places:
            found, issues = _file(place)
            if UNREAD in issues:
                doubt = Doubt("quarantaine non vérifiable : fichier d'exigences illisible")
            rows += [("pypi", x["nom"], x["version"], x["sha256"]) for x in found if x["nom"]]
        if not places:
            doubt = Doubt("quarantaine non vérifiable : fichier d'exigences introuvable")
    for ecosystem, name, version, marks in rows:
        status, reason, _ = quarantine.decide(registry, ecosystem, name, version, marks)
        if status in quarantine.REFUSED:
            return f"dépendance refusée {redact(name)} : {status}, {reason}"
    return doubt


UNREAD = "fichier d'exigences illisible"
_INCLUDE = re.compile(r"(?m)^[ \t]*(?:-r|-c|--requirement|--constraint)[ \t=]*([^\s#]+)")


def _file(path, seen=None):
    """Exigences d'un fichier pip et de ceux qu'il inclut, chacun lu une seule fois."""
    seen, path = set() if seen is None else seen, Path(path)
    if path.resolve() in seen:
        return [], []
    seen.add(path.resolve())
    rows, issues = [], []
    try:
        text = pydeps.text_of(path)
    except (OSError, ValueError):
        return [], [UNREAD]
    rows += pydeps._pip(text, issues)
    for name in _INCLUDE.findall(text):
        more, others = _file(path.parent / name.strip("\"'"), seen)
        rows, issues = rows + more, issues + others
    return rows, issues


def plan(path, registry, cache=None, now=None):
    """Plan d'installation à relire. Il décrit, il ne contient aucune commande à lancer."""
    rows, issues = _file(path)
    steps, risks = [], {x: "a_verifier" for x in issues}
    for row in rows:
        status, reasons = (
            pydeps.judge(row, registry, cache, now) if row["nom"] else ("INCONNU", ["nom absent"])
        )
        refused = status in (pydeps.MALICIOUS, pydeps.REFUSED)
        gaps = []
        if row["origine"] != "registre":
            gaps.append("source hors du registre public : construction, donc code exécuté")
        if not row["version"]:
            gaps.append("version non verrouillée")
        if not row["sha256"]:
            gaps.append("empreinte absente")
        decision = "REFUSE" if refused else "A_REVOIR" if gaps or status != pydeps.APPROVED else "ADMIS"
        steps.append(
            {k: row[k] for k in ("nom", "version", "origine")}
            | {"empreintes": len(row["sha256"]), "statut": status, "decision": decision}
            | {"motifs": reasons + gaps}
        )
    decisions = {x["decision"] for x in steps}
    final = next((x for x in ("REFUSE", "A_REVOIR") if x in decisions), "ADMIS" if steps else "A_REVOIR")
    return redact_obj(
        {
            "decision": "A_REVOIR" if final == "ADMIS" and risks else final,
            "executable": False,
            "dependances": steps,
            "transitives": "connues seulement si le fichier est un verrou complet",
            "problemes": sorted(risks),
            "reseau": "registre PyPI, ou aucun avec --no-index et un dossier local",
            "permissions": "compte courant, dossier neuf, jamais administrateur",
            "options_exigees": SAFE,
            "avertissement": "pip install --dry-run et pip download peuvent exécuter une archive source",
        }
    )


def main(argv=None):
    parser = argparse.ArgumentParser(prog="dsig dependencies plan", description=__doc__)
    parser.add_argument("fichier", type=Path)
    parser.add_argument("--registry", type=Path, default=quarantine.REGISTRY)
    parser.add_argument("--cache", type=Path)
    args = parser.parse_args(argv)
    try:
        registry = quarantine.trusted(args.registry)
        args.fichier.read_bytes()
        cache = pydeps.advisories.load(args.cache) if args.cache else None
    except (OSError, ValueError) as error:
        print(redact(error), file=sys.stderr)
        return 2
    data = plan(args.fichier, registry, cache)
    print(json.dumps(data, ensure_ascii=False, indent=1))
    return int(data["decision"] == "REFUSE")


if __name__ == "__main__":
    sys.exit(main())
