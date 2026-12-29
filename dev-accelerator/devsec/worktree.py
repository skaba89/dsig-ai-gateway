"""Garde des worktrees : propriété, recouvrements, liens, contrôle avant nettoyage. Ne supprime rien."""

import argparse
import contextlib
import json
import os
import re
import stat
import sys
import time
from hashlib import sha256
from pathlib import Path

from .redact import redact, redact_obj, run

BLOCK, REVIEW = "bloquant", "a_verifier"
_AGENT = re.compile(r"[a-z][a-z0-9._-]{1,40}\Z")
_PENDING = (
    "MERGE_HEAD",
    "CHERRY_PICK_HEAD",
    "REVERT_HEAD",
    "BISECT_LOG",
    "rebase-merge",
    "rebase-apply",
    "index.lock",
)


def _git(root, *args):
    """Lecture seule : ne rafraîchit pas l'index d'un autre agent."""
    code, out, err = run(["git", "--no-optional-locks", "-C", str(root), *args])
    if code:
        raise RuntimeError(err.strip()[-300:] or f"git {args[0]} : code {code}")
    return out


def _names(root, *args):
    return [x for x in _git(root, *args).split("\0") if x]


def _path(root, option):
    return Path(_git(root, "rev-parse", "--path-format=absolute", option).strip())


def worktrees(root):
    """Worktrees déclarés par Git, le principal en premier."""
    rows = []
    for block in _git(root, "worktree", "list", "--porcelain", "-z").split("\0\0"):
        lines = [x.partition(" ") for x in block.split("\0") if x]
        if lines:
            data = {key: value for key, _, value in lines}
            rows.append(
                {
                    "chemin": Path(data["worktree"]),
                    "branche": data.get("branch", "").removeprefix("refs/heads/"),
                    "verrouille": "locked" in data,
                    "absent": "prunable" in data,
                    "nu": "bare" in data,
                    "principal": not rows,
                }
            )
    return rows


def _store(root):
    return _path(root, "--git-common-dir") / "dsig-claims"


def _file(root, kind, path):
    key = os.path.normcase(os.path.realpath(path))
    return _store(root) / f"{kind}-{sha256(key.encode('utf-8', 'surrogatepass')).hexdigest()[:32]}.json"


def _create(target, data):
    """Création exclusive : un seul agent gagne, même en cas de course."""
    target.parent.mkdir(exist_ok=True)
    try:
        handle = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except (FileExistsError, PermissionError):  # Windows : fichier en cours de suppression
        return False
    with os.fdopen(handle, "w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False)
    return True


def _read(target):
    """Contenu, None s'il n'existe pas, {} s'il est illisible : illisible vaut « appartient à un autre »."""
    try:
        data = json.loads(target.read_text("utf-8"))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return {}


def _known(root, path):
    real = os.path.realpath(path)
    return next((x for x in worktrees(root) if os.path.realpath(x["chemin"]) == real), None)


def claim(root, path, agent, lot=""):
    """Réserve un worktree connu pour un agent. Réserver deux fois pour soi est sans effet."""
    if not _AGENT.match(agent):
        raise ValueError("nom d'agent invalide")
    if not _known(root, path):
        raise ValueError("worktree inconnu de ce dépôt")
    target = _file(root, "worktree", path)
    if not _create(target, {"agent": agent, "lot": redact(lot), "depuis": int(time.time())}):
        owner = _read(target) or {}
        if owner.get("agent") != agent:
            raise PermissionError(f"worktree déjà réservé par {owner.get('agent') or 'un agent inconnu'}")


def release(root, path, agent):
    target = _file(root, "worktree", path)
    owner = _read(target)
    if owner is None:
        return
    if owner.get("agent") != agent:
        raise PermissionError("réservation d'un autre agent conservée")
    target.unlink()


@contextlib.contextmanager
def write_lock(root, path, agent):
    """Exclusion d'écriture sur un fichier. Un verrou abandonné est signalé, jamais cassé."""
    target = _file(root, "ecriture", path)
    if not _create(target, {"agent": agent, "depuis": int(time.time())}):
        owner = _read(target) or {}
        age = int(time.time()) - owner["depuis"] if owner.get("depuis") else "?"
        raise PermissionError(
            f"écriture en cours par {owner.get('agent') or 'un agent inconnu'} depuis {age} s"
        )
    try:
        yield
    finally:
        target.unlink()


def is_junction(info):
    """Jonction ou point de montage Windows, que Python ne voit pas comme un lien symbolique."""
    return getattr(info, "st_reparse_tag", 0) == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)


def links(path):
    """(type, chemin relatif, sort_du_worktree) pour chaque lien, jonction ou montage. Aucun n'est suivi."""
    base, stack = Path(path), [Path(path)]
    real = Path(os.path.realpath(base))
    while stack:
        with os.scandir(stack.pop()) as entries:
            for entry in entries:
                info, item = entry.stat(follow_symlinks=False), Path(entry.path)
                kind = "lien" if entry.is_symlink() else "jonction" if is_junction(info) else None
                if not kind and stat.S_ISDIR(info.st_mode):
                    if os.path.ismount(item):
                        yield "montage", item.relative_to(base).as_posix(), True
                    elif entry.name != ".git":
                        stack.append(item)
                elif kind:
                    outside = not Path(os.path.realpath(item)).is_relative_to(real)
                    yield kind, item.relative_to(base).as_posix(), outside


def changed(path, base=None):
    """Fichiers modifiés, non suivis et, avec base, enregistrés depuis la divergence."""
    names = set(_names(path, "ls-files", "-z", "--others", "--exclude-standard"))
    names.update(_names(path, "diff", "--no-ext-diff", "--no-renames", "--name-only", "-z", "HEAD"))
    if base:
        names.update(
            _names(path, "diff", "--no-ext-diff", "--no-renames", "--name-only", "-z", f"{base}...HEAD")
        )
    return names


def overlaps(root, base=None):
    """Fichiers touchés dans plusieurs worktrees, casse ignorée. Un worktree illisible est rapporté."""
    seen, unreadable = {}, []
    for item in worktrees(root):
        if item["nu"]:
            continue
        label = item["branche"] or item["chemin"].name
        try:
            for name in changed(item["chemin"], base):
                seen.setdefault(name.casefold(), {}).setdefault(name, []).append(label)
        except (OSError, RuntimeError):
            unreadable.append(label)
    shared = [
        {"fichier": min(x), "worktrees": sorted({w for y in x.values() for w in y})} for x in seen.values()
    ]
    return {
        "partages": sorted((x for x in shared if len(x["worktrees"]) > 1), key=lambda x: x["fichier"]),
        "illisibles": unreadable,
    }


def _busy(path):
    """Processus dont le dossier courant est dans le worktree, ou None si le système ne le dit pas."""
    if not Path("/proc/self/cwd").exists():
        return None
    real, count = os.path.realpath(path), 0
    for item in Path("/proc").glob("[0-9]*/cwd"):
        with contextlib.suppress(OSError):
            place = os.readlink(item)
            count += place == real or place.startswith(real + os.sep)
    return count


def cleanup_check(root, path, agent):
    """(gravité, motif) avant un nettoyage décidé par un humain. Aucune suppression, aucune option forcée."""
    item = _known(root, path)
    if not item:
        yield BLOCK, "worktree inconnu de ce dépôt"
        return
    if item["principal"]:
        yield BLOCK, "worktree principal"
    owner = _read(_file(root, "worktree", path))
    if owner is None:
        yield BLOCK, "aucun propriétaire déclaré"
    elif owner.get("agent") != agent:
        yield BLOCK, f"réservé par {owner.get('agent') or 'un agent inconnu'}"
    if item["verrouille"]:
        yield BLOCK, "verrouillé par git worktree lock"
    if item["absent"] or not Path(path).is_dir():
        yield BLOCK, "dossier absent : disque démonté ou déplacé ?"
        return
    try:
        count = len(changed(path))
        if count:
            yield BLOCK, f"{count} fichier(s) non enregistré(s)"
        hidden = _names(path, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory")
        if hidden:
            yield REVIEW, f"{len(hidden)} élément(s) ignoré(s) par Git, perdus en cas de suppression"
        folder = _path(path, "--git-dir")
        for name in _PENDING:
            if (folder / name).exists():
                yield BLOCK, f"opération Git en cours : {name}"
        if (folder / "modules").exists():
            yield BLOCK, "sous-modules initialisés : leurs commits locaux seraient perdus"
        if (
            not item["branche"]
            and _git(path, "rev-list", "-n1", "HEAD", "--not", "--branches", "--tags", "--remotes").strip()
        ):
            yield BLOCK, "commits détachés, sans branche"
        elif item["branche"] and _git(path, "rev-list", "-n1", "HEAD", "--not", "--remotes").strip():
            yield REVIEW, "commits non publiés, conservés par la branche locale"
    except (OSError, RuntimeError):
        yield BLOCK, "état Git illisible"
    try:
        for kind, name, outside in links(path):
            if outside:
                yield BLOCK, f"{kind} vers l'extérieur : {name}"
    except OSError:
        yield BLOCK, "arborescence illisible"
    busy = _busy(path)
    if busy is None:
        yield REVIEW, "processus actifs non vérifiables sur ce système"
    elif busy:
        yield BLOCK, f"{busy} processus actif(s) dans le dossier"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["list", "overlaps", "claim", "release", "check"])
    parser.add_argument("path", nargs="?", type=Path)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--agent", default="")
    parser.add_argument("--lot", default="")
    parser.add_argument("--base")
    args = parser.parse_args(argv)
    if args.action in ("claim", "release", "check") and not (args.path and args.agent):
        parser.error("chemin et --agent requis")
    code = 0
    try:
        if args.action == "list":
            report = [
                x
                | {
                    "chemin": str(x["chemin"]),
                    "agent": (_read(_file(args.root, "worktree", x["chemin"])) or {}).get("agent"),
                }
                for x in worktrees(args.root)
            ]
        elif args.action == "overlaps":
            report = overlaps(args.root, args.base)
            code = int(bool(report["partages"] or report["illisibles"]))
        elif args.action == "check":
            found = list(cleanup_check(args.root, args.path, args.agent))
            code = int(any(level == BLOCK for level, _ in found))
            report = {
                "nettoyage_possible": not code,
                "suppression_effectuee": False,
                "constats": [{"gravite": level, "motif": reason} for level, reason in found],
            }
        else:
            {
                "claim": lambda: claim(args.root, args.path, args.agent, args.lot),
                "release": lambda: release(args.root, args.path, args.agent),
            }[args.action]()
            report = {"ok": True}
    except (OSError, RuntimeError, ValueError) as error:
        print(redact(error), file=sys.stderr)
        return 2
    print(json.dumps(redact_obj(report), ensure_ascii=False, indent=1))
    return code


if __name__ == "__main__":
    sys.exit(main())
