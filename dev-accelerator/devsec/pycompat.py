"""Compatibilité Python : interpréteurs, matrice, diagnostic et installation utilisateur en mode plan."""

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

from . import configs, quarantine
from .redact import redact, redact_obj, run
from .versions import InvalidVersion, in_range

FOLDER = Path(__file__).resolve().parents[1] / "v48"
REQUIREMENTS = FOLDER / "python-requirements.json"
PYTHONS = ("3.10", "3.11", "3.12", "3.13", "3.14")
PROBE = (
    "import json,sys,sysconfig;print(json.dumps({'version':'%d.%d.%d'%sys.version_info[:3],"
    "'final':sys.version_info[3]=='final','executable':sys.executable,'venv':sys.prefix!=sys.base_prefix,"
    "'libre':bool(sysconfig.get_config_var('Py_GIL_DISABLED'))}))"
)


def shown(path):
    """Chemin affichable, sans le nom du compte."""
    home = str(Path.home())
    return redact(str(path).replace(home, "~"))


def probe(command):
    """Interroge un interpréteur en mode isolé. None s'il ne répond pas (alias du Store, par exemple)."""
    code, out, _ = run([*command, "-I", "-B", "-c", PROBE], timeout=20)
    try:
        return json.loads(out) if not code else None
    except ValueError:
        return None


def _on_path(environ):
    names = re.compile(r"python(3(\.\d+)?)?(\.exe)?\Z", re.I)
    for folder in dict.fromkeys(filter(None, environ.get("PATH", "").split(os.pathsep))):
        try:
            entries = sorted(os.listdir(folder))
        except OSError:
            continue
        for name in entries:
            path = Path(folder) / name
            if names.match(name) and path.is_file() and os.access(path, os.X_OK):
                yield path


def interpreters(environ=None):
    """Interpréteurs distincts du PATH, du lanceur Windows et de uv."""
    environ = os.environ if environ is None else environ
    commands = [("PATH", [str(p)]) for p in _on_path(environ)]
    code, out, _ = run(["py", "-0p"], timeout=20)
    if not code:
        commands += [("py", [x]) for x in re.findall(r"([A-Za-z]:\\.*?python[\w.]*\.exe)", out, re.I)]
    code, out, _ = run(
        ["uv", "python", "list", "--only-installed", "--offline", "--output-format", "json"], timeout=20
    )
    if not code:
        try:
            commands += [("uv", [x["path"]]) for x in json.loads(out) if x.get("path")]
        except (ValueError, KeyError, TypeError, AttributeError):
            pass
    found, broken = {}, []
    for source, command in commands:
        data = probe(command)
        if not data:
            broken.append(shown(command[0]))
            continue
        real = os.path.realpath(data["executable"])
        item = found.setdefault(
            real,
            {
                "version": data["version"],
                "chemin": shown(real),
                "sources": [],
                "venv": data["venv"],
                "preversion": not data["final"],
                "sans_gil": data["libre"],
            },
        )
        if source not in item["sources"]:
            item["sources"].append(source)
    rows = sorted(found.values(), key=lambda x: ([int(n) for n in x["version"].split(".")], x["chemin"]))
    return rows, sorted(set(broken))


def environments(root):
    """Environnements virtuels du projet, lus dans pyvenv.cfg sans exécuter leur Python."""
    for name in (".venv", "venv", "env"):
        folder = Path(root) / name
        config = folder / "pyvenv.cfg"
        if not config.is_file():
            continue
        text = config.read_text("utf-8", "replace")
        match = re.search(r"^version(?:_info)?\s*=\s*(\d+\.\d+(?:\.\d+)?)", text, re.M)
        home = re.search(r"^home\s*=\s*(.+)$", text, re.M)
        yield {
            "nom": name,
            "version": match[1] if match else None,
            "casse": not home or not Path(home[1].strip()).is_dir(),
        }


def requirements(path=REQUIREMENTS):
    data = json.loads(Path(path).read_text("utf-8"))
    return data["packages"]


def matrix(packages=None, pythons=PYTHONS):
    """Compatibilité déclarée par Requires-Python. Une métadonnée absente donne UNKNOWN."""
    rows = {}
    for name, item in (packages or requirements()).items():
        cells = {}
        for python in pythons:
            try:
                fits = in_range(python, item["requires_python"])
                cells[python] = "UNKNOWN" if not item["requires_python"] else "OUI" if fits else "NON"
            except InvalidVersion:
                cells[python] = "UNKNOWN"
        rows[f"{name} {item['version']}"] = cells
    return rows


def _server_python(server):
    """Interpréteur désigné par une configuration MCP : option --python, commande python, sinon inconnu."""
    args = [str(x) for x in server.raw.get("args") or []]
    for option in ("--python", "-p"):
        if option in args[:-1]:
            return args[args.index(option) + 1]
    match = re.fullmatch(r"python(3\.\d+)(\.exe)?", server.command or "", re.I)
    return match[1] if match else None


def doctor(root, home=None, environ=None, packages=None, project_only=False):
    """Constats et recommandations. Ne modifie rien."""
    packages = requirements() if packages is None else packages
    found, broken = interpreters(environ)
    usable = [x["version"] for x in found if not x["venv"] and not x["preversion"] and not x["sans_gil"]]
    issues = []

    def add(code, detail, advice):
        issues.append({"code": code, "detail": detail, "conseil": advice})

    if not usable:
        add(
            "interpreteur-absent",
            "aucun Python stable trouvé",
            "installer Python 3.12 pour l'utilisateur, après accord",
        )
    elif not any(in_range(x, ">=3.10") for x in usable):
        add("version-incompatible", "Python 3.10 minimum", "ajouter Python 3.12 sans retirer l'existant")
    for item in broken:
        add(
            "interpreteur-muet",
            item,
            "alias ou installation incomplète : ne pas l'utiliser pour un serveur MCP",
        )
    for item in environments(root):
        if item["casse"]:
            add("environnement-casse", item["nom"], "le Python d'origine a disparu : recréer l'environnement")
        elif item["version"] and not in_range(item["version"], ">=3.10"):
            add(
                "version-incompatible",
                f"{item['nom']} : Python {item['version']}",
                "recréer avec Python 3.12",
            )
    active = (os.environ if environ is None else environ).get("VIRTUAL_ENV")
    if active and Path(active).resolve().parent != Path(root).resolve():
        add("mauvais-environnement", shown(active), "environnement actif d'un autre projet : le désactiver")
    servers, unreadable = configs.discover(root, home, project_only)
    for item in unreadable:
        add("configuration-incorrecte", item["source"], "corriger la syntaxe du fichier")
    seen = {}
    for server in servers:
        label = f"{server.agent}/{server.scope}/{redact(server.name)}"
        if server.transport == "inconnu":
            add("configuration-incorrecte", label, "ni commande ni URL")
        known = packages.get(server.package) if server.ecosystem == "pypi" else None
        if not known:
            continue
        if server.version:
            seen.setdefault(server.package, set()).add(server.version)
            try:
                if in_range(server.version, f"< {known['version']}"):
                    add(
                        "paquet-obsolete",
                        f"{label} : {server.package} {server.version}",
                        f"qualifier {known['version']} dans le registre MCP",
                    )
            except InvalidVersion:
                add("configuration-incorrecte", f"{label} : version illisible", "fixer une version exacte")
        wanted = _server_python(server)
        try:
            good = (
                in_range(wanted, known["requires_python"])
                if wanted
                else any(in_range(x, known["requires_python"]) for x in usable)
            )
        except InvalidVersion:
            good = True  # chemin explicite : non jugé ici
        if not good:
            add(
                "version-incompatible",
                f"{label} : {server.package} exige Python {known['requires_python']}",
                "préciser --python 3.12 dans cette seule configuration",
            )
    for package, versions in seen.items():
        if len(versions) > 1:
            add(
                "conflit-de-versions",
                f"{package} : {', '.join(sorted(versions))}",
                "retenir une seule version qualifiée",
            )
    return redact_obj(
        {
            "interpreteurs": found,
            "environnements": list(environments(root)),
            "constats": issues,
            "modifications": 0,
        }
    )


def user_folder(environ=None):
    """Dossier utilisateur, jamais un emplacement système."""
    environ = os.environ if environ is None else environ
    if os.name == "nt":
        return Path(environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "dsig" / "mcp"
    return Path(environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "dsig" / "mcp"


def _elevated():
    if os.name == "nt":
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    return os.geteuid() == 0


def plan(package, version, python, lock, folder=None, links=None):
    """Étapes d'installation isolée. Refuse un verrou incomplet ou une version flottante."""
    lock = Path(lock)
    text = lock.read_text("utf-8").replace("\\\n", " ")
    lines = [x.strip() for x in text.splitlines() if x.strip() and not x.strip().startswith("#")]
    pins = {}
    for line in lines:
        match = re.match(r"([A-Za-z0-9][\w.-]*)(?:\[[^\]]*\])?==([^\s;]+)", line)
        if not match or not re.search(r"--hash=sha256:[0-9a-f]{64}", line) or "://" in line or " @ " in line:
            raise ValueError("verrou refusé : chaque ligne exige une version exacte et une empreinte sha256")
        name = re.sub(r"[-_.]+", "-", match[1]).lower()
        pins[name], marks = match[2], re.findall(r"--hash=sha256:([0-9a-f]{64})", line)
        status, reason, _ = quarantine.decide(quarantine.current(), "pypi", name, match[2], marks)
        if status in quarantine.REFUSED:
            raise ValueError(f"dépendance refusée : {name}, {status}, {reason}")
    if pins.get(package) != version:
        raise ValueError("le verrou ne contient pas le paquet à cette version")
    target = Path(folder or user_folder()) / f"{package}-{version}"
    binary = target / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    source = (
        ["--no-index", "--find-links", str(links)] if links else ["--index-url", "https://pypi.org/simple"]
    )
    return {
        "paquet": package,
        "version": version,
        "dossier": target,
        "paquets": len(pins),
        "empreinte_verrou": hashlib.sha256(lock.read_bytes()).hexdigest(),
        "etapes": [
            [str(python), "-I", "-m", "venv", str(target)],
            [
                str(binary),
                "-I",
                "-m",
                "pip",
                "--isolated",
                "--disable-pip-version-check",
                "install",
                "--require-hashes",
                "--only-binary",
                ":all:",
                "--no-deps",
                *source,
                "-r",
                str(lock.resolve()),
            ],
        ],
    }


def apply(steps, authorization, digest):
    """Exécute un plan relu. Exige une référence d'accord et l'empreinte exacte du verrou relu."""
    if not re.fullmatch(r"[\w./#-]{4,80}", authorization or ""):
        raise PermissionError("référence d'autorisation requise")
    if digest != steps["empreinte_verrou"]:
        raise PermissionError("le verrou a changé depuis la relecture")
    if _elevated():
        raise PermissionError("refus d'installer avec des droits administrateur")
    if os.path.lexists(steps["dossier"]):
        raise FileExistsError("dossier existant conservé")
    steps["dossier"].parent.mkdir(parents=True, exist_ok=True)
    for command in steps["etapes"]:
        code, _, err = run(command, timeout=600)
        if code:
            return {"ok": False, "erreur": err[-500:], "dossier": shown(steps["dossier"])}
    return {"ok": True, "dossier": shown(steps["dossier"])}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    one = commands.add_parser("doctor")
    one.add_argument("--root", type=Path, default=Path("."))
    one.add_argument("--projet", action="store_true", help="ignorer les configurations de l'utilisateur")
    commands.add_parser("matrix")
    two = commands.add_parser(
        "install", help="affiche le plan ; --appliquer exige --autorisation et --empreinte"
    )
    for name in ("paquet", "version", "verrou"):
        two.add_argument(name)
    two.add_argument("--python", default=sys.executable)
    two.add_argument("--dossier", type=Path)
    two.add_argument("--wheels", type=Path, help="dossier local, aucun accès réseau")
    two.add_argument("--appliquer", action="store_true")
    two.add_argument("--autorisation")
    two.add_argument("--empreinte")
    args = parser.parse_args(argv)
    if args.action == "matrix":
        print(json.dumps(matrix(), ensure_ascii=False, indent=1))
        return 0
    if args.action == "doctor":
        report = doctor(args.root, project_only=args.projet)
        print(json.dumps(report, ensure_ascii=False, indent=1))
        return int(bool(report["constats"]))
    try:
        steps = plan(args.paquet, args.version, args.python, args.verrou, args.dossier, args.wheels)
        if args.appliquer:
            result = apply(steps, args.autorisation, args.empreinte)
            print(json.dumps(result, ensure_ascii=False))
            return int(not result["ok"])
    except (OSError, ValueError) as error:
        print(redact(error), file=sys.stderr)
        return 2
    steps = steps | {
        "dossier": shown(steps["dossier"]),
        "etapes": [[shown(x) for x in s] for s in steps["etapes"]],
    }
    print(
        json.dumps(
            {"mode": "plan", "modifications": 0, "path_modifie": False} | steps, ensure_ascii=False, indent=1
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
