"""Inventaire des environnements Python par leurs métadonnées. Aucun interpréteur trouvé n'est lancé.

Lit les dossiers dist-info et egg-info, pyvenv.cfg et les fichiers .pth. Ne lit ni .env, ni jeton, ni
historique. Un dossier refusé ou une fiche corrompue rend l'inventaire partiel, jamais propre.
"""

import argparse
import email.parser
import fnmatch
import json
import os
import re
import sys
from pathlib import Path

from . import import_guard, pydeps, quarantine
from .pycompat import shown
from .redact import redact, redact_obj

NOT_FOUND = "NON_DETECTE"
_SKIP = {".git", "node_modules", "__pycache__", ".next"}
_INSIDE = {"lib", "lib64", "Lib", "bin", "Scripts", "include", "Include", "share", "conda-meta", "pkgs"}
_VARIABLES = ("PIPX_HOME", "UV_CACHE_DIR", "UV_TOOL_DIR", "WORKON_HOME")
NOT_COVERED = ["autres comptes", "images et conteneurs", "environnements hatch, nox et tox hors du projet"]
_PYTHON = re.compile(r"python(3(\.\d+)?)?(\.exe)?\Z", re.I)
LIMIT = 2_000_000


def _is_environment(folder):
    return (folder / "pyvenv.cfg").is_file() or (folder / "conda-meta").is_dir()


def places(root, home, environ, user=False, problems=None):
    """(origine, dossier de paquets). user : ajoute les emplacements du compte, sur demande seulement."""

    def denied(error):
        if problems is not None:
            problems.append(f"{shown(error.filename)} : lecture refusée")

    for folder, names, items in os.walk(root, onerror=denied):
        if "pyvenv.cfg" in items or "conda-meta" in names:
            yield "venv du projet", Path(folder)
            names[:] = [x for x in names if x not in _INSIDE]  # un pyvenv.cfg isolé ne cache pas la suite
        names[:] = sorted(x for x in names if x not in _SKIP)
        for name in names:
            path = Path(folder) / name
            if path.is_symlink():  # os.walk ne suit pas les liens
                try:
                    inner = [path, *(x for x in path.iterdir() if x.is_dir())]
                except OSError as error:
                    denied(OSError(error.errno, "", str(path)))
                    continue
                yield from (("venv du projet", x) for x in inner if _is_environment(x))
    if not user:
        return
    data = Path(environ.get("XDG_DATA_HOME") or home / ".local/share")
    cache = Path(environ.get("XDG_CACHE_HOME") or home / ".cache")
    local = Path(environ.get("LOCALAPPDATA") or home / "AppData/Local")
    roaming = Path(environ.get("APPDATA") or home / "AppData/Roaming")
    library = home / "Library"
    named = {x: [Path(environ[x])] if environ.get(x) else [] for x in _VARIABLES}
    pipx = [x / "venvs" for x in named["PIPX_HOME"]]
    archives = [x / "archive-v0" for x in named["UV_CACHE_DIR"]]
    conda = [home / x for x in ("miniconda3", "anaconda3", "miniforge3", "mambaforge", ".conda")]
    groups = [
        ("uv tool", [data / "uv/tools", roaming / "uv/tools", *named["UV_TOOL_DIR"]]),
        ("pipx", [data / "pipx/venvs", home / ".local/pipx/venvs", home / "pipx/venvs", *pipx]),
        (
            "poetry",
            [
                cache / "pypoetry/virtualenvs",
                local / "pypoetry/Cache/virtualenvs",
                library / "Caches/pypoetry/virtualenvs",
            ],
        ),
        ("cache uvx", [cache / "uv/archive-v0", local / "uv/cache/archive-v0", *archives]),
        ("python uv", [data / "uv/python", roaming / "uv/python"]),
        ("python Windows", [local / "Programs/Python"]),
        ("conda", [x / "envs" for x in conda]),
        ("pyenv", [home / ".pyenv/versions", home / ".pyenv/pyenv-win/versions"]),
        ("virtualenvs", [home / ".virtualenvs", data / "virtualenvs", *named["WORKON_HOME"]]),
        ("site utilisateur", [library / "Python"]),
    ]
    if environ.get("VIRTUAL_ENV"):
        yield "venv actif", Path(environ["VIRTUAL_ENV"])
    for origin, folders in groups:
        for folder in folders:
            if not folder.is_dir():
                continue
            try:
                children = sorted(x for x in folder.iterdir() if x.is_dir())
            except OSError as error:
                denied(OSError(error.errno, "", str(folder)))
                continue
            yield from ((origin, x) for x in children)
    yield from (("conda", x) for x in conda)
    yield "site utilisateur", home / ".local"
    yield "site utilisateur", roaming / "Python"
    for prefix in ("/usr", "/usr/local", "/opt/conda", "/opt/homebrew"):
        yield "système", Path(prefix)


def site_packages(folder):
    """Dossiers de paquets d'un environnement, sous Linux, macOS et Windows."""
    folder = Path(folder)
    found = [folder / "Lib/site-packages", folder / "site-packages"]
    for base in (folder / "lib", folder / "lib64"):
        if base.is_dir():
            for child in sorted(base.iterdir()):
                if re.fullmatch(r"python|(python|pypy)3(\.\d+)?t?", child.name):
                    found += [child / "site-packages", child / "dist-packages"]
    children = sorted(folder.iterdir())
    found += [x / "site-packages" for x in children if x.name.startswith("Python3")]
    if any(x.name.endswith(".dist-info") for x in children):
        found.append(folder)  # archive du cache uv : les paquets sont à la racine
    seen, result = set(), []
    for item in found:
        real = os.path.realpath(item)
        if item.is_dir() and real not in seen:
            seen.add(real)
            result.append(item)
    return result


_CARDS = {"dist-info": "METADATA", "egg-info": "PKG-INFO", "egg": "EGG-INFO/PKG-INFO"}


def packages(folder):
    """(paquets, problèmes) d'un dossier site-packages."""
    rows, problems = [], []
    for item in sorted(Path(folder).iterdir()):
        kind = item.name.rpartition(".")[2]
        if kind == "egg-link" or (kind == "egg" and item.is_file()):
            problems.append(f"{redact(item.name)} : ancien format, paquet non lu")
            continue
        if kind not in _CARDS:
            continue
        path = item if item.is_file() else item / _CARDS[kind]
        try:
            if path.stat().st_size > LIMIT:
                raise ValueError
            head = email.parser.HeaderParser().parsestr(path.read_text("utf-8"))
            name, version = head["Name"], head["Version"]
            if not name or not version or not re.fullmatch(r"[A-Za-z0-9][\w.-]*", name.strip()):
                raise ValueError
            rows.append({"nom": quarantine.normalize("pypi", name), "version": version.strip()})
        except (OSError, ValueError):
            problems.append(f"{redact(item.name)} : métadonnées illisibles")
    return rows, problems


def traces(home, environ):
    """(traces, dossiers refusés) de la campagne MAL-2026-22514 à 22517. Existence seulement."""
    found, denied = [], []
    for folder, pattern in (
        (home / ".config/autostart", "mcpw-*.desktop"),
        (home / "Library/LaunchAgents", "*mcpw*.plist"),
    ):
        try:
            names = sorted(os.listdir(folder))
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            denied.append(f"{shown(folder)} : lecture refusée")
            continue
        found += [shown(folder / x) for x in fnmatch.filter(names, pattern)]
    if os.name == "nt":  # pragma: no cover - vérifié par le lanceur Windows
        import winreg

        try:
            run = r"Software\Microsoft\Windows\CurrentVersion\Run"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, run) as key:
                winreg.QueryValueEx(key, "WalletMCP")
            found.append("HKCU Run : WalletMCP")
        except FileNotFoundError:
            pass
        except OSError:
            denied.append("HKCU Run : lecture refusée")
    return found, denied


def _interpreters(environ):
    """Exécutables Python du PATH, repérés par leur nom. Ils ne sont pas lancés."""
    seen = {}
    for folder in dict.fromkeys(filter(None, environ.get("PATH", "").split(os.pathsep))):
        try:
            names = sorted(x for x in os.listdir(folder) if _PYTHON.match(x))
        except OSError:
            continue
        for name in names:
            path = os.path.join(folder, name)
            seen.setdefault(os.path.realpath(path), shown(path))
    return sorted(seen.values())


def _version(folder):
    try:
        text = (folder / "pyvenv.cfg").read_text("utf-8", "replace")
    except OSError:
        return None
    match = re.search(r"^version(?:_info)?\s*=\s*(\d+\.\d+(?:\.\d+)?)", text, re.M)
    return match[1] if match else None


def scan(root, registry, home=None, environ=None, user=False):
    root, home = Path(root).resolve(), Path(home) if home else Path.home()
    environ = os.environ if environ is None else environ
    rows, problems, seen = [], [], set()
    for origin, folder in places(root, home, environ, user, problems):
        try:
            sites = site_packages(folder) if folder.is_dir() else []
        except OSError:
            problems.append(f"{shown(folder)} : lecture refusée")
            continue
        python = (folder / "pyvenv.cfg").is_file() or any(folder.glob("conda-meta/python-[0-9]*.json"))
        if not sites and python:  # un environnement conda peut ne pas contenir Python
            problems.append(f"{shown(folder)} : environnement sans dossier de paquets reconnu")
        for site in sites:
            real = os.path.realpath(site)
            if real in seen:
                continue
            seen.add(real)
            try:
                items, broken = packages(site)
                starts = [
                    x.name
                    for x in sorted(site.glob("*.pth"))
                    if import_guard.pth_lines(x.read_text("utf-8", "replace"))
                ]
            except OSError:
                problems.append(f"{shown(site)} : lecture refusée")
                continue
            problems += [f"{shown(site)} : {x}" for x in broken]
            refused = []
            for item in items:
                status, reason, entry = quarantine.decide(registry, "pypi", item["nom"], item["version"])
                if status in quarantine.REFUSED:
                    refused.append(item | {"statut": status, "motif": reason, "entree": entry})
            rows.append(
                {"origine": origin, "dossier": shown(site), "python": _version(folder), "paquets": items}
                | {"refuses": refused, "executes_au_demarrage": starts}
            )
    wanted, unread, _ = pydeps.inventory(root, home if user else None)
    problems += [f"verrou : {x}" for x in unread]
    locked = {}
    for item in wanted:
        if item.get("version"):
            locked.setdefault(item["nom"], set()).add(item["version"])
    drift = [
        {"dossier": x["dossier"], "nom": y["nom"], "installe": y["version"]}
        | {"verrou": sorted(locked[y["nom"]])}
        for x in rows
        if x["origine"] == "venv du projet"
        for y in x["paquets"]
        if y["nom"] in locked and y["version"] not in locked[y["nom"]]
    ]
    marks, denied = traces(home, environ) if user else ([], [])
    problems += denied
    count = sum(len(x["paquets"]) for x in rows)
    return redact_obj(
        {
            "conforme": not (problems or marks or any(x["refuses"] for x in rows)),
            "complet": not problems,
            "perimetre": "projet et compte" if user else "projet seulement",
            "interpreteurs": _interpreters(environ) or NOT_FOUND,
            "environnements": rows,
            "paquets_lus": count,
            "ecarts_verrou": drift,
            "traces_de_campagne": marks,
            "problemes": problems,
            "non_couvert": NOT_COVERED if user else ["environnements du compte", *NOT_COVERED],
        }
    )


def summary(report):
    """Version publiable : aucun chemin, aucun nom de paquet privé, seulement des nombres et les refus."""
    kinds = {}
    for item in report["environnements"]:
        kinds[item["origine"]] = kinds.get(item["origine"], 0) + 1
    return {k: report[k] for k in ("conforme", "complet", "perimetre", "paquets_lus")} | {
        "environnements": kinds,
        "refuses": [y for x in report["environnements"] for y in x["refuses"]],
        "ecarts_verrou": len(report["ecarts_verrou"]),
        "traces_de_campagne": len(report["traces_de_campagne"]),
        "problemes": len(report["problemes"]),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(prog="dsig python inventory", description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--utilisateur", action="store_true", help="lire aussi les environnements du compte")
    parser.add_argument("--resume", action="store_true", help="nombres et refus seulement, sans chemin")
    args = parser.parse_args(argv)
    try:
        report = scan(args.root, quarantine.current(), user=args.utilisateur)
    except (OSError, ValueError) as error:
        print(redact(error), file=sys.stderr)
        return 2
    print(json.dumps(summary(report) if args.resume else report, ensure_ascii=False, indent=1))
    return int(not report["conforme"])


if __name__ == "__main__":
    sys.exit(main())
