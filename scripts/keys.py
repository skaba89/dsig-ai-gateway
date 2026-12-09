#!/usr/bin/env python3
"""Gestion des cles d'acces a la passerelle (stdlib uniquement).

  keys.py init                       cree secrets/keys.json v2 (refuse s'il existe)
  keys.py add TENANT APP [SCOPE...]  ajoute une cle ; la cle n'est affichee qu'une fois
  keys.py add TENANT APP --role ROLE  idem avec un role (viewer, app, operator, admin)
  keys.py rotate CREDENTIAL_ID [H]   nouvelle cle, l'ancienne expire dans H heures (defaut 24)
  keys.py list                       liste les identifiants (jamais les cles)
  keys.py disable CREDENTIAL_ID      revoque sans redemarrage
  keys.py migrate                    convertit un fichier V0.1 en v2 en conservant
                                     les cles deja distribuees (seul le hachage est garde)

Les cles ne doivent JAMAIS etre placees dans un frontend : seul le backend
de chaque application DSIG les detient.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import sys
import time
from pathlib import Path

PATH = Path(os.getenv("DSIG_KEYS_FILE", "secrets/keys.json"))
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")
# V13 : scopes connus (une faute de frappe est refusee) et roles = paquets de scopes.
SCOPES = {"chat", "jobs:read", "jobs:write", "documents:write", "documents:read", "rag:read",
          "rag:write", "metrics:read", "models:read", "usage:read", "admin:read", "admin:write", "*"}
ROLES = {
    "viewer": ["models:read", "usage:read"],
    "app": ["chat", "rag:read", "rag:write", "jobs:read", "jobs:write", "documents:write", "usage:read"],
    "operator": ["models:read", "usage:read", "metrics:read", "admin:read", "jobs:read"],
    "admin": ["*"],
}
MAX_GRACE_HOURS = 168
DEFAULT_TENANTS = [("kora-finance", "kora-backend"), ("guinea-tender-ia", "gt-backend"),
                   ("dsig-qualification", "qualification")]


def _write(data: dict) -> None:
    tmp = PATH.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, PATH)


def _load() -> dict:
    data = json.loads(PATH.read_text())
    if data.get("version") != 2:
        sys.exit("fichier au format V0.1 : lancer d'abord 'keys.py migrate'")
    return data


def _new(tenant: str, app: str, scopes: list[str]) -> tuple[dict, str]:
    if not (SLUG.match(tenant) and SLUG.match(app)):
        sys.exit("tenant/app : minuscules, chiffres et tirets uniquement")
    unknown = set(scopes) - SCOPES
    if unknown:
        sys.exit(f"scopes inconnus : {sorted(unknown)} (connus : {sorted(SCOPES)})")
    key = secrets.token_urlsafe(48)
    cred = {"id": f"cred-{secrets.token_hex(6)}", "tenant": tenant, "app": app,
            "scopes": scopes or ["chat"], "sha256": hashlib.sha256(key.encode()).hexdigest(),
            "created_at": int(time.time()), "disabled": False}
    return cred, key


def main(argv: list[str]) -> None:
    cmd = argv[0] if argv else "help"
    if cmd == "init":
        if PATH.exists():
            sys.exit(f"{PATH} existe deja : rien n'est regenere")
        PATH.parent.mkdir(parents=True, exist_ok=True)
        creds = []
        for tenant, app in DEFAULT_TENANTS:
            cred, key = _new(tenant, app, ["chat"])
            creds.append(cred)
            print(f"{tenant}\t{cred['id']}\t{key}")
        _write({"version": 2, "credentials": creds})
    elif cmd == "add":
        data = _load()
        scopes = argv[3:]
        if scopes[:1] == ["--role"]:
            if len(scopes) != 2 or scopes[1] not in ROLES:
                sys.exit(f"role inconnu (roles : {sorted(ROLES)})")
            scopes = ROLES[scopes[1]]
        cred, key = _new(argv[1], argv[2], scopes)
        data["credentials"].append(cred)
        _write(data)
        print(f"{cred['id']}\t{key}")
    elif cmd == "list":
        for c in _load()["credentials"]:
            print(f"{c['id']}\t{c['tenant']}\t{c['app']}\t{','.join(c['scopes'])}\t"
                  f"{'DESACTIVEE' if c.get('disabled') else 'active'}"
                  f"{'' if not c.get('expires_at') else ' expire@' + str(c['expires_at'])}")
    elif cmd == "disable":
        data = _load()
        hits = [c for c in data["credentials"] if c["id"] == argv[1]]
        if not hits:
            sys.exit("identifiant inconnu")
        hits[0]["disabled"] = True
        _write(data)
        print(f"{argv[1]} desactivee")
    elif cmd == "rotate":
        data = _load()
        hits = [c for c in data["credentials"] if c["id"] == argv[1] and not c.get("disabled")]
        if not hits:
            sys.exit("identifiant inconnu ou desactive")
        grace = float(argv[2]) if len(argv) > 2 else 24.0
        if not 0 <= grace <= MAX_GRACE_HOURS:
            sys.exit(f"periode de grace entre 0 et {MAX_GRACE_HOURS} heures")
        old = hits[0]
        cred, key = _new(old["tenant"], old["app"], old["scopes"])
        cred["rotated_from"] = old["id"]
        old["expires_at"] = int(time.time() + grace * 3600)
        data["credentials"].append(cred)
        _write(data)
        print(f"{cred['id']}	{key}	(ancienne cle {old['id']} valide encore {grace:g} h)")
    elif cmd == "migrate":
        data = json.loads(PATH.read_text())
        if data.get("version") == 2:
            sys.exit("deja au format v2")
        backup = PATH.with_name(f"keys.v01.{int(time.time())}.json")
        shutil.copy2(PATH, backup)
        os.chmod(backup, 0o600)
        creds = [{"id": name, "tenant": name, "app": name, "scopes": ["chat"],
                  "sha256": hashlib.sha256(key.encode()).hexdigest(),
                  "created_at": int(time.time()), "disabled": False}
                 for name, key in data.items()]
        _write({"version": 2, "credentials": creds})
        print(f"migre ({len(creds)} cles conservees). Copie V0.1 : {backup} (a chiffrer ou detruire)")
    else:
        print(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
