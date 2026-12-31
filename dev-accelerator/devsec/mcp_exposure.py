"""Exposition réseau des serveurs MCP déclarés, sans aucune connexion.

Lit les configurations d'assistants, les fichiers Compose, Dockerfile, Caddyfile et nginx du projet. Un port
publié ailleurs ne peut pas être vu ici : le rapport le dit et ne conclut jamais « non exposé ».
"""

import argparse
import contextlib
import json
import os
import re
import sys
from pathlib import Path

from . import configs, quarantine, sessions
from .redact import redact, redact_obj

BLOCK, REVIEW = "bloquant", "a_verifier"
_SKIP = {".git", "node_modules", ".venv", "venv", "__pycache__", ".next"}
_MCP = re.compile(r"(?i)mcp(?!herson)")
WRITES = re.compile(r"(?i)(?<![a-z])(shell|commands?|exec|terminal|filesystem|write|deploy|sql)(?![a-z])")
_LOOPBACK = re.compile(r"(?:127(?:\.\d+){3}|\[?::1\]?|localhost)")


def loopback(host):
    """Vrai si l'adresse est la boucle locale, y compris comme valeur par défaut d'une variable."""
    text = re.sub(r"\$\{\w+:?-([^{}]*)\}", r"\1", str(host).strip().strip("\"'"))
    return bool(_LOOPBACK.fullmatch(text))


def published(value):
    """Vrai sauf si la publication Docker désigne la boucle locale. Une forme non reconnue est exposée."""
    text = re.sub(r"\$\{\w+:?-([^{}]*)\}", r"\1", str(value).strip().strip("\"'"))
    match = re.match(r"(127(?:\.\d+){3}|\[::1\]|localhost):", text)
    return not match


_FLAGS = {"--rm", "--init", "--privileged", "--publish-all", "--read-only", "--no-healthcheck"}
_FLAGS |= {"--interactive", "--tty", "--detach"}


def _docker(args):
    """Ports et réseau d'un « docker run » déclaré comme serveur MCP."""
    skip = False
    for i, item in enumerate(args):
        if skip or not item.startswith("-"):
            if not skip:
                return  # l'image : la suite appartient au serveur
            skip = False
            continue
        joined_short = re.match(r"-[itdP]*[a-zA-Z].", item) and not re.fullmatch(r"-[itdP]*[a-zA-Z]", item)
        skip = not (item in _FLAGS or "=" in item or re.fullmatch(r"-[itdP]+", item))
        skip = skip and (item.startswith("--") or not joined_short)
        following = args[i + 1] if i + 1 < len(args) else ""
        name, _, joined = item.partition("=")
        value = joined or following
        short = re.match(r"-[A-Za-z]*p(.*)\Z", item)  # « -dp 80:80 » et « -p80:80 » compris
        if name == "--publish" or short:
            if published((short[1].lstrip("=") or following) if short else value):
                yield BLOCK, "port Docker publié sur toutes les interfaces"
        elif re.match(r"-[A-Za-z]*P\Z", item) or item == "--publish-all":
            yield BLOCK, "tous les ports Docker publiés"
        elif name in ("--net", "--network") and value == "host":
            yield BLOCK, "réseau de l'hôte partagé avec le conteneur"
        elif item == "--privileged":
            yield BLOCK, "conteneur privilégié"
        elif "docker.sock" in item + value:
            yield BLOCK, "accès au démon Docker : équivaut à un accès administrateur"


_NETWORK = {"http", "sse", "streamable-http", "streamablehttp"}


def _listening(item):
    """Écoute d'un serveur lancé sur le poste, d'après ses arguments et ses variables."""
    args, env = item.argv[1:], item.raw.get("env") or {}
    if item.package:  # les options placées avant le paquet sont celles du lanceur : « uvx -p 3.12 »
        flat = [re.split(r"(?<=.)@|==|\[", x.partition("=")[2] if x.startswith("-") else x)[0] for x in args]
        names = [quarantine.normalize(item.ecosystem, x) for x in flat]
        name = quarantine.normalize(item.ecosystem, item.package)
        args = args[names.index(name) + 1 :] if name in names else args
    pairs = {}
    for i, text in enumerate(args):
        name, _, value = text.partition("=")
        pairs[name] = value or (args[i + 1] if i + 1 < len(args) else "")
    kinds = [pairs.get("--transport"), pairs.get("-t")]
    kinds += [v for k, v in env.items() if re.search(r"(?i)mcp\w*transport\Z", str(k))]
    kind = next((x for x in (str(y).lower().replace("_", "-") for y in kinds if y) if x in _NETWORK), "")
    network = bool({"--http", "--sse"} & pairs.keys()) or bool(kind)
    hosts = [pairs[x] for x in ("--host", "--bind", "--listen") if x in pairs]
    told = any(re.search(r"(?i)mcp\w*host\Z", str(x)) for x in env)  # jugé plus bas
    if (network or "--port" in pairs or pairs.get("-p", "").isdigit()) and not (hosts or told):
        yield BLOCK, "port ouvert sans adresse d'écoute imposée (CVE-2026-81735)"
    if any(not loopback(x) for x in hosts):
        yield BLOCK if network else REVIEW, "adresse d'écoute ou de connexion hors de la boucle locale"
    for name, value in env.items():
        if re.search(r"(?i)mcp\w*host\Z", str(name)) and not loopback(value):
            yield BLOCK, "écoute hors de la boucle locale demandée par une variable"
        elif str(value) in ("0.0.0.0", "::"):  # noqa: S104 - valeurs refusées
            yield BLOCK, "écoute sur toutes les interfaces demandée par une variable"


def server(item, registry=None):
    """(gravité, motif) d'un serveur déclaré : audit de transport V4.8, puis exposition."""
    yield from sessions.audit_server(item)
    words = item.argv[:1] + [x for x in item.argv[1:] if x != "container"]
    engine = words and re.search(r"(?i)(\A|[\\/])(docker|podman)(\.exe)?\Z", words[0])
    if engine and words[1:2] in (["run"], ["create"]):
        yield from _docker(words[2:])
    elif item.transport == "stdio":
        yield from _listening(item)
    if item.transport in ("http", "sse") and WRITES.search(item.name):
        yield REVIEW, "outils d'écriture ou d'exécution accessibles par le réseau"
    if registry and item.package:
        status, reason, _ = quarantine.decide(registry, item.ecosystem, item.package, item.version)
        if status in quarantine.REFUSED:
            yield BLOCK, reason


_KEY = re.compile(r"[\"']?([\w.-]+|<<)[\"']?\s*:(?:\s+(.*))?\Z")
_WATCHED = ("ports", "network_mode", "volumes", "privileged")
_ABOUT = ("image", "command", "entrypoint", "build", "container_name")


def _lines(text):
    """(numéro, retrait, texte) sans commentaire ni ligne vide."""
    for number, line in enumerate(text.splitlines(), 1):
        bare = re.sub(r"(?:\A|\s)#.*", "", line.replace("\t", "    ")).rstrip()
        if bare.strip() and bare.strip() != "---":
            yield number, len(bare) - len(bare.lstrip()), bare.strip()


def _services(text):
    """({service: [(ligne, retrait, texte)]}, lisible) sans analyseur YAML."""
    services, inside, level, name, clear = {}, False, None, None, True
    for number, indent, line in _lines(text):
        key = _KEY.match(line)
        if not indent:
            inside, level = bool(key) and key[1] == "services", None
            # « services: {…} » n'est pas lu : le fichier est dit non analysé s'il parle de MCP.
            clear = (
                clear and (key is not None or line.startswith(("-", "}", "]"))) and not (inside and key[2])
            )
            continue
        if not inside:
            continue
        level = level or indent
        if indent <= level:
            name = key[1] if key else None
            rest = re.sub(r"&\S+", "", (key[2] or "")).strip() if key else "?"
            clear = clear and not rest
            services[name] = []
        elif name in services:
            services[name].append((number, indent, line))
    return services, clear


def _entries(body):
    """(clé, ligne, texte) d'un service : les éléments sur plusieurs lignes sont réunis."""
    base = min((x for _, x, _ in body), default=0)
    key, item = None, None
    for number, indent, line in body:
        found = _KEY.match(line) if indent == base and not line.startswith("-") else None
        if found:
            if item:
                yield item
            key, item = found[1], (found[1], number, found[2] or "")
        elif line.startswith("-") and not (item and item[3:] and indent > item[3]):
            if item:
                yield item[:3]
            item = (key, number, line[1:].strip(), indent)
        elif item:
            item = (item[0], item[1], f"{item[2]} ; {line}", *item[3:])
    if item:
        yield item[:3]


def _ports(text):
    """Vrai si une entrée « ports » est exposée. None si elle n'est pas lisible."""
    if text.startswith("[") and "{" in text:
        rest = re.sub(r"\{[^{}]*\}", "", text)
        maps = re.findall(r"\{([^{}]*)\}", text)
        return any(map(_ports, maps)) if not re.search(r"[^\[\],;\s]", rest) and rest.endswith("]") else None
    if re.search(r"\b(target|published)\s*:", text):
        host = re.search(r"\bhost_ip\s*:\s*([^\s,;}]+)", text)
        return not (host and loopback(host[1]))
    if text.startswith("["):
        if not text.endswith("]"):
            return None
        return any(published(x) for x in text[1:-1].replace(";", "").split(",") if x.strip())
    return published(text)


def _named(text):
    """Services MCP d'un fichier Compose, d'après leur nom, leur image ou leur commande."""
    for name, body in _services(text)[0].items():
        about = [str(name), *(x[2] for x in _entries(body) if x[0] in _ABOUT)]
        if _MCP.search(" ".join(about)):
            yield name


def compose(text, known=()):
    """(gravité, service, ligne, motif) des services MCP d'un fichier Compose, et motifs de non-lecture.

    known : services reconnus dans un autre fichier Compose du même dossier, qui se complètent.
    """
    known = {*known, *_named(text)}
    services, clear = _services(text)
    if not clear and _MCP.search(text):
        yield None, None, 0, "syntaxe Compose non analysée"
    for name, body in services.items():
        if name not in known:
            keys = {x[0]: x for x in _entries(body)}
            about = [x for k, x in keys.items() if k in _ABOUT and x[2].startswith("*")]
            about += [keys["<<"]] if "<<" in keys and not keys.keys() & {"image", "build"} else []
            if about and _MCP.search(text):  # l'image cachée derrière l'ancre peut être un serveur MCP
                yield None, name, about[0][1], "ancre ou héritage non analysé"
            continue
        for key, number, value in ((x[0], x[1], x[2]) for x in _entries(body)):
            if key in ("<<", "extends") or (key in _WATCHED and re.match(r"[*&]", value)):
                yield None, name, number, "ancre ou héritage non analysé"
            elif key == "ports" and value:
                state = _ports(value)
                if state is None:
                    yield None, name, number, "liste de ports non analysée"
                elif state:
                    yield BLOCK, name, number, "port publié sur toutes les interfaces"
            elif key == "network_mode" and value.strip("\"'") == "host":
                yield BLOCK, name, number, "réseau de l'hôte partagé"
            elif key == "privileged" and value.strip("\"'").lower() in ("true", "yes", "on"):
                yield BLOCK, name, number, "conteneur privilégié"
            elif "docker.sock" in value:
                yield BLOCK, name, number, "accès au démon Docker"


def _proxy(text):
    """Serveurs MCP placés derrière un reverse proxy : l'authentification est à prouver, pas à supposer."""
    for number, line in enumerate(text.splitlines(), 1):
        bare = line.split("#")[0]
        if re.search(r"(?i)\b(reverse_proxy|proxy_pass|handle|location|route)\b", bare) and _MCP.search(bare):
            yield REVIEW, number, "serveur MCP publié par un reverse proxy : authentification à vérifier"


def _listens(text):
    for number, line in enumerate(text.splitlines(), 1):
        if re.search(r"(?:0\.0\.0\.0|--host[= ]+::|\[::\])", line) and _MCP.search(text):
            yield REVIEW, number, "image MCP à l'écoute sur toutes ses interfaces : publier sur 127.0.0.1"


_COMPOSE = re.compile(r"(?i)(docker-)?compose[\w.-]*\.ya?ml")


def files(root):
    """Constats des fichiers de déploiement du projet, et fichiers illisibles."""
    rows, problems, seen = [], [], 0

    def denied(error):
        problems.append(f"{Path(error.filename).relative_to(root).as_posix()} : lecture refusée")

    for folder, names, items in os.walk(root, onerror=denied):
        names[:] = sorted(x for x in names if x not in _SKIP)
        known = set()
        for item in filter(_COMPOSE.fullmatch, items):
            with contextlib.suppress(OSError, ValueError):  # signalé à la lecture suivante
                known |= set(_named(Path(folder, item).read_text("utf-8-sig")))
        for item in sorted(items):
            path = Path(folder, item)
            low = item.lower()
            isolated = _COMPOSE.fullmatch(item)
            nginx = low.endswith(".conf") and "nginx" in path.as_posix().lower()
            proxy = low.startswith("caddyfile") or nginx
            image = low.startswith(("dockerfile", "containerfile")) or low.endswith(".dockerfile")
            if not (isolated or proxy or image):
                continue
            place = path.relative_to(root).as_posix()
            try:
                text = path.read_text("utf-8-sig")
            except (OSError, ValueError):
                problems.append(place)
                continue
            seen += 1
            if isolated:
                for level, name, number, why in compose(text, known):
                    if level is None:
                        problems.append(f"{place}:{number} : {why}")
                    else:
                        rows.append((level, f"{place}:{number}", f"{name} : {why}"))
            else:
                rows += [(x, f"{place}:{n}", why) for x, n, why in (_proxy if proxy else _listens)(text)]
    return rows, problems, seen


def audit(root, home=None, project_only=False, registry=None):
    root = Path(root).resolve()
    servers, broken = configs.discover(root, home, project_only)
    rows = [(x, f"{y.agent}/{y.scope}/{y.name}", why) for y in servers for x, why in server(y, registry)]
    found, problems, seen = files(root)
    problems += [x["source"] for x in broken]
    rows += found
    return redact_obj(
        {
            "conforme": not problems and not any(x == BLOCK for x, _, _ in rows),
            "serveurs": len(servers),
            "fichiers": seen,
            "constats": [{"gravite": x, "ou": y, "motif": z} for x, y, z in sorted(set(rows))],
            "illisibles": sorted(problems),
            "limite": "déclarations seulement : aucun port sondé, aucun hôte distant contacté",
        }
    )


def main(argv=None):
    parser = argparse.ArgumentParser(prog="dsig mcp exposure", description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--projet", action="store_true", help="ignorer les configurations de l'utilisateur")
    args = parser.parse_args(argv)
    try:
        report = audit(args.root, project_only=args.projet, registry=quarantine.current())
    except (OSError, ValueError) as error:
        print(redact(error), file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return int(not report["conforme"])


if __name__ == "__main__":
    sys.exit(main())
