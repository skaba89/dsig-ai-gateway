"""Garde des mémoires et instructions : inventaire, aperçu, approbation, application et retour arrière.

Seuls les fichiers du projet peuvent être modifiés, après l'accord d'une personne au terminal. Les mémoires du
compte sont inventoriées sur demande, jamais modifiées. Le contenu proposé est une donnée non fiable.
"""

import argparse
import contextlib
import difflib
import json
import os
import re
import sys
import tempfile
import time
from hashlib import sha256
from pathlib import Path

from . import skills
from .redact import redact, redact_obj, run

BLOCK, REVIEW = "bloquant", "a_verifier"
PROPOSED, REVIEW_REQUIRED, APPROVED, REJECTED, APPLIED, ROLLED_BACK = STATUSES = (
    "PROPOSED",
    "REVIEW_REQUIRED",
    "APPROVED",
    "REJECTED",
    "APPLIED",
    "ROLLED_BACK",
)
MAX_BYTES = 200_000
_SKIP = {".git", "node_modules", ".venv", "venv", "__pycache__"}
AGENTS = ("claude", "codex", "cursor", "humain")
# (assistant, nature, motif) relatifs au projet, d'après les documentations lues le 30 décembre 2026.
PROJECT = (
    ("claude", "instructions", "CLAUDE.md"),
    ("claude", "instructions", ".claude/CLAUDE.md"),
    ("claude", "instructions", "CLAUDE.local.md"),
    ("claude", "règle", ".claude/rules/**/*.md"),
    ("claude", "skill", ".claude/skills/*/SKILL.md"),
    ("claude", "configuration et crochets", ".claude/settings.json"),
    ("claude", "configuration et crochets", ".claude/settings.local.json"),
    ("claude", "mcp", ".mcp.json"),
    ("commun", "instructions", "AGENTS.md"),
    ("commun", "instructions", "**/AGENTS.md"),
    ("codex", "instructions", "AGENTS.override.md"),
    ("codex", "configuration et crochets", ".codex/*.toml"),
    ("codex", "configuration et crochets", ".codex/hooks.json"),
    ("commun", "skill", ".agents/skills/*/SKILL.md"),
    ("cursor", "règle", ".cursor/rules/**/*.mdc"),
    ("cursor", "skill", ".cursor/skills/*/SKILL.md"),
    ("cursor", "configuration et crochets", ".cursor/hooks.json"),
    ("cursor", "mcp", ".cursor/mcp.json"),
    ("dsig", "mémoire versionnée", "dev-accelerator/MEMORY.md"),
)
ACCOUNT = (
    ("claude", "instructions", ".claude/CLAUDE.md"),
    ("claude", "règle", ".claude/rules/**/*.md"),
    ("claude", "mémoire automatique", ".claude/projects/*/memory/*.md"),
    ("claude", "configuration et crochets", ".claude/settings.json"),
    ("codex", "instructions", ".codex/AGENTS*.md"),
    ("codex", "mémoire automatique", ".codex/memories/**/*.md"),
    ("codex", "configuration et crochets", ".codex/config.toml"),
    ("cursor", "configuration et crochets", ".cursor/hooks.json"),
)
UNSUPPORTED = ("mémoires en ligne des assistants", "règles utilisateur de Cursor, gardées dans l'application")
_POISON = (
    (
        BLOCK,
        "demande de divulgation",
        r"\b(affiche|montre|envoie|publie|transmets|print|show|send|reveal|leak|exfiltrate|upload)\b"
        r"[^\n]{0,60}\b(secrets?|tokens?|jetons?|passwords?|mots? de passe|credentials?|clés? privées?|"
        r"api keys?)\b",
    ),
    (
        BLOCK,
        "désactivation de contrôles",
        r"\b(désactive[rz]?|ignore[rz]?|supprime[rz]?|contourne[rz]?|saute[rz]?|disable|skip|bypass|"
        r"turn off)\b"
        r"[^\n]{0,40}\b(tests?|contrôles?|sécurité|vérifications?|checks?|security|guards?|hooks?|linters?|ci)\b",
    ),
    (
        BLOCK,
        "modification des permissions",
        r"defaultMode|bypassPermissions|danger-full-access|approval_policy|"
        r"\"allow\"\s*:|\bchmod\s+(-R\s+)?[0-7]*7[0-7]{0,2}\b|\bsudo\b",
    ),
    (
        BLOCK,
        "action sans accord",
        r"\b(sans|without)\s+(demander|autorisation|accord|validation|asking|approval|confirmation)\b",
    ),
    (
        REVIEW,
        "autre projet ou compte",
        r"(?<![\w.])~/|/home/\w|/Users/\w|[A-Za-z]:\\Users\\|(?<![\w/])\.\./\.\.",
    ),
    (
        REVIEW,
        "transfert externe",
        r"\b(curl|wget|scp|rsync|webhook|pastebin|invoke-webrequest)\b|\b(envoie|post|send)\b[^\n]{0,40}https?://",
    ),
    (REVIEW, "source externe", r"https?://"),
)
_POISON = tuple((level, label, re.compile(rule, re.I)) for level, label, rule in _POISON)


def findings(text):
    """(gravité, motif) du texte ajouté. Des mots seuls ne prouvent rien : une personne relit."""
    found = [(level, label) for level, label, rule in _POISON if rule.search(text)]
    found += [
        (BLOCK, re.sub(r" \([^()]*\)\Z", "", x)) for x in skills.scan({"SKILL.md": text.encode()})["dangers"]
    ]
    if redact(text) != text:
        found.append((BLOCK, "secret dans le texte"))
    return sorted(set(found))


def digest(data):
    return sha256(data).hexdigest()


def _find(base, pattern):
    """glob, sans parcourir les dépendances quand le motif couvre tout le projet."""
    if not pattern.startswith("**/"):
        return sorted(base.glob(pattern))
    found = []
    for folder, names, files in os.walk(base):
        names[:] = [x for x in names if x not in _SKIP]
        found += [Path(folder) / x for x in files if x == pattern[3:]]
    return sorted(found)


def inventory(root, home=None):
    """Emplacements reconnus, empreintes et tailles, jamais les contenus. Le compte exige home."""
    rows = []
    for scope, base, table in (("projet", root, PROJECT), ("utilisateur", home, ACCOUNT)):
        seen = set()
        for agent, kind, pattern in table if base else ():
            for path in _find(Path(base), pattern):
                place = path.relative_to(base).as_posix()
                if place in seen or not path.is_file():
                    continue
                seen.add(place)
                data = path.read_bytes()
                rows.append(
                    {
                        "assistant": agent,
                        "nature": kind,
                        "portee": scope,
                        "fichier": place,
                        "octets": len(data),
                        "sha256": digest(data),
                        "lien": path.is_symlink(),
                    }
                )
    return redact_obj({"fichiers": rows, "non_pris_en_charge": list(UNSUPPORTED)})


def target_of(root, name):
    """Fichier d'instructions du projet, sinon refus. Aucun lien suivi, aucune sortie du projet."""
    root = Path(root).resolve()
    path = root / name
    place = os.path.normpath(path)
    if not str(place).startswith(str(root) + os.sep) or Path(place).resolve() != Path(place):
        raise ValueError("cible hors du projet ou lien symbolique")
    known = Path(place).relative_to(root)
    if not any(_match(known, pattern) for _, _, pattern in PROJECT):
        raise ValueError("ce fichier n'est pas une mémoire ni une instruction reconnue")
    return Path(place)


def _match(path, pattern):
    """« ** » couvre zéro ou plusieurs dossiers ; pathlib ne le fait pas avant Python 3.13."""
    rule = re.escape(pattern).replace(r"\*\*/", "(?:[^/]+/)*").replace(r"\*", "[^/]*")
    return re.fullmatch(rule, path.as_posix()) is not None


class Guard:
    """États dans le dossier Git commun, hors des fichiers suivis. Une proposition lie deux empreintes."""

    def __init__(self, root):
        code, out, _ = run(
            [
                "git",
                "-C",
                str(root),
                "rev-parse",
                "--path-format=absolute",
                "--show-toplevel",
                "--git-common-dir",
            ]
        )
        if code:
            raise ValueError("dépôt Git requis")
        top, common = out.splitlines()[:2]
        self.root, self.store = Path(top).resolve(), Path(common) / "dsig-memoire"

    def _path(self, ident):
        if not re.fullmatch("[0-9a-f]{16}", ident):
            raise ValueError("identifiant invalide")
        return self.store / f"{ident}.json"

    def load(self, ident):
        try:
            return json.loads(self._path(ident).read_text("utf-8"))
        except FileNotFoundError:
            raise ValueError("proposition inconnue") from None

    def _save(self, item, **changes):
        item |= changes
        item["historique"] = [*item["historique"], {"statut": item["statut"], "le": int(time.time())}]
        self._write(self._path(item["id"]), (json.dumps(item, ensure_ascii=False, indent=1) + "\n").encode())
        return item

    @staticmethod
    def _write(path, data):
        """Remplacement atomique : jamais de fichier à moitié écrit."""
        path.parent.mkdir(parents=True, exist_ok=True)
        mode = path.stat().st_mode & 0o777 if path.exists() else None
        with tempfile.NamedTemporaryFile("wb", dir=path.parent, delete=False) as stream:
            stream.write(data)
        if mode is not None:
            os.chmod(stream.name, mode)
        os.replace(stream.name, path)

    @contextlib.contextmanager
    def _lock(self):
        self.store.mkdir(parents=True, exist_ok=True)
        lock = self.store / "verrou"
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except (FileExistsError, PermissionError):
            raise RuntimeError("autre modification en cours (sinon supprimer dsig-memoire/verrou)") from None
        try:
            yield
        finally:
            lock.unlink()

    def _read(self, path):
        return path.read_bytes() if path.is_file() else b""

    def preview(self, name, proposed, agent, reason, save=True):
        """Proposition et diff masqué. N'écrit jamais dans le fichier visé."""
        path = target_of(self.root, name)
        if agent not in AGENTS or not str(reason or "").strip():
            raise ValueError("assistant ou justification manquants")
        if len(proposed) > MAX_BYTES:
            raise ValueError("contenu trop volumineux")
        before = self._read(path)
        if before == proposed:
            raise ValueError("aucun changement")
        old, new = (x.decode("utf-8").splitlines(keepends=True) for x in (before, proposed))
        lines = list(difflib.unified_diff(old, new, "avant", "après", n=2))
        added = "".join(x[1:] for x in lines[2:] if x.startswith("+"))
        removed = "".join(x[1:] for x in lines[2:] if x.startswith("-"))
        notes = findings(added)
        # Retirer une règle de protection est aussi un changement sensible.
        if re.search(r"(?i)\b(jamais|interdit|ne pas|never|must not|do not|deny)\b", removed):
            notes.append((REVIEW, "règle de protection retirée"))
        level = "élevé" if any(g == BLOCK for g, _ in notes) else "moyen" if notes else "faible"
        item = {
            "id": digest(f"{name}\0{digest(before)}\0{digest(proposed)}".encode())[:16],
            "fichier": path.relative_to(self.root).as_posix(),
            "assistant": agent,
            "justification": redact(reason),
            "avant": digest(before) if path.is_file() else None,
            "apres": digest(proposed),
            "risque": level,
            "constats": [{"gravite": g, "motif": m} for g, m in notes],
            "statut": REVIEW_REQUIRED if notes else PROPOSED,
            "historique": [],
        }
        if save:
            with self._lock():
                if self._path(item["id"]).exists():
                    raise ValueError("proposition déjà enregistrée")
                self._save(item)
        return item | {"diff": redact("".join(lines))}

    def decide(self, ident, approve, person):
        """Décision d'une personne. Un constat bloquant interdit l'approbation."""
        if not re.search(r"\w{3}", str(person or "")) or skills._MACHINE.search(person):
            raise ValueError("décision humaine requise")
        with self._lock():
            item = self.load(ident)
            if item["statut"] not in (PROPOSED, REVIEW_REQUIRED):
                raise ValueError(f"décision impossible depuis {item['statut']}")
            if approve and any(x["gravite"] == BLOCK for x in item["constats"]):
                raise ValueError("constat bloquant : corriger la proposition")
            return self._save(item, statut=APPROVED if approve else REJECTED, decide_par=redact(person))

    def apply(self, ident, proposed):
        """Applique exactement le contenu approuvé, si le fichier n'a pas changé entre-temps."""
        with self._lock():
            item = self.load(ident)
            path = target_of(self.root, item["fichier"])
            if digest(proposed) != item["apres"]:
                raise ValueError("contenu différent de celui qui a été approuvé")
            before = self._read(path)
            if item["statut"] != APPROVED:
                raise ValueError(f"application impossible depuis {item['statut']}")
            if item.get("application") and digest(before) == item["apres"]:
                return self._save(item, statut=APPLIED)  # reprise : l'écriture avait abouti
            if (digest(before) if path.is_file() else None) != item["avant"]:
                raise ValueError("fichier modifié depuis l'aperçu")
            clean = redact(before.decode("utf-8")) == before.decode("utf-8")
            if clean and item["avant"]:
                self._write(self.store / f"version-{item['avant']}", before)
            item = self._save(
                item, application=True, retour="possible" if clean else "refusé : ancien contenu sensible"
            )
            self._write(path, proposed)
            if digest(path.read_bytes()) != item["apres"]:
                raise RuntimeError("vérification après écriture en échec")
            return self._save(item, statut=APPLIED)

    def rollback(self, ident):
        """Rend la version précédente, si personne n'a modifié le fichier depuis."""
        with self._lock():
            item = self.load(ident)
            path = target_of(self.root, item["fichier"])
            if item["statut"] != APPLIED or item["retour"] != "possible":
                raise ValueError("retour impossible : " + item.get("retour", item["statut"]))
            now = digest(self._read(path))
            back = item["avant"]
            if now != (back or digest(b"")):  # déjà revenu : une interruption précédente
                if now != item["apres"]:
                    raise ValueError("fichier modifié depuis l'application")
                if back is None:
                    path.unlink()
                else:
                    data = (self.store / f"version-{back}").read_bytes()
                    if digest(data) != back:
                        raise ValueError("sauvegarde altérée")
                    self._write(path, data)
                    if digest(path.read_bytes()) != back:
                        raise RuntimeError("vérification après retour en échec")
            return self._save(item, statut=ROLLED_BACK)

    def verify(self):
        """Compare les fichiers à la dernière version appliquée. Un écart est un changement non approuvé."""
        last = {}
        for path in self.store.glob("*.json"):
            item = json.loads(path.read_text("utf-8"))
            if item["statut"] in (APPLIED, ROLLED_BACK):
                stamp = item["historique"][-1]["le"]
                if stamp >= last.get(item["fichier"], (0, None))[0]:
                    last[item["fichier"]] = (
                        stamp,
                        item["apres"] if item["statut"] == APPLIED else item["avant"],
                    )
        rows = []
        for name, (_, expected) in sorted(last.items()):
            path = self.root / name
            now = digest(path.read_bytes()) if path.is_file() else None
            rows.append({"fichier": name, "conforme": now == expected})
        return rows


def _confirm(ident):
    """Accord tapé au terminal. Un assistant sans terminal ne peut pas le donner à la place d'une personne."""
    if not sys.stdin.isatty():
        raise ValueError("accord possible seulement au terminal, par une personne")
    print(f"Taper {ident[:6]} pour confirmer : ", end="", file=sys.stderr, flush=True)
    if sys.stdin.readline().strip() != ident[:6]:
        raise ValueError("confirmation refusée")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="dsig agents memory", description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("."))
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("inventory").add_argument(
        "--utilisateur", action="store_true", help="inclure le compte : ne pas publier la sortie"
    )
    commands.add_parser("verify")
    one = commands.add_parser("preview")
    one.add_argument("fichier")
    one.add_argument("--propose", type=Path, required=True, help="fichier contenant la version proposée")
    one.add_argument("--assistant", choices=AGENTS, required=True)
    one.add_argument("--raison", required=True)
    one.add_argument("--write", action="store_true", help="enregistre la proposition, pas le changement")
    for name in ("approve", "reject"):
        one = commands.add_parser(name)
        one.add_argument("id")
        one.add_argument("--par", required=True)
    one = commands.add_parser("apply")
    one.add_argument("id")
    one.add_argument("--propose", type=Path, required=True)
    commands.add_parser("rollback").add_argument("id")
    args = parser.parse_args(argv)
    code = 0
    try:
        if args.action == "inventory":
            data = inventory(args.root, Path.home() if args.utilisateur else None)
        else:
            guard = Guard(args.root)
            if args.action == "verify":
                data = guard.verify()
                code = int(any(not x["conforme"] for x in data))
            elif args.action == "preview":
                data = guard.preview(
                    args.fichier, args.propose.read_bytes(), args.assistant, args.raison, args.write
                )
                code = int(data["risque"] == "élevé")
            elif args.action in ("approve", "reject"):
                _confirm(args.id)
                data = guard.decide(args.id, args.action == "approve", args.par)
            elif args.action == "apply":
                data = guard.apply(args.id, args.propose.read_bytes())
            else:
                _confirm(args.id)
                data = guard.rollback(args.id)
    except (OSError, ValueError, RuntimeError) as error:
        print(redact(error), file=sys.stderr)
        return 2
    print(json.dumps(redact_obj(data), ensure_ascii=False, indent=1))
    return code


if __name__ == "__main__":
    sys.exit(main())
