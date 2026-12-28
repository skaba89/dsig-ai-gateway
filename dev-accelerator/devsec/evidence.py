"""Copie masquée des preuves avant publication. Au moindre doute, rien n'est exporté."""

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

from .redact import redact, redact_git, redact_obj, variants

TEXT = {".json", ".jsonl", ".md", ".txt", ".log", ".xml", ".csv", ".yml", ".yaml", ".sarif", ".tap"}
MAX_BYTES = 5_000_000


class ExportBlocked(Exception):
    """Motif générique : ni contenu, ni valeur."""


def _clean(suffix, data, known):
    """(texte masqué, inchangé par rapport à la source, stable à la seconde passe)."""
    text = data.decode("utf-8-sig")
    if suffix not in (".json", ".sarif", ".jsonl"):
        result = redact_git(text, known)
        return result, result == text, redact_git(result, known) == result
    lines = suffix == ".jsonl"
    before = [json.loads(x) for x in text.splitlines() if x.strip()] if lines else json.loads(text)
    after = redact_obj(before, known)
    result = (
        "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in after)
        if lines
        else json.dumps(after, ensure_ascii=False, indent=1) + "\n"
    )
    return result, after == before, redact_obj(after, known) == after


def sanitize(name, data, known=()):
    """(octets masqués, source déjà propre). Lève ExportBlocked si le contrôle est impossible."""
    suffix = Path(name).suffix.lower()
    if suffix not in TEXT or len(data) > MAX_BYTES:
        raise ExportBlocked("type ou taille non contrôlable")
    try:
        result, same, stable = _clean(suffix, data, known)
    except (ValueError, RecursionError):
        raise ExportBlocked("contenu illisible") from None  # la cause citerait le contenu
    if not stable or any(form in result for secret in known for form in variants(secret)):
        raise ExportBlocked("masquage non vérifié")
    return result.encode(), same


def export(source, target, known=()):
    """Exporte un fichier ou un dossier. Tout ou rien ; la destination ne doit pas exister."""
    source, target = Path(source), Path(target)
    if os.path.lexists(target):
        raise ExportBlocked("destination existante")
    files = (
        sorted(p for p in source.rglob("*") if p.is_symlink() or not p.is_dir())
        if source.is_dir()
        else [source]
    )
    base = source if source.is_dir() else source.parent
    if not files:
        raise ExportBlocked("aucune preuve")
    target.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".preuves-", dir=target.parent))
    try:
        index = {}
        for path in files:
            if path.is_symlink() or not path.is_file():
                raise ExportBlocked("lien ou fichier spécial")
            name = path.relative_to(base).as_posix()
            if redact(name, known) != name:
                raise ExportBlocked("nom de fichier sensible")
            clean, _ = sanitize(name, path.read_bytes(), known)
            out = stage / name
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(clean)
            index[name] = hashlib.sha256(clean).hexdigest()
        os.replace(stage, target)
    except OSError:
        raise ExportBlocked("lecture ou écriture impossible") from None
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return index


def verify(folder, known=()):
    """Noms des fichiers illisibles ou contenant encore un motif sensible, sans le citer."""
    bad = []
    for path in sorted(p for p in Path(folder).rglob("*") if p.is_file()):
        try:
            same = sanitize(path.name, path.read_bytes(), known)[1]
        except (ExportBlocked, OSError):
            same = False
        if not same:
            bad.append(redact(path.relative_to(folder).as_posix()))
    return bad


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    one = commands.add_parser("export")
    one.add_argument("source", type=Path)
    one.add_argument("target", type=Path)
    commands.add_parser("verify").add_argument("folder", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.action == "export":
            print(json.dumps(export(args.source, args.target), indent=1))
            return 0
        bad = verify(args.folder)
        print(json.dumps({"non_conformes": bad}, ensure_ascii=False))
        return int(bool(bad))
    except ExportBlocked as error:
        print(f"EXPORT BLOQUÉ : {error}. Qualification en échec.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
