"""Registre des clés publiques de signature : confiance, expiration, compromission, révocation.

Aucune commande n'accorde TRUSTED : c'est une décision humaine, relue dans une PR. L'outil sait seulement
restreindre (SUSPENDED, COMPROMISED, REVOKED). Une clé absente ou mal documentée vaut UNKNOWN.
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

from .redact import redact, redact_obj, run
from .skills import human

BASE = Path(__file__).resolve().parents[1]
REGISTRY = BASE / "v50/TRUSTED-SIGNING-KEYS.json"
TRUSTED, UNKNOWN, EXPIRED, SUSPENDED, COMPROMISED, REVOKED = STATUSES = (
    "TRUSTED",
    "UNKNOWN",
    "EXPIRED",
    "SUSPENDED",
    "COMPROMISED",
    "REVOKED",
)
FINAL = (COMPROMISED, REVOKED)  # aucun retour en arrière, même par une PR
RESTRICT = (SUSPENDED, COMPROMISED, REVOKED)
TYPES = ("gpg", "minisign", "sigstore", "authenticode", "ssh")
MAX_AGE = timedelta(days=90)
FIELDS = (
    "key_id",
    "editeur",
    "produit",
    "type",
    "algorithme",
    "empreinte",
    "source",
    "publie_le",
    "expire_le",
    "statut",
    "revoque_le",
    "motif",
    "avis",
    "versions_affectees",
    "verifie_le",
    "approuve_par",
    "preuve",
    "remplace",
)
# Une seule écriture par type : une clé retirée ne doit pas échapper à la comparaison.
FORMS = {
    "gpg": r"[0-9a-f]{40}|[0-9a-f]{64}",
    "minisign": r"[0-9a-f]{16}",
    "sigstore": r"https://[^\s|]+\|(?!.*@refs/)[^\s|]+",
    "authenticode": r"[0-9a-f]{40}|[0-9a-f]{64}",
    "ssh": r"SHA256:[A-Za-z0-9+/]{43}",
}
_PRIVATE = re.compile(r"PRIVATE KEY|secret key|AGE-SECRET-KEY|RWRTY0I", re.I)


def fingerprint(value):
    """Forme comparable : casse et séparateurs neutralisés pour l'hexadécimal, texte exact sinon."""
    text = str(value or "").strip()
    bare = re.sub(r"[\s:\-\u2010-\u2015]|\A0[xX]", "", text)
    return bare.lower() if re.fullmatch(r"[0-9A-Fa-f]{16,128}", bare) else text


def same(one, two):
    """Vrai si deux empreintes peuvent désigner la même clé, identifiant long compris. Sert à refuser."""
    one, two = sorted((fingerprint(one), fingerprint(two)), key=len)
    short = re.fullmatch("[0-9a-f]{16}", one) and re.fullmatch("[0-9a-f]{40,64}", two)
    return bool(one) and (one == two or bool(short) and (two.endswith(one) or two.startswith(one)))


def _day(value):
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def validate(registry, today=None):
    """Erreurs du registre. Toute erreur rend l'ensemble inutilisable pour approuver."""
    today, errors, ids, prints = today or date.today(), [], set(), set()
    if (
        not isinstance(registry, dict)
        or registry.get("schema") != 1
        or not isinstance(registry.get("keys"), list)
    ):
        return ["structure"]
    if _PRIVATE.search(json.dumps(registry, ensure_ascii=False)):
        return ["contenu de clé privée interdit"]
    for item in registry["keys"]:
        if not isinstance(item, dict) or [x for x in FIELDS if x not in item]:
            errors.append("entrée incomplète")
            continue
        name, mark = str(item["key_id"]), fingerprint(item["empreinte"])
        if name in ids or (mark and (item["type"], mark) in prints):
            errors.append(f"{name} : doublon")
        ids.add(name)
        prints.add((item["type"], mark))
        if item["statut"] not in STATUSES or item["type"] not in TYPES:
            errors.append(f"{name} : statut ou type")
        form = FORMS.get(item["type"], "")
        if item["type"] == "gpg" and item["statut"] in RESTRICT:
            form += "|[0-9a-f]{16}"  # un avis ne donne parfois que l'identifiant long
        if (mark or item["statut"] in (TRUSTED, *RESTRICT)) and not re.fullmatch(form, mark):
            errors.append(f"{name} : empreinte non canonique pour {item['type']}")
        for field in ("publie_le", "expire_le", "revoque_le", "verifie_le"):
            if item[field] is not None and not _day(item[field]):
                errors.append(f"{name} : {field} invalide")
        if item["statut"] in FINAL and not (item["revoque_le"] and item["motif"]):
            errors.append(f"{name} : date et motif requis pour {item['statut']}")
        if item["statut"] == TRUSTED:
            checked = _day(item["verifie_le"])
            if not human(item["approuve_par"]):
                errors.append(f"{name} : approbation humaine absente")
            if (
                not mark
                or not checked
                or checked > today
                or not item["preuve"]
                or not str(item["source"]).startswith("https://")
            ):
                errors.append(f"{name} : empreinte, source, preuve ou date insuffisante pour TRUSTED")
    dead = [x for x in registry["keys"] if isinstance(x, dict) and x.get("statut") in FINAL]
    for item in registry["keys"]:
        if isinstance(item, dict) and item.get("statut") not in FINAL:
            if any(same(item.get("empreinte"), x.get("empreinte")) for x in dead):
                errors.append(f"{item.get('key_id')} : empreinte d'une clé retirée")
    known = {x["key_id"]: x for x in registry["keys"] if isinstance(x, dict) and "key_id" in x}
    for name, item in known.items():
        if item.get("remplace") and item["remplace"] not in known:
            errors.append(f"{name} : clé remplacée absente du registre")
    return errors


def load(path=REGISTRY, expected=None):
    """(registre, empreinte du fichier). expected : empreinte attendue, transmise par un canal distinct."""
    data = Path(path).read_bytes()
    seen = sha256(data.replace(b"\r\n", b"\n")).hexdigest()
    if expected and seen != expected:
        raise ValueError("registre altéré : empreinte différente")
    return json.loads(data.decode("utf-8")), seen


def decide(registry, mark, kind=None, today=None, max_age=MAX_AGE):
    """(statut, motif) d'une empreinte de clé. Seul TRUSTED autorise la suite."""
    today = today or date.today()
    if not fingerprint(mark):
        return UNKNOWN, "signataire non identifié"
    keys = registry.get("keys") or [] if isinstance(registry, dict) else []
    keys = [x for x in keys if isinstance(x, dict)]
    # Pour refuser : tout type et toute écriture de l'empreinte. Pour approuver : l'empreinte exacte.
    near = [x for x in keys if same(x.get("empreinte"), mark)]
    rows = [
        x
        for x in near
        if fingerprint(x["empreinte"]) == fingerprint(mark) and (kind is None or x.get("type") == kind)
    ]
    # Un refus connu l'emporte sur tout, y compris sur un registre par ailleurs invalide.
    for status in (REVOKED, COMPROMISED, SUSPENDED):
        for item in near:
            if item.get("statut") == status:
                return status, redact(item.get("motif") or "sans motif")
    if validate(registry, today):
        return UNKNOWN, "registre invalide"
    if not rows:
        return UNKNOWN, "clé absente du registre"
    item = rows[0]
    if item["statut"] == EXPIRED or (item["expire_le"] and _day(item["expire_le"]) < today):
        return EXPIRED, "clé expirée"
    if item["statut"] != TRUSTED:
        return UNKNOWN, "clé non approuvée"
    if today - _day(item["verifie_le"]) > max_age:
        return UNKNOWN, "vérification trop ancienne"
    return TRUSTED, "clé approuvée"


def drift(before, after):
    """Changements interdits entre deux états, même proposés dans une PR."""
    new = {x["key_id"]: x for x in after["keys"]}
    for old in before["keys"]:
        item = new.get(old["key_id"])
        if not item:
            yield f"{old['key_id']} : entrée supprimée"
            continue
        if old["statut"] in FINAL and item["statut"] not in FINAL:
            yield f"{old['key_id']} : réactivation interdite"
        for field in ("empreinte", "type", "editeur"):
            if old[field] != item[field] and old["statut"] != UNKNOWN:
                yield f"{old['key_id']} : {field} modifié, créer une nouvelle entrée"
        if old["statut"] == REVOKED and item["statut"] == COMPROMISED:
            yield f"{old['key_id']} : révocation affaiblie"
    # Une clé retirée ne peut pas revenir sous un autre nom.
    dead = [x["empreinte"] for x in before["keys"] if x["statut"] in FINAL]
    for item in after["keys"]:
        if item["statut"] not in FINAL and any(same(item["empreinte"], x) for x in dead):
            yield f"{item['key_id']} : empreinte d'une clé retirée"


def entry(registry, name):
    for item in registry["keys"]:
        if item.get("key_id") == name:
            return item
    raise ValueError("clé absente du registre")


def restrict(path, name, status, reason, expected, advisory=None, today=None):
    """Durcit une entrée si le fichier n'a pas changé depuis la lecture. Rend la nouvelle empreinte."""
    if status not in RESTRICT:
        raise ValueError("seule une restriction est possible, l'approbation passe par une PR")
    if not str(reason or "").strip() or redact(reason) != reason:
        raise ValueError("motif absent ou sensible")
    if advisory and redact(advisory) != advisory:
        raise ValueError("avis sensible")
    path = Path(path)
    lock = path.with_name(path.name + ".lock")
    try:
        handle = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except (FileExistsError, PermissionError):
        raise RuntimeError("registre en cours de modification") from None
    try:
        os.close(handle)
        before, _ = load(path, expected)
        after = json.loads(json.dumps(before))
        item = entry(after, name)
        old = {"keys": [dict(item)]}
        item |= {"statut": status, "motif": reason, "avis": advisory or item["avis"]}
        if status in FINAL:
            item["revoque_le"] = item["revoque_le"] or (today or date.today()).isoformat()
        # Une erreur déjà présente ailleurs n'empêche pas de déclarer une compromission.
        known = validate(before, today)
        problems = [x for x in validate(after, today) if x not in known and not x.endswith("clé retirée")]
        problems += drift(old, {"keys": [item]})
        if problems:
            raise ValueError(problems[0])
        text = json.dumps(after, ensure_ascii=False, indent=1) + "\n"
        with tempfile.NamedTemporaryFile("wb", dir=path.parent, delete=False) as stream:
            stream.write(text.encode())
        shutil.copymode(path, stream.name)
        os.replace(stream.name, path)
        return sha256(text.encode()).hexdigest()
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(lock)


def base_registry(root, ref):
    """Registre à une révision Git, ou registre vide s'il n'y existait pas encore."""
    git = [shutil.which("git") or "git", "-C", str(root)]
    if run([*git, "rev-parse", "--verify", "-q", "--end-of-options", ref + "^{commit}"])[0]:
        raise ValueError("référence de base introuvable")
    place = REGISTRY.relative_to(BASE.parent).as_posix()
    code, out, _ = run([*git, "show", f"{ref}:{place}"])
    return {"keys": []} if code else json.loads(out)


def summary(registry, today=None):
    """État effectif de chaque clé, sans donnée sensible."""
    rows = []
    for item in registry["keys"]:
        status, reason = decide(registry, item["empreinte"], item["type"], today)
        rows.append(
            {k: item[k] for k in ("key_id", "editeur", "produit", "type", "empreinte", "avis")}
            | {"statut_declare": item["statut"], "statut_effectif": status, "motif": reason}
        )
    return redact_obj(rows)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="dsig keys", description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for name in ("inventory", "verify", "audit", "restrict"):
        one = commands.add_parser(name)
        one.add_argument("--registry", type=Path, default=REGISTRY)
        if name == "verify":
            one.add_argument("--base", help="révision Git : refuse suppression et réactivation")
            one.add_argument("--sha256", help="empreinte attendue du registre")
        if name == "restrict":
            one.add_argument("key_id")
            one.add_argument("--statut", choices=RESTRICT, required=True)
            one.add_argument("--motif", required=True)
            one.add_argument("--avis")
            one.add_argument("--write", action="store_true", help="sans cette option, aperçu seulement")
    args = parser.parse_args(argv)
    try:
        registry, seen = load(args.registry, getattr(args, "sha256", None))
        if args.action == "restrict":
            entry(registry, args.key_id)
            if args.write:
                restrict(args.registry, args.key_id, args.statut, args.motif, seen, args.avis)
            data = {"key_id": args.key_id, "statut": args.statut, "ecrit": args.write}
            print(json.dumps(redact_obj(data), ensure_ascii=False))
            return 0
        errors = validate(registry)
        if args.action == "verify":
            if args.base:
                errors += drift(base_registry(BASE.parent, args.base), registry)
            data, code = {"conforme": not errors, "ecarts": errors, "sha256": seen}, int(bool(errors))
        else:
            rows = summary(registry)
            bad = [x for x in rows if x["statut_effectif"] in RESTRICT]
            data = {"cles": rows if args.action == "inventory" else bad, "ecarts": errors}
            code = int(bool(errors))
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as error:
        print(redact(error), file=sys.stderr)
        return 2
    print(json.dumps(redact_obj(data), ensure_ascii=False, indent=1))
    return code


if __name__ == "__main__":
    sys.exit(main())
