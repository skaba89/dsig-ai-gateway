"""Lecture statique d'une archive locale (wheel ou source), en mémoire, sans extraction ni exécution.

Installer n'est pas une opération passive : une archive source exécute son moteur de construction, et une
ligne « import » d'un fichier .pth s'exécute ensuite à chaque démarrage de Python. L'archive n'est jamais
écrite sur le disque, chaque limite est vérifiée pendant la lecture et non d'après les tailles annoncées.
"""

import argparse
import base64
import csv
import email.parser
import gzip
import hashlib
import io
import json
import re
import stat
import sys
import tarfile
import zipfile
import zlib
from pathlib import Path

from . import configs, import_guard, pydeps, quarantine
from .redact import redact, redact_obj
from .versions import InvalidVersion, in_range

BLOCK, REVIEW = import_guard.BLOCK, import_guard.REVIEW
MAX_ARCHIVE, MAX_TOTAL, MAX_FILE, MAX_FILES = 100 << 20, 200 << 20, 50 << 20, 10_000
MAX_RATIO = 200  # au-delà, et au-dessus de 1 Mo, la décompression est jugée disproportionnée
_NATIVE = re.compile(r"\.(so(\.[\d.]+)?|pyd|dll|dylib|exe)\Z", re.I)
_WHEEL = re.compile(r"(?P<nom>[\w.]+)-(?P<version>[\w.!+]+)(-\d[\w.]*)?-[\w.]+-[\w.]+-[\w.]+\.whl\Z")
_SDIST = re.compile(r"(?P<nom>[\w.-]+)-(?P<version>\d[\w.!+]*)\.(tar\.gz|tgz|zip)\Z")
BACKENDS = set("setuptools wheel hatchling flit-core poetry-core pdm-backend maturin uv-build".split())


class Refused(ValueError):
    """Archive dangereuse ou illisible. Le motif ne cite aucun contenu."""


def _place(name):
    """Chemin relatif sûr, ou refus : absolu, remontée, lecteur Windows, barre inverse, caractère nul."""
    parts = name.rstrip("/").split("/")
    if not name or name.startswith("/") or "\\" in name or "\0" in name or ":" in parts[0]:
        raise Refused("chemin invalide dans l'archive")
    if any(x in ("..", "", ".") for x in parts):
        raise Refused("chemin invalide dans l'archive")
    return "/".join(parts)


class _Counted(io.RawIOBase):
    """Flux décompressé qui s'arrête dès que la limite réelle est franchie."""

    def __init__(self, stream, limit):
        self.stream, self.left = stream, limit

    def readable(self):
        return True

    def read(self, size=-1):
        data = self.stream.read(min(size if size and size > 0 else 1 << 16, 1 << 20))
        self.left -= len(data)
        if self.left < 0:
            raise Refused("décompression disproportionnée")
        return data


def _zip(path, limit):
    with zipfile.ZipFile(path) as archive:
        members = archive.infolist()
        if len(members) > MAX_FILES:
            raise Refused("trop de fichiers")
        for item in members:
            name, mode = _place(item.orig_filename), item.external_attr >> 16
            if stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR):
                raise Refused("lien ou fichier spécial")
            if item.flag_bits & 1:
                raise Refused("archive chiffrée")
            if item.is_dir():
                continue
            with archive.open(item) as stream:
                data = stream.read(min(limit, MAX_FILE) + 1)
            limit -= len(data)
            if limit < 0 or len(data) > MAX_FILE:
                raise Refused("décompression disproportionnée")
            yield name, data


def _tar(path, limit):
    with gzip.open(path) as raw, tarfile.open(fileobj=_Counted(raw, limit), mode="r|") as archive:
        for count, item in enumerate(archive):
            if count >= MAX_FILES:
                raise Refused("trop de fichiers")
            name = _place(item.name)
            if item.isdir():
                continue
            if not item.isreg():
                raise Refused("lien ou fichier spécial")
            if item.size > MAX_FILE:
                raise Refused("fichier trop volumineux")
            yield name, archive.extractfile(item).read()


def read(path):
    """{chemin: octets} d'une archive. Lève Refused, jamais une lecture partielle silencieuse."""
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise Refused("fichier local ordinaire attendu")
    size, name = path.stat().st_size, path.name.lower()
    if size > MAX_ARCHIVE:
        raise Refused("archive trop volumineuse")
    limit = min(MAX_TOTAL, max(1 << 20, size * MAX_RATIO))
    reader = _zip if name.endswith((".whl", ".zip")) else _tar if name.endswith((".tar.gz", ".tgz")) else None
    if not reader:
        raise Refused("format non pris en charge")
    files, folded = {}, set()
    try:
        for place, data in reader(path, limit):
            if place.casefold() in folded:  # le même fichier sous Windows et macOS
                raise Refused("fichier en double")
            folded.add(place.casefold())
            files[place] = data
    except Refused:
        raise
    except (OSError, EOFError, zipfile.BadZipFile, tarfile.TarError, zlib.error, RuntimeError):
        raise Refused("archive corrompue ou illisible") from None
    if not files:
        raise Refused("archive vide")
    return files


def _headers(data):
    """Champs d'un fichier METADATA ou PKG-INFO, lus comme par pip : lignes repliées comprises."""
    fields = {}
    for key, value in email.parser.HeaderParser().parsestr(data.decode("utf-8", "replace")).items():
        fields.setdefault(key.lower(), []).append(" ".join(str(value).split()))
    return fields


def _record(files, folder):
    """Écarts entre RECORD et le contenu réel."""
    listed = {}
    for row in csv.reader(io.StringIO(files.get(f"{folder}/RECORD", b"").decode("utf-8", "replace"))):
        if len(row) == 3:
            listed[row[0]] = row[1]
    signed = {f"{folder}/{x}" for x in ("RECORD", "RECORD.jws", "RECORD.p7s")}
    for name, data in files.items():
        if name in signed:
            continue
        kind, _, mark = listed.get(name, "").partition("=")
        if kind not in ("sha256", "sha384", "sha512"):
            yield f"absent de RECORD ou sans empreinte : {name}"
        elif base64.urlsafe_b64encode(hashlib.new(kind, data).digest()).rstrip(b"=").decode() != mark:
            yield f"empreinte différente de RECORD : {name}"
    for name in sorted(listed.keys() - files.keys()):
        yield f"annoncé par RECORD mais absent : {name}"


def _refusals(items, registry):
    """Dépendances déclarées que la quarantaine refuse."""
    for text in items:
        try:
            row = pydeps.requirement(text)
        except ValueError:
            yield REVIEW, f"dépendance illisible : {text[:60]}"
            continue
        if not row["nom"] or row["origine"] != "registre":
            yield REVIEW, f"dépendance hors du registre public : {text[:60]}"
            continue
        status, reason, _ = quarantine.decide(registry, "pypi", row["nom"], row["version"])
        if status in quarantine.REFUSED:
            yield BLOCK, f"dépendance refusée : {row['nom']} ({reason})"


def _wheel(files, registry, seen):
    folders = {x.split("/")[0] for x in files if re.match(r"[^/]+\.dist-info/", x)}
    if len(folders) != 1:
        yield BLOCK, "un seul dossier dist-info attendu"
        return
    folder = folders.pop()
    meta = _headers(files.get(f"{folder}/METADATA", b""))
    yield from _identity(meta, seen)
    if f"{folder}/WHEEL" not in files:
        yield BLOCK, "fichier WHEEL absent"
    for gap in _record(files, folder):
        yield BLOCK, gap
    yield from _refusals(meta.get("requires-dist", []), registry)
    points = files.get(f"{folder}/entry_points.txt", b"").decode("utf-8", "replace")
    for group, name in re.findall(r"(?m)^\[([^\]]+)\]|^([\w.-]+)\s*=", points):
        yield REVIEW, f"groupe de points d'entrée : {group}" if group else f"point d'entrée : {name}"
    data = f"{folder[: -len('.dist-info')]}.data/"
    for name in sorted({x.split("/")[0] + "/" for x in files if x.split("/")[0].endswith(".data")} - {data}):
        yield BLOCK, f"dossier d'installation inattendu : {name}"  # pip installe tout dossier « .data »
    for name in files:
        if name.startswith(data) and not name.startswith((data + "purelib/", data + "platlib/")):
            yield REVIEW, f"fichier posé hors du dossier du paquet : {name[len(data) :]}"
    flat = {}
    for name, body in files.items():
        place = re.sub(rf"\A{re.escape(data)}(purelib|platlib)/", "", name)
        if place in flat:
            yield BLOCK, f"deux contenus pour le même fichier installé : {place}"
        flat.setdefault(place, body)
    for name, body in flat.items():
        if name.endswith(".pth") and "/" not in name:
            lines = import_guard.pth_lines(body.decode("utf-8-sig", "replace"))
            text = "code exécuté à chaque démarrage de Python" if lines else "chemin d'import ajouté"
            yield BLOCK if lines else REVIEW, f"{text} : {name}"
        if re.match(r"(site|user)customize(\.|/|\Z)", name):
            yield BLOCK, f"personnalisation globale de Python : {name}"
    yield from _compiled(flat)
    yield from _imports({k: v for k, v in flat.items() if k.endswith(".py")})


def _identity(meta, seen):
    """Le nom et la version de l'archive et de ses métadonnées doivent concorder."""
    name, version = (meta.get("name") or [""])[0], (meta.get("version") or [""])[0]
    if not name or not version:
        yield BLOCK, "nom ou version absent des métadonnées"
        return
    if quarantine.normalize("pypi", name) != quarantine.normalize("pypi", seen["nom"]):
        yield BLOCK, "nom différent entre l'archive et ses métadonnées"
    if not _same(version, seen["version"].replace("_", "-")):
        yield BLOCK, "version différente entre l'archive et ses métadonnées"


def _same(one, two):
    """Versions égales au sens de PEP 440 : 1.0 et 1.0.0, 1.0b1 et 1.0.beta1."""
    try:
        return one == two or in_range(one, f"=={two}")
    except InvalidVersion:
        return False


def _compiled(files):
    """Un .pyc s'exécute sans que son code ait été lu. Sans source à côté, il n'a aucune raison d'être là."""
    for name in files:
        if name.endswith((".pyc", ".pyo")):
            folder, _, base = name.rpartition("/")
            source = re.sub(r"(\A|/)__pycache__\Z", "", folder)
            source = f"{source}/{base.split('.')[0]}.py".lstrip("/")
            known = source in files and "__pycache__" in folder
            yield REVIEW if known else BLOCK, f"code compilé, non analysé : {name}"


def _imports(code, packaged=False):
    """Effets à l'import du paquet, puis effets des sous-modules qu'il n'importe pas de lui-même.

    packaged : archive source, dont les essais et les exemples ne sont pas installés.
    """
    names = {x: package for x, _, package in import_guard._module_names(code)}
    parents = {x: [x[:i] for i, y in enumerate(x) if y == "."] for x in names}
    top = [
        x for x in names if not any(names.get(y) for y in parents[x])
    ]  # hors de tout paquet : importable seul
    if packaged:
        top = [x for x in top if names[x] and x.split(".")[0] not in ("tests", "test", "docs", "examples")]
    shown = set()
    for row in import_guard.judge(code, top):
        shown |= set(row["lieux"])
        yield row["gravite"], f"à l'import, {row['effet']} : {', '.join(row['lieux'][:3])}"
    for row in import_guard.judge(code):
        places = [x for x in row["lieux"] if x not in shown]
        if places and row["gravite"] == BLOCK:
            yield REVIEW, f"si un sous-module est importé, {row['effet']} : {', '.join(places[:3])}"


def _sdist(files, registry, seen):
    root = {x.split("/")[0] for x in files}
    if len(root) != 1:
        yield BLOCK, "un seul dossier racine attendu"
        return
    files = {x.split("/", 1)[1]: y for x, y in files.items() if "/" in x}
    meta = _headers(files.get("PKG-INFO", b""))
    yield from _identity(meta, seen)
    yield from _refusals(meta.get("requires-dist", []), registry)
    yield from _compiled(files)
    yield REVIEW, "archive source : construire exécute du code, préférer un wheel"
    build = {}
    if "pyproject.toml" in files:
        try:
            if configs.tomllib is None:
                raise ValueError
            build = configs.tomllib.loads(files["pyproject.toml"].decode("utf-8")).get("build-system") or {}
            if not isinstance(build, dict) or not isinstance(build.get("requires") or [], list):
                build = {}
                raise ValueError
        except ValueError:
            yield BLOCK, "pyproject.toml illisible"
    needs = [str(x) for x in build.get("requires") or []]
    yield from _refusals(needs, registry)
    for text in needs:
        try:
            name = pydeps.requirement(text)["nom"]
        except ValueError:
            continue
        if name not in BACKENDS:
            yield REVIEW, f"dépendance de construction à approuver : {name}"
    if build.get("backend-path"):
        yield REVIEW, "moteur de construction fourni par l'archive"
    code = {k: v for k, v in files.items() if k.endswith(".py")}
    for name in [x for x in ("setup.py",) if x in code]:
        for row in import_guard.judge(code, [name[:-3]]):
            yield row["gravite"], f"à la construction, {row['effet']} : {', '.join(row['lieux'][:3])}"
    code = {re.sub(r"\Asrc/", "", k): v for k, v in code.items() if k != "setup.py"}
    yield from _imports(code, packaged=True)


def inspect(path, registry, expected=None):
    """Rapport : REFUSE si un constat bloque, A_REVOIR sinon s'il en reste, SANS_CONSTAT enfin."""
    path = Path(path)
    seen = _WHEEL.match(path.name) or _SDIST.match(path.name)
    mark, rows = None, []
    try:
        if not seen:
            raise Refused("nom d'archive non conforme")
        files = read(path)
        mark = hashlib.sha256(path.read_bytes()).hexdigest()
        status, reason, _ = quarantine.decide(registry, "pypi", seen["nom"], seen["version"], [mark])
        if status in quarantine.REFUSED:
            rows.append((BLOCK, f"quarantaine {status} : {reason}"))
        if expected and mark != expected.lower():
            rows.append((BLOCK, "empreinte différente de celle attendue"))
        rows += (_wheel if path.name.endswith(".whl") else _sdist)(files, registry, seen)
        rows += [(REVIEW, f"code natif, non analysé : {x}") for x in files if _NATIVE.search(x)]
    except Refused as error:
        rows.append((BLOCK, str(error)))
    except Exception:  # noqa: BLE001 - une archive hostile ne doit pas interrompre le lot
        rows.append((BLOCK, "archive illisible : analyse interrompue"))
    levels = {x for x, _ in rows}
    return redact_obj(
        {
            "archive": path.name,
            "sha256": mark,
            "decision": "REFUSE" if BLOCK in levels else "A_REVOIR" if levels else "SANS_CONSTAT",
            "constats": [{"gravite": x, "motif": y} for x, y in dict.fromkeys(rows)],
            "execute": False,
        }
    )


def main(argv=None):
    parser = argparse.ArgumentParser(prog="dsig packages inspect", description=__doc__)
    parser.add_argument("archive", type=Path, nargs="+")
    parser.add_argument("--sha256", help="empreinte attendue, pour une seule archive")
    parser.add_argument("--registry", type=Path, default=quarantine.REGISTRY)
    args = parser.parse_args(argv)
    if args.sha256 and len(args.archive) > 1:
        parser.error("--sha256 ne vaut que pour une archive")
    try:
        registry = quarantine.trusted(args.registry)
    except (OSError, ValueError) as error:
        print(redact(error), file=sys.stderr)
        return 2
    rows = [inspect(x, registry, args.sha256) for x in args.archive]
    print(json.dumps(rows, ensure_ascii=False, indent=1))
    return int(any(x["decision"] == "REFUSE" for x in rows))


if __name__ == "__main__":
    sys.exit(main())
