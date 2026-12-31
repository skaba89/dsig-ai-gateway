"""Dépendances Python déclarées : inventaire, avis, quarantaine et admission. Lecture des fichiers seulement.

Aucun résolveur n'est lancé : une dépendance transitive n'est connue que par un verrou. Seuls des noms de
paquets du registre public sont envoyés à OSV, jamais un nom local ni la composition d'un projet.
"""

import argparse
import configparser
import json
import re
import shlex
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import advisories, configs, mal, quarantine
from .inventory import LICENSES
from .redact import redact, redact_obj

UTC = timezone.utc  # noqa: UP017 (Python 3.10)
SKIP = {".git", ".venv", "venv", "env", "node_modules", "__pycache__", ".tox", "site-packages"}
_REQ = re.compile(r"[\w.-]*(requirements|constraints)[\w.-]*\.(txt|in)\Z", re.I)
_LOCK = {"poetry.lock", "uv.lock", "Pipfile.lock"}
_OTHER = {"pyproject.toml", "Pipfile", "setup.cfg", "setup.py", "environment.yml", "environment.yaml"}
_OTHER |= {"uv.toml", "pip.conf", "pip.ini"}
# Index publics. Tout autre index peut servir des noms privés : ils ne sont pas envoyés à OSV.
_PUBLIC = re.compile(r"https://(pypi\.org|files\.pythonhosted\.org|download\.pytorch\.org)(/|\Z)", re.I)
_SPEC = re.compile(r"\s*([A-Za-z0-9](?:[\w.-]*[A-Za-z0-9])?)\s*(\[[^\]]*\])?\s*(.*)\Z", re.S)
_HASH = re.compile(r"--hash[= ]sha256:([0-9a-f]{64})")
_CI = re.compile(r"\.github/workflows/[^/]+\.ya?ml\Z|(?:\A|/)Dockerfile[\w.-]*\Z")
# Constats sur un fichier par ailleurs lu en entier.
_READABLE = (
    "source de paquets non standard",
    "index privé déclaré : aucun nom sans source publique explicite n'est envoyé",
    "backend de construction local : son code s'exécute à l'installation",
)
MALICIOUS, VULNERABLE, REFUSED = "MALVEILLANT", "VULNERABLE", "REFUSE"
APPROVED, CLEAN, UNKNOWN = "APPROUVE", "SANS_AVIS", "INCONNU"
DETECTED, NOT_DETECTED, POTENTIAL = "DETECTED", "NOT_DETECTED", "POTENTIALLY_AFFECTED"
UNVERIFIED, NOT_SCANNED = "UNVERIFIED", "NOT_SCANNED"


def files(root):
    """Manifestes du projet, suivis ou non par Git, sans entrer dans les environnements."""
    root, git = Path(root), shutil.which("git")
    names = []
    if git:
        done = subprocess.run(  # noqa: S603 - sans shell
            [git, "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            capture_output=True,
        )
        names = done.stdout.decode("utf-8", "replace").split("\0") if not done.returncode else []
    if not any(names):
        names = [x.relative_to(root).as_posix() for x in root.rglob("*") if x.is_file()]
    for name in sorted(set(filter(None, names))):
        base = name.rsplit("/", 1)[-1]
        known = _REQ.match(base) or base in _LOCK or base in _OTHER
        known = known or re.fullmatch(r"pylock(\.[\w-]+)?\.toml", base)
        known = known or re.search(r"(?:\A|/)requirements/[^/]+\.(txt|in)\Z", name) or _CI.search(name)
        if SKIP & set(name.split("/")[:-1]) or not (root / name).is_file():
            continue
        if not known and base.endswith(".txt"):  # verrou pip portant un autre nom
            with open(root / name, "rb") as stream:
                known = b"--hash=sha256:" in stream.read(100_000)
        if known:
            yield name


def text_of(path):
    """Texte d'un manifeste. PowerShell 5.1 écrit en UTF-16, que pip sait lire."""
    data = Path(path).read_bytes()
    return data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")


def requirement(text, scope="direct"):
    """Une exigence PEP 508 ou pip. Version seulement si elle est exacte, origine toujours nommée."""
    hashes = sorted(set(_HASH.findall(text)))
    text = re.split(r"\s--(?:hash|config-settings|global-option)\b", " " + text)[0].strip()
    text = re.sub(r"\A(?:-e|--editable)[= ]?\s*", "", text).split(" ;")[0]
    row = {"nom": None, "version": None, "contrainte": "", "portee": scope, "origine": "registre"}
    url = re.search(r"(?:\A|@\s*|\s)((?:git|hg|svn|bzr)\+\S+|https?://\S+|file:\S+)", text)
    if url or re.match(r"(?:\.{0,2}/|[A-Za-z]:[\\/]|\.\Z|.*\.(?:whl|tar\.gz|zip)\Z)", text):
        address = url[1] if url else text
        kind = "git" if re.match(r"(git|hg|svn|bzr)\+", address) else "local"
        row["origine"] = "url" if address.startswith("http") else kind
        found = re.match(r"\s*([A-Za-z0-9][\w.-]*)\s*(?:\[[^\]]*\])?\s*@", text) or re.search(
            r"#(?:.*&)?egg=([\w.-]+)", address
        )
        if not found and re.search(r"\.(whl|tar\.gz|zip)(?:#|\Z)", address):
            found = re.search(r"([^/\\]+?)-(\d[^-/\\]*?)(?:-[^/\\]*)?\.(?:whl|tar\.gz|zip)(?:#|\Z)", address)
            row["version"] = found[2] if found else None
        row["nom"] = quarantine.normalize("pypi", found[1]) if found else None
        return row | {"sha256": hashes}
    match = _SPEC.match(text.split(";")[0])
    if not match:
        raise ValueError("exigence illisible")
    spec = match[3].strip().strip("()").strip()
    if spec and not re.match(r"[<>=!~]", spec):
        raise ValueError("exigence illisible")
    exact = re.fullmatch(r"===?\s*([^\s,*]+)", spec)
    row |= {"nom": quarantine.normalize("pypi", match[1]), "version": exact[1] if exact else None}
    return row | {"contrainte": spec, "sha256": hashes}


def _indexed(row, other):
    """Dépendance qui peut venir d'un index privé : son nom reste local."""
    return row | {"origine": "index"} if other and row["origine"] == "registre" else row


def _pip(text, issues):
    urls = re.findall(r"(?m)^\s*(?:-i|--index-url|--extra-index-url)[ =]*(\S+)", text)
    other = any(not _PUBLIC.match(x) for x in urls)
    issues += [_READABLE[1]] if other else []
    for line in re.sub(r"\\\r?\n", " ", text).splitlines():
        line = re.split(r"(?:\A|\s)#", line)[0].strip()
        if not line:
            continue
        if line.startswith("-") and not re.match(r"-e\b|--editable\b", line):
            if re.match(r"(-i|--index-url|--extra-index-url|-f|--find-links|--trusted-host)\b", line):
                issues.append("source de paquets non standard")
            continue  # -r et -c : fichiers inventoriés séparément
        try:
            yield _indexed(requirement(line), other)
        except ValueError:
            issues.append("exigence illisible")


_VALUED = set(
    "-i --index-url --index --extra-index-url --default-index -f --find-links -t --target -c --constraint "
    "--constraints --python -p --registry --prefix --platform --python-version --group -G --extra "
    "--cache-dir --proxy --abi --implementation --root --src --timeout --retries --only-binary "
    "--no-binary --pip-args --index-strategy --project --directory --suffix "
    "--node-options -C --config-settings --log".split()
)
_INDEX = re.compile(r"(-i|--index-url|--extra-index-url|--index|--default-index)(=|\Z)")
_FILES = {"-r", "--requirement", "--requirements", "--with-requirements"}
_PACKAGE = {"--from", "--spec", "--package", "-e", "--editable", "--with", "--with-editable"}
_ONE = {"uvx", "npx", "bunx", "pnpx"}  # lancent un seul paquet, le reste lui est destiné
_VERBS = {
    "pip": {"install", "download", "wheel"},
    "pipx": {"install", "run", "inject", "upgrade"},
    "uv": {"add", "run"},
    "poetry": {"add"},
    "pdm": {"add"},
    "pipenv": {"install"},
    "npm": {"install", "i", "add", "exec", "x"},
    "pnpm": {"install", "i", "add", "dlx", "exec"},
    "yarn": {"add", "dlx"},
    "bun": {"add", "install", "x"},
}


def _wanted(ecosystem, text):
    """Paquet désigné sur une ligne de commande, « paquet@1.2 » compris."""
    if ecosystem == "npm":
        name, version = configs._split(text, "npm")
        exact = re.fullmatch(r"\d+\.\d+\.\d+[\w.+-]*", version or "")
        return {"ecosysteme": "npm", "nom": name, "version": version if exact else None, "sha256": []}
    text = re.sub(r"\A([A-Za-z0-9][\w.-]*(?:\[[^\]]*\])?)@(?=\d)", r"\1==", text)
    row = requirement(re.sub(r"\A([A-Za-z0-9][\w.-]*)@[\w^~*<>=.]+\Z", r"\1", text))  # « paquet@latest »
    return {"ecosysteme": "pypi"} | {k: row[k] for k in ("nom", "version", "sha256")}


def requested(words):
    """(paquets, fichiers d'exigences) demandés par une commande simple d'installation ou de lancement."""
    for i, word in enumerate(words):
        tool = re.sub(r"\.(exe|cmd|bat|ps1)\Z", "", re.split(r"[\\/]", word)[-1].lower())
        tool = "pip" if re.fullmatch(r"pip[\d.]*", tool) else tool
        rest, one = list(words[i + 1 :]), tool in _ONE
        while rest and rest[0].startswith("-") and tool in _VERBS:
            rest = rest[2:] if rest[0] in _VALUED else rest[1:]
        if tool == "uv" and rest[:1] == ["pip"]:
            tool, rest = "pip", rest[1:]
        elif tool == "uv" and rest[:2] in (["tool", "run"], ["tool", "install"], ["tool", "upgrade"]):
            tool, rest, one = "uvx", rest[2:], True
        if tool in _VERBS:
            if not rest or rest[0] not in _VERBS[tool]:
                continue
            one = rest[0] in ("run", "exec", "x", "dlx")
            rest = rest[1:]
        elif not one:
            continue
        ecosystem = "npm" if tool in ("npx", "bunx", "pnpx", "npm", "pnpm", "yarn", "bun") else "pypi"
        texts, names, skip = [], [], None
        for j, item in enumerate(rest):
            option, _, value = item.partition("=")
            if skip:
                (names if skip == "f" else texts if skip == "p" else []).append(item)
                skip = None
            elif item.startswith("-") and item != "-":
                kind = "f" if option in _FILES else "p" if option in _PACKAGE else None
                if kind and value:
                    (names if kind == "f" else texts).append(value)
                elif not value:
                    # -f : adresse pour pip, simple « force » pour pipx et npm.
                    force = item == "-f" and (tool == "pipx" or ecosystem == "npm")
                    skip = kind or ("v" if item in _VALUED and not force else None)
                if re.match(r"-[re](?=[^-\s])", item) and len(item) > 2:  # forme collée : -rfichier
                    (names if item[1] == "r" else texts).append(item[2:])
            else:
                if tool != "uv" or not one:  # « uv run commande » : la commande n'est pas un paquet
                    texts.append(item)
                if one:
                    more, others = requested(rest[j:]) if tool == "uv" else ([], [])
                    return _specs(ecosystem, texts) + more, names + others
        return _specs(ecosystem, texts), names
    return [], []


def _specs(ecosystem, texts):
    rows = []
    for text in (y for x in texts for y in (x.split(",") if re.fullmatch(r"[\w.,@=-]+", x) else [x])):
        try:
            rows.append(_wanted(ecosystem, text.strip("\"'")))
        except (ValueError, TypeError):
            continue  # variable, option ou motif : rien à comparer
    return [x for x in rows if x["nom"]]


def _private(words):
    """Vrai si une commande désigne un index qui n'est pas public."""
    pairs = zip(words, [*words[1:], ""], strict=False)
    return any(not _PUBLIC.match(x.partition("=")[2] or y) for x, y in pairs if _INDEX.match(x))


def _commands(text):
    """Paquets nommés par les commandes d'installation d'un workflow ou d'un Dockerfile."""
    for part in re.split(r"&&|\|\||[;|\n]", re.sub(r"\\\r?\n", " ", text)):
        part = re.sub(r"\A\s*(?:- )?(?:run:|RUN)\s*", "", part)
        try:
            words = shlex.split(part, comments=True)
            if part.lstrip().startswith("["):  # RUN ["pip", "install", …]
                words = [str(x) for x in json.loads(part)]
            elif len(words) == 1:  # run: "pip install …"
                words = shlex.split(words[0])
        except ValueError:
            words = part.split()
        origin = "index" if _private(words) else "registre"
        for item in requested(words)[0]:
            if item["ecosysteme"] == "pypi":
                base = {"contrainte": "", "portee": "ci", "origine": origin}
                yield base | {k: item[k] for k in ("nom", "version", "sha256")}


class _NoToml(ValueError):
    """Python 3.10 ne sait pas lire ce format."""


def _toml(path):
    if configs.tomllib is None:
        raise _NoToml("Python 3.11 requis pour lire ce fichier TOML")
    return configs.tomllib.loads(path.read_text("utf-8"))


def _poetry_table(table, scope):
    for name, spec in (table or {}).items():
        if name.lower() == "python":
            continue
        conf = spec if isinstance(spec, dict) else {"version": spec if isinstance(spec, str) else ""}
        kind = next((x for x in ("git", "url", "path") if conf.get(x)), None)
        text = str(conf.get("version") or "")
        exact = re.fullmatch(r"(?:===?\s*)?(\d[\w.!+-]*)", text) if "=" in text else None
        yield {
            "nom": quarantine.normalize("pypi", name),
            "version": exact[1] if exact else None,  # « 1.2 » sans opérateur est une version exacte
            "contrainte": text,
            "portee": scope,
            "origine": {"path": "local", None: "registre"}.get(kind, kind),
            "sha256": [],
        } | ({"version": text} if re.fullmatch(r"\d[\w.!+-]*", text) else {})


def _pyproject(path, issues):
    data = _toml(path)
    project, tool = data.get("project") or {}, data.get("tool") or {}
    lists = [("direct", project.get("dependencies"))]
    lists += [("option", x) for x in (project.get("optional-dependencies") or {}).values()]
    lists += [("dev", x) for x in (data.get("dependency-groups") or {}).values()]
    lists += [("build", (data.get("build-system") or {}).get("requires"))]
    lists += [("dev", (tool.get("uv") or {}).get("dev-dependencies"))]
    sources = {
        quarantine.normalize("pypi", k): v if isinstance(v, dict) else {}
        for k, v in ((tool.get("uv") or {}).get("sources") or {}).items()
    }
    indexes = [
        *((tool.get("uv") or {}).get("index") or []),
        *((tool.get("poetry") or {}).get("source") or []),
    ]
    indexes += (tool.get("pdm") or {}).get("source") or []
    urls = [x.get("url") for x in indexes] + [(tool.get("uv") or {}).get("index-url")]
    urls += (tool.get("uv") or {}).get("extra-index-url") or []
    if any(x and not _PUBLIC.match(str(x)) for x in urls):
        issues.append(_READABLE[1])
    for scope, items in lists:
        for item in items or []:
            if not isinstance(item, str):
                continue  # {include-group = "…"} : le groupe est lu à son tour
            try:
                row = requirement(item, scope)
            except ValueError:
                issues.append("exigence illisible")
                continue
            other = sources.get(row["nom"]) or {}
            if other:
                kind = next((x for x in ("git", "url", "path", "workspace") if other.get(x)), "index")
                row["origine"] = {"path": "local", "workspace": "local"}.get(kind, kind)
            yield row
    poetry = tool.get("poetry") or {}
    yield from _poetry_table(poetry.get("dependencies"), "direct")
    yield from _poetry_table(poetry.get("dev-dependencies"), "dev")
    for group in (poetry.get("group") or {}).values():
        yield from _poetry_table(group.get("dependencies"), "dev")
    if (data.get("build-system") or {}).get("backend-path"):
        issues.append("backend de construction local : son code s'exécute à l'installation")


def _locked(path, _issues):
    """poetry.lock, uv.lock et pylock.toml. Un paquet sans parent est direct, les autres transitifs."""
    data = _toml(path)
    packages = data.get("package") or data.get("packages") or []
    parents = {}
    for item in packages:
        needs = item.get("dependencies") or []
        for need in needs if isinstance(needs, dict) else [x["name"] for x in needs]:
            parents.setdefault(quarantine.normalize("pypi", need), set()).add(item["name"])
    for item in packages:
        source = item.get("source") or {}
        kind = str(source.get("type") or next(iter(source), "registry"))
        kind = next((x for x in ("vcs", "directory", "archive") if item.get(x)), kind)
        origin = {"registry": "registre", "legacy": "index", "vcs": "git", "archive": "url"}.get(kind, kind)
        address = str(source.get("registry") or item.get("index") or "https://pypi.org/")
        origin = "index" if origin == "registre" and not _PUBLIC.match(address) else origin
        parts = [*(item.get("wheels") or []), item.get("sdist") or {}, *(item.get("files") or [])]
        marks = [str(x.get("hash") or (x.get("hashes") or {}).get("sha256") or "") for x in parts]
        name = quarantine.normalize("pypi", item["name"])
        yield {
            "nom": name,
            "version": item.get("version"),
            "contrainte": "",
            "portee": "transitive" if name in parents else "direct",
            "origine": "local" if origin in ("virtual", "editable", "directory", "path", "file") else origin,
            "sha256": sorted({x.split(":")[-1] for x in marks if x}),
            "parents": sorted(parents.get(name, ())),
        }


def _pipfile(path, _issues):
    data = json.loads(path.read_text("utf-8"))
    sources = (data.get("_meta") or {}).get("sources") or []
    public = {x.get("name") for x in sources if _PUBLIC.match(str(x.get("url")))} | {None}
    other = any(x.get("name") not in public for x in sources[:1])  # la première source sert par défaut
    for table, scope in (("default", "direct"), ("develop", "dev")):
        for name, item in (data.get(table) or {}).items():
            row = requirement(name + str(item.get("version") or ""), scope)
            marks = sorted(x.split(":")[-1] for x in item.get("hashes") or [])
            private = other if item.get("index") is None else item["index"] not in public
            yield _indexed(row, private) | {"sha256": marks} | ({"origine": "git"} if item.get("git") else {})


def _other(path, issues):
    """Pipfile, setup.cfg, et formats reconnus mais non lus : ceux-ci sont signalés, jamais ignorés."""
    if path.name == "Pipfile":
        data = _toml(path)
        for table, scope in (("packages", "direct"), ("dev-packages", "dev")):
            yield from _poetry_table(data.get(table), scope)
    elif path.name == "setup.cfg":
        conf = configparser.RawConfigParser()
        conf.read_string(text_of(path))
        extras = conf["options.extras_require"].values() if "options.extras_require" in conf else []
        needs = [conf.get("options", x, fallback="") for x in ("install_requires", "setup_requires")]
        for text in (*needs, *extras):
            if text.strip().startswith("file:"):
                names = text.strip()[5:].replace(",", "\n").split()
                text = "\n".join(text_of(path.parent / x) for x in names)
            yield from _pip(text, issues)
    elif path.name in ("uv.toml", "pip.conf", "pip.ini"):
        urls = re.findall(r"(?:url|index-url)\s*=\s*[\[\"'\s]*(https?://[^\s\"']+)", text_of(path))
        issues += [_READABLE[1]] if any(not _PUBLIC.match(x) for x in urls) else []
    elif re.search(
        r"(install|setup|extras)_requires?\b" if path.suffix == ".py" else r"(?m)^\s*-\s+pip:", text_of(path)
    ):
        issues.append("format reconnu mais non lu")


def inventory(root, home=None):
    """(dépendances, problèmes, fichiers lus). Un fichier illisible est un problème, jamais une absence."""
    root, rows, problems, seen = Path(root), [], [], []
    for name in files(root):
        path, issues, seen = root / name, [], [*seen, name]
        base = path.name
        try:
            if base == "pyproject.toml":
                found = list(_pyproject(path, issues))
            elif base == "Pipfile.lock":
                found = list(_pipfile(path, issues))
            elif base in _LOCK or base.startswith("pylock"):
                found = list(_locked(path, issues))
            elif _CI.search(name):
                found = list(_commands(text_of(path)))
            elif base in _OTHER:
                found = list(_other(path, issues))
            else:
                found = list(_pip(text_of(path), issues))
                named = re.match(r"(?i)requirements|constraints", base) or re.search(
                    r"[=<>~]=|--hash|-r ", text_of(path)
                )
                if "exigence illisible" in issues and not (named or found):
                    seen.pop()  # un texte en prose, « functional_requirements.txt »
                    continue
            rows += [{"parents": []} | x | {"source": name} for x in found]
        except (OSError, ValueError, KeyError, TypeError, AttributeError, configparser.Error) as error:
            issues.append(str(error) if isinstance(error, _NoToml) else "illisible")
        problems += [{"source": name, "motif": x} for x in sorted(set(issues))]
    servers, unreadable = configs.discover(root, home, project_only=home is None)
    problems += unreadable
    for server in servers:
        if server.ecosystem == "pypi" and server.package:
            other = _private(server.argv)
            rows.append(
                {
                    "nom": server.package,
                    "version": server.version,
                    "contrainte": "",
                    "portee": "mcp",
                    "origine": "index" if other else "registre",
                    "sha256": [],
                    "parents": [],
                    "source": server.source,
                }
            )
    # Un seul index privé suffit : seuls les verrous qui nomment leur source gardent une origine publique.
    private = any(x["origine"] == "index" for x in rows) or any(
        x["motif"] == _READABLE[1] or "Python 3.11" in x["motif"] for x in problems
    )  # un fichier TOML non lu peut déclarer un index privé
    return (
        [_indexed(x, private and x["source"].rpartition("/")[2] not in _LOCK) for x in rows],
        problems,
        seen,
    )


def refresh(names, get=None, now=None):
    """Cache d'avis OSV pour des noms publics. Une réponse absente rend le paquet incomplet."""
    get, packages = get or advisories.fetch, {}
    for name in sorted(set(names)):
        try:
            found, complete = list(advisories._osv("pypi", name, get)), True
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            found, complete = [], False
        found.sort(key=lambda x: (x["id"], x["range"]))
        packages[f"pypi/{name}"] = {"complete": complete, "advisories": found}
    stamp = (now or datetime.now(UTC)).isoformat(timespec="seconds")
    return {"schema": 1, "fetched_at": stamp, "packages": packages}


def public(rows):
    return {x["nom"] for x in rows if x["origine"] == "registre" and x["nom"]}


def judge(row, registry, cache=None, now=None):
    """(statut de confiance, motifs) d'une dépendance. Inconnu ne veut dire ni malveillant ni sain."""
    status, reason, entry = quarantine.decide(registry, "pypi", row["nom"], row["version"], row["sha256"])
    if status in quarantine.REFUSED:
        item = next((x for x in registry["entrees"] if x["id"] == entry), {})
        bad = item.get("malveillant") and status == quarantine.BLOCKED
        return (MALICIOUS if bad else REFUSED), [f"{status} : {reason}"]
    if row["version"] is None or not cache:
        hits = ((cache or {}).get("packages", {}).get(f"pypi/{row['nom']}") or {}).get("advisories") or []
        if any(x["id"].startswith("MAL-") for x in hits):  # version inconnue et paquet déjà signalé
            return REFUSED, ["avis de malveillance sur ce paquet, version inconnue"]
        return UNKNOWN, ["version non verrouillée" if row["version"] is None else "avis non consultés"]
    found, hits = advisories.assess(cache, "pypi", row["nom"], row["version"], now)
    marks = sorted({x["id"] for x in hits})
    if any(x.startswith("MAL-") for x in marks):
        return MALICIOUS, marks
    if marks:
        return VULNERABLE, marks
    if status == quarantine.APPROVED:
        return APPROVED, [reason]
    return (CLEAN, []) if found == advisories.CLEAN else (UNKNOWN, ["avis absents, incomplets ou périmés"])


def audit(root, registry, cache=None, now=None, home=None):
    """Rapport. Bloquants : malveillant ou refusé. Une vulnérabilité est rapportée, pip-audit la bloque."""
    rows, problems, seen = inventory(root, home)
    counts, findings = {}, []
    for row in rows:
        if not row["nom"]:
            status, reasons = UNKNOWN, ["dépendance sans nom lisible"]
        else:
            status, reasons = judge(row, registry, cache, now)
        counts[status] = counts.get(status, 0) + 1
        if status not in (APPROVED, CLEAN) and (status != UNKNOWN or cache or row["origine"] != "registre"):
            item = {k: row[k] for k in ("nom", "version", "source", "portee", "origine")}
            findings.append(item | {"statut": status, "motifs": reasons})
    return redact_obj(
        {
            "conforme": not (unread(problems) or any(x["statut"] in (MALICIOUS, REFUSED) for x in findings)),
            "fichiers": seen,
            "dependances": len(rows),
            "bilan": counts,
            "constats": findings,
            "problemes": problems,
            "couverture": "partielle" if unread(problems) else "manifestes lus en entier",
        }
    )


def unread(problems):
    """Problèmes qui laissent une partie des dépendances inconnue."""
    return [x for x in problems if x.get("motif") not in _READABLE]


def exposure(rows, problems, seen, name, versions, facts_status=mal.CONFIRMED):
    """Exposition à un paquet signalé. NOT_DETECTED ne vaut que pour les fichiers lus."""
    if facts_status not in (mal.CONFIRMED, mal.STALE):
        return UNVERIFIED
    mine = [x for x in rows if x["nom"] == quarantine.normalize("pypi", name)]
    if any(x["version"] in versions for x in mine if x["version"]):
        return DETECTED
    if mine:
        return POTENTIAL
    if not seen:
        return NOT_SCANNED
    return UNVERIFIED if unread(problems) else NOT_DETECTED


def admission(candidate, registry, cache=None, now=None):
    """(décision, motifs). ADMIS exige tout : source, version, empreinte, licence, avis, preuves, personne."""
    row = {"origine": "registre", "version": None, "sha256": [], "nom": None} | candidate
    if not row["nom"]:
        return "REFUSE", ["nom absent"]
    row["nom"] = quarantine.normalize("pypi", row["nom"])
    status, reasons = judge(row, registry, cache, now)
    if status in (MALICIOUS, REFUSED, VULNERABLE):
        return "REFUSE", reasons
    missing = []
    if row["origine"] != "registre":
        missing.append(f"source non approuvée : {row['origine']}")
    if not row["version"]:
        missing.append("version non verrouillée")
    if not row["sha256"]:
        missing.append("empreinte absente")
    if row.get("licence") not in LICENSES:
        missing.append("licence absente ou à examiner")
    if not row.get("provenance"):
        missing.append("provenance non documentée")
    if not row.get("dependances_identifiees"):
        missing.append("dépendances transitives non identifiées")
    if not row.get("tests"):
        missing.append("aucun test rattaché")
    if status == UNKNOWN:
        missing += reasons
    if status != APPROVED:
        missing.append("approbation humaine absente du registre")
    return ("A_REVOIR", missing) if missing else ("ADMIS", [])


def main(argv=None):
    parser = argparse.ArgumentParser(prog="dsig dependencies", description=__doc__)
    parser.add_argument("action", choices=["inventory", "audit", "verify", "exposure"])
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--registry", type=Path, default=quarantine.REGISTRY)
    parser.add_argument("--cache", type=Path, help="cache d'avis OSV, écrit si --refresh")
    parser.add_argument("--refresh", action="store_true", help="envoie à OSV les seuls noms publics")
    parser.add_argument("--markdown", action="store_true")
    args = parser.parse_args(argv)
    try:
        registry = quarantine.trusted(args.registry)
        rows, problems, seen = inventory(args.root)
        cache = None
        if args.refresh:
            cache = refresh(public(rows))
            if args.cache:
                args.cache.write_text(json.dumps(cache, indent=1), encoding="utf-8", newline="\n")
        elif args.cache:
            cache = advisories.load(args.cache)
            if cache is None:
                raise ValueError("cache d'avis absent ou illisible")
    except (OSError, ValueError) as error:
        print(redact(error), file=sys.stderr)
        return 2
    code = 0
    if args.action == "inventory":
        data = {"dependances": rows, "problemes": problems, "fichiers": seen}
    elif args.action == "exposure":
        facts = json.loads(mal.FACTS.read_text("utf-8"))
        data = {}
        for name in facts["avis"]:
            status, fact, _ = mal.assess(facts, name)
            found = exposure(rows, problems, seen, fact["paquet"], fact["versions"], status)
            data[name] = {"paquet": fact["paquet"], "avis": status, "exposition": found}
        code = int(any(x["exposition"] in (DETECTED, POTENTIAL) for x in data.values()))
    else:
        data = audit(args.root, registry, cache)
        refused = any(x["statut"] in (MALICIOUS, REFUSED) for x in data["constats"])
        if args.action == "verify":  # lecture incomplète : ni conforme, ni refus établi
            code = 1 if refused else 0 if data["conforme"] else 2
    if args.markdown and args.action in ("audit", "verify"):
        print("| Dépendance | Version | Fichier | Statut | Motifs |\n|---|---|---|---|---|")
        for x in data["constats"]:
            cells = (x["nom"], x["version"], x["source"], x["statut"], ", ".join(x["motifs"]))
            print("| " + " | ".join(str(y).replace("|", r"\|") for y in cells) + " |")
    else:
        print(json.dumps(redact_obj(data), ensure_ascii=False, indent=1))
    return code


if __name__ == "__main__":
    sys.exit(main())
