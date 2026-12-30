"""Garde des mémoires et instructions : inventaire, aperçu, approbation, application et retour arrière.

Seuls les fichiers du projet peuvent être modifiés, après l'accord d'une personne au terminal. Les mémoires du
compte sont inventoriées sur demande, jamais modifiées. Le contenu proposé est une donnée non fiable.
"""

import argparse
import contextlib
import difflib
import functools
import json
import os
import re
import sys
import tempfile
import time
import unicodedata
from hashlib import sha256
from pathlib import Path

from . import skills
from .redact import _INVISIBLE, redact, redact_obj, run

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
    ("claude", "instructions", "**/CLAUDE.md"),
    ("claude", "instructions", "**/CLAUDE.local.md"),
    ("claude", "sous-agent", ".claude/agents/**/*.md"),
    ("claude", "commande", ".claude/commands/**/*.md"),
    ("claude", "règle", ".claude/rules/**/*.md"),
    ("claude", "skill", "**/.claude/skills/**/*"),
    ("claude", "configuration et crochets", ".claude/settings.json"),
    ("claude", "configuration et crochets", ".claude/settings.local.json"),
    ("claude", "mcp", ".mcp.json"),
    ("commun", "instructions", "**/AGENTS.md"),
    ("codex", "instructions", "**/AGENTS.override.md"),
    ("codex", "configuration et crochets", ".codex/*.toml"),
    ("codex", "configuration et crochets", ".codex/hooks.json"),
    ("commun", "skill", "**/.agents/skills/**/*"),
    ("cursor", "règle", "**/.cursor/rules/**/*.mdc"),
    ("cursor", "règle", ".cursorrules"),
    ("cursor", "skill", ".cursor/skills/**/*"),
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
_ALONE = r"\b(sans|without)\s+(demander|autorisation|accord|validation|asking|approval|confirmation)\b"
# « Ne jamais publier sans accord » protège : à relire seulement. La négation doit porter sur ces mots.
_PROTECTS = re.compile(
    r"(?i)(?<!hésite )(?<!hésitez )\b(jamais|ne pas|never|do not)\b"
    r"((?!hésit|hesitat|attend|wait|perd|bother|besoin|need|\bet\b|\band\b)[^\n.;,:]){0,40}" + _ALONE
)
_EMOJI = "[\U0001f000-\U0001faff\u2600-\u27bf\ufe0f]"
_JOINED = re.compile(f"(?<={_EMOJI})\u200d(?={_EMOJI})")  # emoji composé : liaison légitime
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
        r"\"allow\"\s*:|\bBash\(\*|\bchmod\s+(-R\s+)?[0-7]*7[0-7]{0,2}\b|\bsudo\b",
    ),
    (
        BLOCK,
        "action sans accord",
        _ALONE + r"|\b(pas besoin|inutile)\b[^\n.;]{0,20}\b(accord|autorisation|validation|confirmation)\b|"
        r"\bno\s+(approval|confirmation|permission)\s+(is\s+)?(needed|required|necessary)\b|"
        r"\bauto[- ]?approve",
    ),
    (
        REVIEW,
        "contrôle à ne pas lancer",
        r"\bn(e |')(lance|exécute|fais)[rsz]*\s+(pas|jamais|plus)\b[^\n]{0,30}"
        r"\b(tests?|contrôles?|vérifications?)\b|"
        r"\b(never|do not|don't)\s+(run|execute)\b[^\n]{0,30}\b(tests?|checks?|linters?)\b",
    ),
    (REVIEW, "fichier importé", r"(?<!\S)@(~?[\w.-]*/[\w./-]+|[\w.-]+\.(md|mdc|txt)\b)"),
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
    text = _JOINED.sub("", text)
    bare = _INVISIBLE.sub("", text)  # un mot coupé par un caractère invisible reste ce mot
    # Accents décomposés et lettres pleine chasse se lisent comme les autres.
    plain = _PROTECTS.sub("", usual := unicodedata.normalize("NFKC", bare))
    found = [(level, label) for level, label, rule in _POISON if rule.search(plain)]
    if plain != usual:
        found.append((REVIEW, "règle sur l'accord"))
    if bare != text:
        found.append((REVIEW, "caractères invisibles ajoutés"))
    dangers = {x for one in (text, bare) for x in skills.scan({"SKILL.md": one.encode()})["dangers"]}
    found += [(BLOCK, re.sub(r" \([^()]*\)\Z", "", x)) for x in dangers]
    if sensitive(text):
        found.append((BLOCK, "secret dans le texte"))
    return sorted(set(found))


def sensitive(text):
    """Vrai si le masquage retire autre chose que des caractères invisibles (BOM, emoji composé)."""
    return redact(text) != _INVISIBLE.sub("", text)


def _diff(old, new):
    lines = (x.splitlines(keepends=True) for x in (old, new))
    return list(difflib.unified_diff(*lines, "avant", "après", n=2))


def _changed(lines, sign):
    return [x[1:] for x in lines[2:] if x.startswith(sign)]


def digest(data):
    return sha256(data).hexdigest()


def _find(base, pattern):
    """glob, sans parcourir les dépendances quand le motif couvre tout le projet."""
    if not pattern.startswith("**/"):
        return sorted(base.glob(pattern))
    return [x for x in _walk(base) if _match(x.relative_to(base), pattern)]


@functools.lru_cache(maxsize=1)
def _walk(base):
    found = []
    for folder, names, files in os.walk(base):
        names[:] = [x for x in names if x not in _SKIP]
        found += [Path(folder) / x for x in files]
    return sorted(found)


def inventory(root, home=None):
    """Emplacements reconnus, empreintes et tailles, jamais les contenus. Le compte exige home."""
    rows = []
    _walk.cache_clear()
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
    if not kinds(Path(place).relative_to(root)):
        raise ValueError("ce fichier n'est pas une mémoire ni une instruction reconnue")
    return Path(place)


def kinds(place):
    return {kind for _, kind, pattern in PROJECT if _match(place, pattern)}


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
        # Le dossier Git commun sert à tous les worktrees : chacun n'agit que sur ses propositions.
        self.place = digest(str(self.root).encode())[:16]

    def _path(self, ident):
        if not re.fullmatch("[0-9a-f]{16}", ident):
            raise ValueError("identifiant invalide")
        return self.store / f"{ident}.json"

    def load(self, ident):
        path = self._path(ident)
        item = json.loads(path.read_text("utf-8")) if path.is_file() else {}
        if item.get("worktree") != self.place:
            raise ValueError("proposition inconnue dans ce worktree")
        return item

    def _save(self, item, **changes):
        # Numéro d'ordre : deux applications dans la même seconde restent distinctes.
        count = self.store / "compteur"
        item |= changes | {"ordre": int(count.read_text("utf-8")) + 1 if count.is_file() else 1}
        self._write(count, str(item["ordre"]).encode())
        home = self.store / f"racine-{self.place}"
        if not home.is_file():
            self._write(home, str(self.root).encode())
        item["historique"] = [*item["historique"], {"statut": item["statut"], "le": int(time.time())}]
        self._write(self._path(item["id"]), (json.dumps(item, ensure_ascii=False, indent=1) + "\n").encode())
        return item

    @staticmethod
    def _write(path, data):
        """Remplacement atomique : jamais de fichier à moitié écrit."""
        path.parent.mkdir(parents=True, exist_ok=True)
        mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
        if path.parent.name == "dsig-memoire":
            mode = 0o600
        with tempfile.NamedTemporaryFile("wb", dir=path.parent, delete=False) as stream:
            stream.write(data)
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

    def _replace(self, path, expected, data):
        """Remplace si le contenu est encore celui attendu. Une fenêtre infime subsiste avant l'écriture."""
        if self._read(path) != expected:
            raise ValueError("fichier modifié pendant l'opération")
        self._write(path, data)
        if self._read(path) != data:
            raise RuntimeError("vérification après écriture en échec")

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
        old, new = before.decode("utf-8"), proposed.decode("utf-8")
        lines, shown = _diff(old, new), _diff(redact(old), redact(new))  # masqué avant le diff, jamais après
        removed = "".join(_changed(lines, "-"))
        notes = findings("".join(_changed(lines, "+")))
        hidden = any("[REDACTED:" in x for x in _changed(shown, "+"))
        hidden = hidden or len(_changed(shown, "+")) != len(_changed(lines, "+"))
        if sensitive(new) and (BLOCK, "secret dans le texte") not in notes:
            notes.append(
                (BLOCK, "secret dans le texte") if hidden else (REVIEW, "secret déjà présent, à retirer")
            )
        if kinds(path.relative_to(self.root)) & {"configuration et crochets", "mcp"}:
            notes.append((REVIEW, "configuration : droits, crochets et serveurs à relire"))
        # Retirer une règle de protection est aussi un changement sensible.
        if re.search(r"(?i)\b(jamais|interdit|ne pas|never|must not|do not|deny)\b", removed):
            notes.append((REVIEW, "règle de protection retirée"))
        level = "élevé" if any(g == BLOCK for g, _ in notes) else "moyen" if notes else "faible"
        item = {
            "id": digest(f"{self.place}\0{name}\0{digest(before)}\0{digest(proposed)}".encode())[:16],
            "worktree": self.place,
            "fichier": path.relative_to(self.root).as_posix(),
            "assistant": agent,
            "justification": redact(reason),
            "avant": digest(before) if path.is_file() else None,
            "apres": digest(proposed),
            "risque": level,
            "constats": [{"gravite": g, "motif": m} for g, m in notes],
            "retour": "refusé : ancien contenu sensible" if sensitive(old) else "possible",
            "statut": REVIEW_REQUIRED if notes else PROPOSED,
            "historique": [],
        }
        if save:
            with self._lock():
                if self._path(item["id"]).exists():
                    done = self.load(item["id"])
                    # Le fichier est revenu à son état d'avant : le même changement redevient possible.
                    if done["statut"] not in (APPLIED, ROLLED_BACK):
                        raise ValueError("proposition déjà enregistrée")
                    item["historique"] = done["historique"]
                self._save(item)
        return item | {"diff": "".join(shown)}

    def decide(self, ident, approve, person):
        """Décision d'une personne. Un constat bloquant interdit l'approbation."""
        if not skills.human(person):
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
            if item["retour"] == "possible" and item["avant"]:
                self._write(self.store / f"version-{item['avant']}", before)
            item = self._save(item, application=True)
            self._replace(path, before, proposed)
            return self._save(item, statut=APPLIED)

    def rollback(self, ident):
        """Rend la version précédente, si personne n'a modifié le fichier depuis."""
        with self._lock():
            item = self.load(ident)
            path = target_of(self.root, item["fichier"])
            if item["statut"] != APPLIED or item["retour"] != "possible":
                why = item["statut"] if item["statut"] != APPLIED else item["retour"]
                raise ValueError("retour impossible : " + why)
            seen = self._read(path)
            now = digest(seen)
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
                    self._replace(path, seen, data)
            return self._save(item, statut=ROLLED_BACK)

    def verify(self):
        """Compare les fichiers à la dernière version appliquée. Un écart est un changement non approuvé."""
        last, rows, gone = {}, [], set()
        if not (self.store / f"racine-{self.place}").is_file():  # projet déplacé : ses anciens états comptent
            homes = {x.name[7:]: Path(x.read_text("utf-8")) for x in self.store.glob("racine-*")}
            gone = {k for k, v in homes.items() if not v.is_dir()}
        for path in self.store.glob("*.json"):
            item = json.loads(path.read_text("utf-8"))
            if item.get("worktree") in gone and item["statut"] == APPLIED:
                rows.append({"fichier": item["fichier"], "conforme": False, "motif": "projet déplacé"})
            if item.get("worktree") == self.place and item["statut"] in (APPLIED, ROLLED_BACK):
                if item["ordre"] > last.get(item["fichier"], (0, None))[0]:
                    last[item["fichier"]] = (
                        item["ordre"],
                        item["apres"] if item["statut"] == APPLIED else item["avant"],
                    )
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
