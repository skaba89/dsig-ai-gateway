"""Install repository-scoped DSIG assistant files, with per-worktree backups."""

import argparse
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path

BASE = Path(__file__).resolve().parent
CLIENTS = (".agents", ".claude")
ADAPTERS = {"AGENTS.md", "CLAUDE.md", ".cursor/rules/dsig.mdc"}


def safe_path(root, key):
    if key not in ADAPTERS and not re.fullmatch(
        r"\.(agents|claude)/skills/dsig-[a-z0-9-]+/SKILL\.md", key
    ):
        raise ValueError(f"Chemin interdit {key}")
    path = root
    for part in key.split("/"):
        path /= part
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 1024:
            raise ValueError(f"Lien interdit {path}")
    return path


def sources(base, adapters=True):
    catalog = json.loads((base / "catalog.json").read_text("utf8"))
    data = {}
    if not catalog or not isinstance(catalog, dict):
        raise ValueError("Catalogue invalide")
    for slug, body in catalog.items():
        if not re.fullmatch("dsig-[a-z0-9-]+", slug) or not isinstance(body, str):
            raise ValueError("Skill invalide")
        for client in CLIENTS:
            data[f"{client}/skills/{slug}/SKILL.md"] = body
    for name in ADAPTERS if adapters else ():
        data[name] = safe_path(base / "adapters", name).read_text("utf8")
    return data


def apply(root, state, action, preview=False, base=BASE, adapters=True):
    saved = json.loads(state.read_text("utf8")) if state.exists() else {"current": {}}
    current = saved["current"]
    if action == "rollback":
        if "previous" not in saved:
            raise ValueError("Aucune sauvegarde")
        target = saved["previous"]
    elif action == "uninstall":
        target = {}
    else:
        target = sources(base, adapters)
        for key in sorted(ADAPTERS & target.keys() - current.keys()):
            if os.path.lexists(root / key):  # consignes d'un autre agent ou de l'équipe : jamais touchées
                del target[key]
                print("= conservé", key, "(consignes existantes, rien n'y est ajouté)")
    changes = []
    for key in sorted(current.keys() | target.keys()):
        path = safe_path(root, key)
        if key in current:
            if not path.is_file() or path.read_bytes() != current[key].encode():
                raise ValueError(f"Modification locale protégée {key}")
        elif path.exists():
            raise ValueError(f"Fichier tiers protégé {key}")
        if current.get(key) != target.get(key):
            changes.append(key)
            print("+" if key in target else "-", key)
    if preview or not changes:
        return len(changes)

    def write(key, data):
        path = safe_path(root, key)
        path.parent.mkdir(parents=True, exist_ok=True)
        stream = path.open("xb")
        try:
            with stream:
                stream.write(data.encode())
        except BaseException:
            path.unlink()
            raise

    undo = []
    try:
        for key in changes:
            if key in current:
                safe_path(root, key).unlink()
                undo.append((key, current[key]))
            if key in target:
                write(key, target[key])
                undo.append((key, None))
        with tempfile.NamedTemporaryFile("w", dir=state.parent, delete=False) as tmp:
            json.dump({"current": target, "previous": current}, tmp)
        os.replace(tmp.name, state)
    except BaseException:
        for key, body in reversed(undo):
            if body is None:
                safe_path(root, key).unlink()
            else:
                write(key, body)
        raise
    return len(changes)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["install", "update", "uninstall", "doctor"])
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--audit", action="store_true")
    parser.add_argument("--rollback", action="store_true")
    parser.add_argument("--target", type=Path, help="autre dépôt Git : skills seules, sans consignes Gateway")
    args = parser.parse_args()
    root = args.target.resolve() if args.target else BASE.parent
    same = root == BASE.parent
    if not (root / ".git").exists():
        parser.error("Worktree Git requis")
    git = shutil.which("git")
    if not git:
        parser.error("Git introuvable")
    gitdir = subprocess.check_output(  # noqa: S603
        [git, "rev-parse", "--absolute-git-dir"], cwd=root, text=True
    ).strip()
    state = Path(gitdir) / "dsig-dev-install.json"
    if args.action == "doctor" or args.audit:
        for tool in ("git", "rg", "claude", "codex", "cursor"):
            print(tool, shutil.which(tool) or "absent")
    preview = args.dry_run or args.audit or args.action == "doctor"
    try:
        count = apply(root, state, "rollback" if args.rollback else args.action, preview,
                      adapters=same)
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))
    print("Changements prévus" if preview else "Changements appliqués", count)


if __name__ == "__main__":
    main()
