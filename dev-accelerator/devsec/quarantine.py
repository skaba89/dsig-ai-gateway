"""Registre de quarantaine : seule source des décisions sur les dépendances refusées ou approuvées.

Complète le registre MCP V4.8, qui décrit les serveurs, et celui des clés V5.0. Un refus connu l'emporte
toujours. La quarantaine est logique : elle empêche une admission, elle ne supprime ni ne déplace rien.
"""

import argparse
import contextlib
import json
import os
import re
import shutil
import sys
import tempfile
from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path

from . import mal
from .redact import redact, redact_obj, run
from .skills import human
from .versions import InvalidVersion, in_range

BASE = Path(__file__).resolve().parents[1]
REGISTRY = BASE / "v51/DEPENDENCY-QUARANTINE-REGISTRY.json"
DISCOVERED, REVIEW, APPROVED = "DISCOVERED", "UNDER_REVIEW", "APPROVED"
SUSPICIOUS, QUARANTINED, BLOCKED = "SUSPICIOUS", "QUARANTINED", "BLOCKED"
REVOKED, EXPIRED = "REVOKED", "EXPIRED"
REFUSED = (BLOCKED, REVOKED, QUARANTINED, SUSPICIOUS)  # du plus fort au plus faible
_HARDER = {REVIEW, SUSPICIOUS, QUARANTINED, BLOCKED}
TRANSITIONS = {
    DISCOVERED: _HARDER,
    REVIEW: {APPROVED, SUSPICIOUS, QUARANTINED, BLOCKED},
    APPROVED: _HARDER | {REVOKED, EXPIRED},
    SUSPICIOUS: {REVIEW, QUARANTINED, BLOCKED},
    QUARANTINED: {REVIEW, BLOCKED},
    BLOCKED: {REVIEW},  # interdit si le paquet est malveillant, sauf retrait de tous les avis
    REVOKED: {REVIEW, BLOCKED},
    EXPIRED: {REVIEW, SUSPICIOUS, QUARANTINED, BLOCKED},
}
RISKS = ("low", "medium", "high", "critical")
ECOSYSTEMS = ("pypi", "npm")
FIELDS = (
    "id ecosysteme nom versions sha256 source editeur motif avis risque malveillant decouvert_le "
    "verifie_le expire_le statut approuve_par preuves projets historique"
).split()


def normalize(ecosystem, name):
    """Nom comparable. PyPI : règle officielle, - _ . et la casse ne distinguent pas deux projets."""
    name = str(name).strip().lower()
    return re.sub(r"[-_.]+", "-", name) if ecosystem == "pypi" else name


def _scheme(ecosystem):
    return "semver" if ecosystem == "npm" else "pep440"


def person(name):
    """Une personne nommée. « dsig », valeur par défaut de la commande, n'en désigne aucune."""
    words = [x for x in re.split(r"[\W_]+", str(name or "")) if x.lower() not in ("dsig", "cli", "ci")]
    return human(name) and human(" ".join(words))


def _day(value):
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def _groups(spec):
    return {re.sub(r"\s", "", x) for x in str(spec).split("||")}


def _entry_errors(item, today):
    name = item["id"]
    known = item["ecosysteme"] in ECOSYSTEMS and item["statut"] in TRANSITIONS
    if not known or item["risque"] not in RISKS:
        yield "écosystème, statut ou risque inconnu"
        return
    if item["nom"] != normalize(item["ecosysteme"], item["nom"]) or not item["nom"]:
        yield "nom non normalisé"
    if name.split("#")[0] != f"{item['ecosysteme']}/{item['nom']}":
        yield "identifiant différent du nom"
    try:
        in_range("1.0.0", item["versions"], _scheme(item["ecosysteme"]))
    except InvalidVersion:
        yield "plage de versions illisible"
    if not all(re.fullmatch("[0-9a-f]{64}", str(x)) for x in item["sha256"]):
        yield "empreinte invalide"
    for field in ("decouvert_le", "verifie_le"):
        if not _day(item[field]) or _day(item[field]) > today + timedelta(days=1):  # fuseaux horaires
            yield f"{field} absent, illisible ou futur"
    if item["expire_le"] is not None and not _day(item["expire_le"]):
        yield "expire_le illisible"
    if not str(item["motif"]).strip() or not item["preuves"]:
        yield "motif ou preuve absent"
    if item["malveillant"] is not False and (item["malveillant"] is not True or not item["avis"]):
        yield "malveillance déclarée sans avis"
    if item["malveillant"] and item["statut"] != BLOCKED:
        yield "paquet malveillant non bloqué"
    if item["statut"] == APPROVED:
        if not person(item["approuve_par"]):
            yield "approbation humaine absente"
        if not item["sha256"] or not item["versions"].strip() or not item["expire_le"]:
            yield "approbation sans empreinte, version ou échéance"
    before = None
    for step in item["historique"]:
        if before is None and step["de"] is not None:
            yield "historique sans origine"
        elif before is not None and (step["de"] != before or step["a"] not in TRANSITIONS.get(before, ())):
            yield f"transition interdite {step['de']} vers {step['a']}"
        if before in REFUSED and step["a"] not in REFUSED and not person(step["par"]):
            yield "refus levé sans accord humain"
        if not _day(step["date"]) or not str(step["motif"]).strip() or not str(step["par"]).strip():
            yield "étape d'historique incomplète"
        before = step["a"]
    if before != item["statut"]:
        yield "statut différent de l'historique"


def validate(registry, today=None):
    """Erreurs du registre. Une seule suffit à interdire toute approbation."""
    today, errors, ids = today or date.today(), [], set()
    if (
        not isinstance(registry, dict)
        or registry.get("schema") != 1
        or not isinstance(registry.get("entrees"), list)
    ):
        return ["structure"]
    for item in registry["entrees"]:
        if not isinstance(item, dict) or set(item) ^ set(FIELDS):
            errors.append("entrée incomplète ou champ inconnu")
            continue
        if item["id"] in ids:
            errors.append(f"{item['id']} : doublon")
        ids.add(item["id"])
        try:
            errors += [f"{item['id']} : {x}" for x in _entry_errors(item, today)]
        except (KeyError, TypeError, AttributeError, ValueError):
            errors.append(f"{item['id']} : champ de type inattendu")
    return errors


def load(path=REGISTRY, expected=None):
    """(registre, empreinte du fichier, fins de ligne neutralisées)."""
    data = Path(path).read_bytes()
    seen = sha256(data.replace(b"\r\n", b"\n")).hexdigest()
    if expected and seen != expected:
        raise ValueError("registre modifié depuis la lecture")
    return json.loads(data.decode("utf-8")), seen


def _covers(item, version):
    """Vrai si l'entrée vise cette version. Version inconnue ou illisible : visée par prudence."""
    if version is None:
        return True
    try:
        return in_range(version, item["versions"], _scheme(item["ecosysteme"]))
    except InvalidVersion:
        return True


def decide(registry, ecosystem, name, version=None, hashes=(), today=None):
    """(statut, motif, identifiant). Un refus vaut même si le registre est par ailleurs invalide."""
    today, name = today or date.today(), normalize(ecosystem, name or "")
    rows = registry.get("entrees") if isinstance(registry, dict) else None
    rows = [x for x in rows or [] if isinstance(x, dict) and not {"nom", "statut", "ecosysteme"} - set(x)]
    same = [x for x in rows if x["ecosysteme"] == ecosystem and normalize(ecosystem, x["nom"]) == name]
    for status in REFUSED:
        for item in rows:
            if item["statut"] != status:
                continue
            if set(hashes) & set(item.get("sha256") or []):  # même archive, sous un autre nom
                return status, "empreinte d'un paquet refusé", item.get("id")
            if item in same and _covers(item, version):
                known = ", ".join(item.get("avis") or []) or item.get("motif") or "sans motif"
                return status, redact(known if version else f"{known} (version inconnue)"), item.get("id")
    for item in same:
        if item.get("malveillant"):
            return SUSPICIOUS, "autre version d'un paquet malveillant", item.get("id")
    if validate(registry, today):
        return DISCOVERED, "registre invalide : aucune approbation possible", None
    for item in same:
        if item["statut"] in (APPROVED, EXPIRED) and version is not None and _covers(item, version):
            if item["statut"] == EXPIRED or _day(item["expire_le"]) < today:
                return EXPIRED, "approbation expirée", item["id"]
            if not hashes:
                return REVIEW, "empreinte absente", item["id"]
            if not set(hashes) <= set(item["sha256"]):
                return SUSPICIOUS, "empreinte différente de celle approuvée", item["id"]
            return APPROVED, "approuvé", item["id"]
    return (REVIEW if same else DISCOVERED), "non approuvé" if same else "absent du registre", None


def trusted(path=REGISTRY):
    """Registre lisible et valide, sinon une erreur : l'appelant doit refuser, jamais continuer sans lui."""
    registry, _ = load(path)
    errors = validate(registry)
    if errors:
        raise ValueError(f"registre de quarantaine invalide : {errors[0]}")
    return registry


def current():
    return trusted(REGISTRY)


def drift(before, after, facts=None):
    """Affaiblissements entre deux états, même proposés dans une PR."""
    new = {x["id"]: x for x in after["entrees"]}
    for old in before["entrees"]:
        item = new.get(old["id"])
        if not item:
            yield f"{old['id']} : entrée supprimée"
            continue
        if item["historique"][: len(old["historique"])] != old["historique"]:
            yield f"{old['id']} : historique réécrit"
        if old["statut"] not in REFUSED:
            continue
        if old["malveillant"] and not item["malveillant"] and not withdrawn(old, facts):
            yield f"{old['id']} : malveillance effacée sans retrait des avis"
        if item["versions"].strip() and not _groups(old["versions"]) <= _groups(item["versions"]):
            yield f"{old['id']} : versions refusées retirées"
        if set(old["sha256"]) - set(item["sha256"]) or set(old["avis"]) - set(item["avis"]):
            yield f"{old['id']} : empreinte ou avis retiré"


def lifted(before, after):
    """Refus levés depuis la base. Permis au nom d'une personne, toujours montré à qui relit la PR."""
    old = {x["id"]: x["statut"] for x in before["entrees"]}
    for item in after["entrees"]:
        if old.get(item["id"]) in REFUSED and item["statut"] not in REFUSED:
            by = item["historique"][-1]["par"]
            yield f"{item['id']} : {old[item['id']]} vers {item['statut']} par {by}"


def withdrawn(item, facts):
    """Vrai si toutes les sources ont retiré tous les avis de l'entrée."""
    return bool(item["avis"]) and all(mal.assess(facts, x)[0] == mal.WITHDRAWN for x in item["avis"])


@contextlib.contextmanager
def _exclusive(path):
    lock = path.with_name(path.name + ".lock")
    try:
        os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except (FileExistsError, PermissionError):
        raise RuntimeError("registre en cours de modification") from None
    try:
        yield
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(lock)


def _write(path, change, expected, today, facts):
    """Applique change(registre) si le fichier n'a pas bougé. Rend la nouvelle empreinte."""
    path = Path(path)
    with _exclusive(path):
        before, _ = load(path, expected)
        after = json.loads(json.dumps(before))
        change(after)
        problems = [x for x in validate(after, today) if x not in validate(before, today)]
        problems += drift(before, after, facts)
        if problems:
            raise ValueError(problems[0])
        if redact_obj(after) != after:
            raise ValueError("donnée sensible refusée")
        text = json.dumps(after, ensure_ascii=False, indent=1) + "\n"
        with tempfile.NamedTemporaryFile("wb", dir=path.parent, delete=False) as stream:
            stream.write(text.encode())
        shutil.copymode(path, stream.name)
        os.replace(stream.name, path)
        return sha256(text.encode()).hexdigest()


def add(path, item, expected, by="dsig", today=None):
    """Ajoute une dépendance. Même nom et même plage : refusé, l'entrée existante fait foi."""
    today = today or date.today()
    if item.get("statut", DISCOVERED) not in (DISCOVERED, *_HARDER):
        raise ValueError("une entrée nouvelle ne peut pas être approuvée")
    ecosystem = item["ecosysteme"]
    row = dict.fromkeys(FIELDS) | {"versions": "", "risque": "high", "malveillant": False}
    row |= {"statut": DISCOVERED, "sha256": [], "avis": [], "preuves": [], "projets": []}
    row |= item | {"nom": normalize(ecosystem, item["nom"]), "decouvert_le": today.isoformat()}
    row["verifie_le"] = today.isoformat()
    step = {"date": today.isoformat(), "de": None, "a": row["statut"], "motif": row["motif"], "par": by}
    row["historique"] = [step]

    def change(registry):
        same = [x for x in registry["entrees"] if (x["ecosysteme"], x["nom"]) == (ecosystem, row["nom"])]
        if any(_groups(x["versions"]) == _groups(row["versions"]) for x in same):
            raise ValueError("dépendance déjà inscrite")
        row["id"] = f"{ecosystem}/{row['nom']}" + (f"#{len(same) + 1}" if same else "")
        registry["entrees"].append(row)

    return _write(path, change, expected, today, None)


def move(path, name, status, reason, by, expected, today=None, facts=None, **fields):
    """Change le statut d'une entrée selon TRANSITIONS et prolonge son historique."""
    today = today or date.today()

    def change(registry):
        item = next((x for x in registry["entrees"] if x["id"] == name), None)
        if not item:
            raise ValueError("dépendance absente du registre")
        if status not in TRANSITIONS[item["statut"]]:
            raise ValueError(f"transition interdite {item['statut']} vers {status}")
        if item["malveillant"]:
            if not withdrawn(item, facts):
                raise ValueError("paquet malveillant : réapprobation interdite tant que l'avis est publié")
            item["malveillant"] = False
        if status == APPROVED and not person(by):
            raise ValueError("approbation humaine requise")
        item["historique"].append(
            {"date": today.isoformat(), "de": item["statut"], "a": status, "motif": reason, "par": by}
        )
        item |= {"statut": status, "motif": reason, "verifie_le": today.isoformat()} | fields
        item["approuve_par"] = by if status == APPROVED else None

    return _write(path, change, expected, today, facts)


def base_registry(root, ref):
    """Registre à une révision Git, vide s'il n'y existait pas encore."""
    git = [shutil.which("git") or "git", "-C", str(root)]
    if run([*git, "rev-parse", "--verify", "-q", "--end-of-options", ref + "^{commit}"])[0]:
        raise ValueError("référence de base introuvable")
    code, out, _ = run([*git, "show", f"{ref}:{REGISTRY.relative_to(BASE.parent).as_posix()}"])
    return {"entrees": []} if code else json.loads(out)


def advisories_check(registry, facts, now=None):
    """Écarts entre les décisions et les avis lus. Un avis non confirmé est signalé, pas ignoré."""
    for item in registry["entrees"]:
        for name in [x for x in item["avis"] if x.startswith("MAL-")]:
            status, seen, gaps = mal.assess(facts, name, now)
            if status not in (mal.CONFIRMED, mal.STALE):  # périmé : les faits lus restent vrais
                yield f"{item['id']} : {name} {status}" + (f" ({', '.join(gaps)})" if gaps else "")
            elif seen["paquet"] != item["nom"]:
                yield f"{item['id']} : {name} vise un autre paquet"
            elif item["versions"].strip() and not all(_covers(item, x) for x in seen["versions"] or ["0"]):
                yield f"{item['id']} : {name} vise des versions non couvertes"


def remediation(item, usages=(), alternatives=()):
    """Plan de remplacement à relire. Rien n'est exécuté : ni désinstallation, ni mise à jour."""
    return redact_obj(
        {
            "dependance": item["id"],
            "versions_refusees": item["versions"] or "toutes",
            "statut": item["statut"],
            "avis": item["avis"],
            "usages": list(usages),
            "alternatives": list(alternatives),
            "etapes": [
                "conserver le verrou, l'inventaire et les journaux avant tout changement",
                "ne pas lancer le Python de l'environnement concerné",
                "choisir une alternative dont l'éditeur est vérifié, ou retirer le besoin",
                "régénérer le verrou avec empreintes, puis relire son différentiel",
                "reconstruire un environnement neuf, sans réparer l'ancien",
                "rejouer les tests de sécurité, métier et de non-régression",
            ],
            "retour_arriere": "revenir au verrou précédent, sauf s'il contient la version refusée",
            "autorisation": "accord humain requis avant toute exécution",
            "execute": False,
        }
    )


def main(argv=None):
    parser = argparse.ArgumentParser(prog="dsig quarantine", description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for name in ("list", "verify", "report", "refresh", "add", "restrict"):
        one = commands.add_parser(name)
        one.add_argument("--registry", type=Path, default=REGISTRY)
        one.add_argument("--faits", type=Path, default=mal.FACTS)
        if name == "verify":
            one.add_argument("--base", help="révision Git : refuse suppression et affaiblissement")
        if name in ("add", "restrict"):
            one.add_argument("nom", help="pypi/paquet ou npm/paquet")
            # « restrict » durcit seulement. Lever un refus : PR sur le registre, au nom d'une personne.
            choices = _HARDER if name == "add" else _HARDER - {REVIEW}
            one.add_argument("--statut", choices=sorted(choices), required=True)
            one.add_argument("--motif", required=True)
            one.add_argument("--preuve", action="append", default=[])
            one.add_argument("--versions", default="", help="vide : toutes les versions")
            one.add_argument("--par", default="dsig")
            one.add_argument("--write", action="store_true", help="sans cette option, aperçu seulement")
    args = parser.parse_args(argv)
    code = 0
    try:
        registry, seen = load(args.registry)
        facts = json.loads(args.faits.read_text("utf-8")) if args.faits.is_file() else None
        if args.action == "refresh":
            wanted = {y: x["nom"] for x in registry["entrees"] for y in x["avis"] if y.startswith("MAL-")}
            facts = mal.refresh(wanted, old=facts)
            text = json.dumps(facts, ensure_ascii=False, indent=1) + "\n"
            args.faits.write_text(text, encoding="utf-8", newline="\n")
            data = {x: mal.assess(facts, x)[0] for x in wanted}
            code = int(set(data.values()) != {mal.CONFIRMED})
        elif args.action == "verify":
            errors = validate(registry) + list(advisories_check(registry, facts))
            raised = []
            if args.base:
                base = base_registry(BASE.parent, args.base)
                errors += drift(base, registry, facts)
                raised = list(lifted(base, registry))
            data = {"conforme": not errors, "ecarts": errors, "refus_leves_a_relire": raised, "sha256": seen}
            code = int(bool(errors))
        elif args.action in ("add", "restrict"):
            if args.write and args.action == "add":
                ecosystem, _, name = args.nom.partition("/")
                item = {"ecosysteme": ecosystem, "nom": name, "versions": args.versions, "motif": args.motif}
                add(args.registry, item | {"statut": args.statut, "preuves": args.preuve}, seen, args.par)
            elif args.write:
                move(args.registry, args.nom, args.statut, args.motif, args.par, seen, facts=facts)
            data = {"dependance": args.nom, "statut": args.statut, "ecrit": args.write}
        elif args.action == "report":
            data = [remediation(x) for x in registry["entrees"] if x["statut"] in REFUSED]
        else:
            keys = ("id", "versions", "statut", "malveillant", "risque", "avis", "verifie_le")
            data = [{k: x[k] for k in keys} for x in registry["entrees"]]
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as error:
        print(redact(error), file=sys.stderr)
        return 2
    print(json.dumps(redact_obj(data), ensure_ascii=False, indent=1))
    return code


if __name__ == "__main__":
    sys.exit(main())
