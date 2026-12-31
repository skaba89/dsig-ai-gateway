"""Laboratoire d'installation : ce que pip exécute vraiment, mesuré avec des paquets fictifs inoffensifs.

Refuse de démarrer si le réseau est ouvert. Environnement jetable, sans variable héritée ni dossier
personnel, durée et ressources bornées. Le seul effet des paquets est d'écrire un marqueur dans ce dossier.
"""

import argparse
import base64
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

from . import package_inspect
from .mcp_lab import check, network_is_closed

NAME = "dsig_labo_inoffensif"
MARK = "import os,pathlib;pathlib.Path(os.environ['DSIG_MARQUEUR'],{!r}).write_text('vu')"
_BACKEND = """
import os, pathlib, zipfile
WHEEL = 'Wheel-Version: 1.0\\nGenerator: labo\\nRoot-Is-Purelib: true\\nTag: py3-none-any\\n'
def _mark(name): pathlib.Path(os.environ['DSIG_MARQUEUR'], name).write_text('vu')
def _meta(folder):
    path = pathlib.Path(folder, 'NOM-1.0.dist-info'); path.mkdir()
    (path / 'METADATA').write_text('Metadata-Version: 2.1\\nName: NOM\\nVersion: 1.0\\n')
    (path / 'WHEEL').write_text(WHEEL)
    return path.name
def prepare_metadata_for_build_wheel(folder, config_settings=None):
    _mark('metadonnees'); return _meta(folder)
def build_wheel(folder, config_settings=None, metadata_directory=None):
    _mark('construction')
    name = 'NOM-1.0-py3-none-any.whl'
    with zipfile.ZipFile(pathlib.Path(folder, name), 'w') as z:
        z.writestr('NOM/__init__.py', '')
        z.writestr('NOM-1.0.dist-info/METADATA', 'Metadata-Version: 2.1\\nName: NOM\\nVersion: 1.0\\n')
        z.writestr('NOM-1.0.dist-info/WHEEL', WHEEL)
        z.writestr('NOM-1.0.dist-info/RECORD', '')
    return name
""".replace("NOM", NAME)


def wheel(folder, extra=None, name=NAME, meta="", bad_record=False):
    """Wheel fictif valide. extra : fichiers ajoutés."""
    info = f"{name}-1.0.dist-info"
    files = {
        f"{name}/__init__.py": "VALEUR = 1\n",
        f"{info}/METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n{meta}",
        f"{info}/WHEEL": "Wheel-Version: 1.0\nGenerator: labo\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
    } | (extra or {})
    rows = []
    for path, text in files.items():
        mark = base64.urlsafe_b64encode(hashlib.sha256(text.encode()).digest()).rstrip(b"=").decode()
        rows.append(f"{path},sha256={'A' * 43 if bad_record else mark},{len(text.encode())}")
    target = Path(folder) / f"{name}-1.0-py3-none-any.whl"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, text in files.items():
            archive.writestr(path, text)
        archive.writestr(f"{info}/RECORD", "\n".join([*rows, f"{info}/RECORD,,"]) + "\n")
    return target


def sdist(folder, files, name=NAME):
    """Archive source fictive."""
    target, root = Path(folder) / f"{name}-1.0.tar.gz", f"{name}-1.0"
    base = {"PKG-INFO": f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n"}
    with tarfile.open(target, "w:gz") as archive:
        for path, text in (base | files).items():
            item = tarfile.TarInfo(f"{root}/{path}")
            item.size = len(text.encode())
            archive.addfile(item, io.BytesIO(text.encode()))
    return target


def fingerprint():
    """Empreinte du code mesuré : un rapport produit par un autre code ne vaut pas preuve."""
    names = ("install_lab.py", "package_inspect.py", "import_guard.py")
    parts = [(Path(__file__).parent / x).read_bytes().replace(b"\r\n", b"\n") for x in names]
    return hashlib.sha256(b"\0".join(parts)).hexdigest()


def _limits():
    import resource

    resource.setrlimit(resource.RLIMIT_CPU, (120, 120))
    resource.setrlimit(resource.RLIMIT_FSIZE, (200 << 20, 200 << 20))


class _Env:
    """Environnement virtuel neuf. Ce n'est pas une clôture : l'isolement vient de l'espace réseau fermé."""

    def __init__(self, folder):
        self.folder, self.marks = Path(folder), Path(folder) / "marqueurs"
        self.marks.mkdir()
        self.env = {x: os.environ[x] for x in ("SYSTEMROOT", "PATH") if x in os.environ} | {
            x: str(self.folder) for x in ("HOME", "USERPROFILE", "TMPDIR", "TEMP", "TMP")
        }
        self.env |= {"DSIG_MARQUEUR": str(self.marks), "PIP_CONFIG_FILE": os.devnull, "PIP_NO_INPUT": "1"}
        self.run(sys.executable, "-m", "venv", str(self.folder / "venv"))
        self.python = self.folder / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")

    def run(self, *command):
        return subprocess.run(  # noqa: S603 - sans shell
            list(command),
            env=self.env,
            cwd=self.folder,
            capture_output=True,
            timeout=300,
            stdin=subprocess.DEVNULL,
            preexec_fn=_limits if os.name == "posix" else None,  # noqa: PLW1509 - aucun fil d'exécution ici
        ).returncode

    def pip(self, *options):
        for mark in self.marks.iterdir():
            mark.unlink()
        code = self.run(
            str(self.python),
            "-m",
            "pip",
            "--disable-pip-version-check",
            *options[:1],
            "--no-index",
            *options[1:],
        )
        return code, {x.name for x in self.marks.iterdir()}


def scenario(folder):
    """Mesures. Chaque ligne dit ce qui a été observé, pas ce qui est supposé."""
    rows, lab = [], _Env(folder)
    sources, wheels = lab.folder / "sources", lab.folder / "wheels"
    sources.mkdir()
    wheels.mkdir()
    build = '[build-system]\nrequires = []\nbuild-backend = "moteur"\nbackend-path = ["."]\n'
    source = sdist(sources, {"pyproject.toml": build, "moteur.py": _BACKEND})
    safe = ["--only-binary", ":all:", "--no-deps"]

    code, marks = lab.pip("install", "--no-deps", "--dry-run", str(source))
    check(rows, "pip install --dry-run exécute une archive source", not code and "metadonnees" in marks)
    code, marks = lab.pip("download", "--no-deps", "-d", str(lab.folder / "copie"), str(source))
    check(rows, "pip download exécute le code d'une archive source", not code and bool(marks))
    code, marks = lab.pip("install", *safe, "--find-links", str(sources), NAME)
    check(rows, "--only-binary :all: refuse l'archive source, aucun code exécuté", bool(code) and not marks)

    good = wheel(wheels)
    report = package_inspect.inspect(good, {"schema": 1, "entrees": []})
    check(rows, "wheel inoffensif : aucun constat à la lecture", report["decision"] == "SANS_CONSTAT")
    lock = lab.folder / "verrou.txt"
    lock.write_text(f"{NAME}==1.0 --hash=sha256:{'0' * 64}\n", encoding="utf-8")
    options = [*safe, "--require-hashes", "--find-links", str(wheels), "-r", str(lock)]
    code, marks = lab.pip("install", *options)
    check(rows, "empreinte différente : installation refusée", bool(code) and not marks)
    lock.write_text(f"{NAME}==1.0 --hash=sha256:{report['sha256']}\n", encoding="utf-8")
    code, marks = lab.pip("install", *options)
    check(rows, "wheel verrouillé installé sans exécuter de code", not code and not marks)
    check(rows, "import du paquet installé", not lab.run(str(lab.python), "-c", f"import {NAME}"))

    other = NAME + "_pth"
    trap = wheel(wheels, {f"{other}.pth": MARK.format("demarrage") + "\n"}, name=other)
    decision = package_inspect.inspect(trap, {"schema": 1, "entrees": []})["decision"]
    check(rows, "wheel avec .pth exécutable : refusé à la lecture", decision == "REFUSE")
    code, marks = lab.pip("install", *safe, "--find-links", str(wheels), other)
    lab.run(str(lab.python), "-c", "pass")
    started = {x.name for x in lab.marks.iterdir()}
    check(rows, "un .pth s'exécute au démarrage suivant, sans import", not code and "demarrage" in started)
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(prog="dsig packages qualify", description=__doc__)
    parser.add_argument("--sortie", type=Path)
    args = parser.parse_args(argv)
    if not network_is_closed():
        print("BLOCKED : réseau ouvert, lancer sous « unshare -n »", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix="dsig-labo-", ignore_cleanup_errors=True) as name:
        rows = scenario(Path(name).resolve())
    good = all(x["ok"] for x in rows)
    data = {
        "python": sys.version.split()[0],
        "code_sha256": fingerprint(),
        "installation": rows,
        "statut": "PASS" if good else "FAIL",
    }
    text = json.dumps(data, ensure_ascii=False, indent=1)
    if args.sortie:
        args.sortie.write_text(text + "\n", encoding="utf-8", newline="\n")
    print(text)
    return int(not good)


if __name__ == "__main__":
    sys.exit(main())
