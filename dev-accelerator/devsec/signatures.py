"""Vérification d'un fichier avec les outils déjà installés : SHA-256, GPG, Sigstore (cosign), Authenticode.

Quatre réponses distinctes, chacune PASS, FAIL ou UNKNOWN :
  integrite     le contenu est celui annoncé ; ne dit rien de l'auteur ;
  authenticite  la signature correspond à la clé ou à l'identité attendue ;
  revocation    cette clé n'est pas signalée compromise ou révoquée ;
  confiance     une personne a approuvé cette clé dans le registre.
Une signature valide ne prouve jamais l'absence de code malveillant. Aucune cryptographie maison.
"""

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
from hashlib import sha256
from pathlib import Path

from . import signing_keys
from .redact import redact, redact_obj, run

PASS, FAIL, UNKNOWN = "PASS", "FAIL", "UNKNOWN"
_HEX = re.compile(r"[0-9a-fA-F]{64}\Z")
_CHUNK = 1 << 20


def digest(path):
    total = sha256()
    with open(path, "rb") as stream:
        while chunk := stream.read(_CHUNK):
            total.update(chunk)
    return total.hexdigest()


def listed(text, name):
    """Empreinte d'un fichier dans une liste SHA256SUMS. Absente ou ambiguë : None."""
    found = {
        x[1].lower()
        for x in re.finditer(r"^([0-9a-fA-F]{64})[ \t]+\*?(?:\./)?(\S.*?)\s*$", text, re.M)
        if x[2] == name
    }
    return found.pop() if len(found) == 1 else None


def _slash(path):
    """Le gpg livré avec Git pour Windows attend /c/dossier, pas C:\\dossier."""
    text = Path(path).resolve().as_posix()
    return f"/{text[0].lower()}{text[2:]}" if os.name == "nt" and text[1:2] == ":" else text


def gpg(artifact, claim):
    """(résultat, empreinte complète, motif), dans un trousseau temporaire réduit à la clé fournie."""
    exe = shutil.which("gpg")
    if not exe:
        return UNKNOWN, None, "gpg absent"
    # Chemin court : la socket de l'agent GPG est limitée à une centaine de caractères.
    with tempfile.TemporaryDirectory(prefix="g", ignore_cleanup_errors=True) as home:
        base = [exe, "--homedir", _slash(home), "--batch", "--no-tty", "--no-autostart", "--status-fd", "1"]
        code, _, _ = run([*base, "--import", _slash(claim["cle"])])
        if code:
            return UNKNOWN, None, "clé publique illisible"
        offline = ["--no-auto-key-retrieve", "--trust-model", "always"]
        code, out, _ = run([*base, *offline, "--verify", _slash(claim["fichier"]), _slash(artifact)])
    states = set(re.findall(r"^\[GNUPG:\] (\w+)", out, re.M))
    valid = re.search(r"^\[GNUPG:\] VALIDSIG (\S+)(?: \S+){8} ?(\S*)", out, re.M)
    # Clé principale, puis sous-clé : le registre peut avoir retiré l'une ou l'autre.
    mark = tuple(dict.fromkeys((valid[2] or valid[1], valid[1]))) if valid else None
    for state, reason in (
        ("BADSIG", "signature invalide"),
        ("REVKEYSIG", "clé révoquée par son propriétaire"),
        ("EXPKEYSIG", "clé expirée"),
        ("EXPSIG", "signature expirée"),
        ("NO_PUBKEY", "clé du signataire absente"),
        ("ERRSIG", "signature non vérifiable"),
    ):
        if state in states:
            return (UNKNOWN if state in ("NO_PUBKEY", "ERRSIG") else FAIL), mark, reason
    if code or "GOODSIG" not in states or not mark:
        return FAIL, mark, "signature refusée"
    return PASS, mark, "signature valide"


def sigstore(artifact, claim):
    """Identité et émetteur exacts exigés. Empreinte rendue : émetteur et workflow, sans la révision."""
    exe = shutil.which("cosign")
    if not exe:
        return UNKNOWN, None, "cosign absent"
    identity, issuer = str(claim["identite"]), str(claim["emetteur"])
    code, _, err = run(
        [
            exe,
            "verify-blob",
            f"--bundle={claim['fichier']}",
            f"--certificate-identity={identity}",
            f"--certificate-oidc-issuer={issuer}",
            "--",
            str(artifact),
        ]
    )
    if code:
        # Racine de confiance injoignable : impossible de conclure, donc pas un refus prouvé.
        offline = re.search(r"(?i)no such host|dial tcp|timeout|tuf", err)
        return (UNKNOWN if offline else FAIL), None, "cosign : " + ("réseau" if offline else "refus")
    return (
        PASS,
        f"{issuer}|{re.sub('@refs/.*', '', identity)}",
        "identité et journal de transparence vérifiés",
    )


def authenticode(artifact, _claim):
    """Signature Windows, lue par PowerShell. Le chemin passe par l'environnement, jamais par la commande."""
    exe = shutil.which("powershell.exe")
    if not exe:
        return UNKNOWN, None, "Windows PowerShell absent"
    script = (
        "$s = Get-AuthenticodeSignature -LiteralPath $env:DSIG_FICHIER; "
        "[Console]::Out.WriteLine([string]$s.Status + '|' + $s.SignerCertificate.Thumbprint)"
    )
    # Hérité de PowerShell 7, PSModulePath empêche la version 5.1 de charger ses propres modules.
    env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
    env["DSIG_FICHIER"] = str(Path(artifact).resolve())
    code, out, _ = run([exe, "-NoProfile", "-NonInteractive", "-Command", script], env=env)
    state, _, mark = out.strip().partition("|")
    if code or not state:
        return UNKNOWN, None, "Authenticode illisible"
    if state == "Valid":
        return PASS, mark.lower(), "certificat valide pour Windows"
    if state in ("NotSigned", "UnknownError", "NotSupportedFileFormat"):
        return UNKNOWN, None, f"Authenticode : {state}"
    return FAIL, mark.lower() or None, f"Authenticode : {state}"


METHODS = {"gpg": gpg, "sigstore": sigstore, "authenticode": authenticode}


def verify(artifact, claim, registry, today=None):
    """Rapport complet. claim : sha256 attendu et, si elle existe, signature {type, fichier, ...}."""
    result = {
        "sha256": digest(artifact),
        "integrite": UNKNOWN,
        "authenticite": UNKNOWN,
        "revocation": UNKNOWN,
        "confiance": UNKNOWN,
        "signataire": None,
        "motifs": [],
    }
    expected = str(claim.get("sha256") or "")
    if expected:
        same = bool(_HEX.match(expected)) and expected.lower() == result["sha256"]
        result["integrite"] = PASS if same else FAIL
        result["motifs"].append("empreinte conforme" if same else "empreinte différente")
    signature = claim.get("signature") or {}
    kind = signature.get("type")
    if kind not in METHODS:
        result["motifs"].append(f"format non pris en charge : {kind}" if kind else "aucune signature fournie")
        return redact_obj(result)
    try:
        state, mark, reason = METHODS[kind](artifact, signature)
    except (KeyError, OSError):
        state, mark, reason = UNKNOWN, None, "signature incomplète ou illisible"
    result["authenticite"] = state
    result["motifs"].append(reason)
    if state == PASS and result["integrite"] == UNKNOWN:
        result["integrite"] = PASS
    if mark:
        marks = [mark] if isinstance(mark, str) else [x.lower() for x in mark]
        views = [signing_keys.decide(registry, x, kind, today) for x in marks]
        refused = (*signing_keys.RESTRICT, signing_keys.EXPIRED)
        status, why = next((x for x in views if x[0] in refused), views[0])
        result["signataire"] = marks[0]
        result["revocation"] = FAIL if status in signing_keys.RESTRICT else UNKNOWN
        result["confiance"] = FAIL if status in (*signing_keys.RESTRICT, signing_keys.EXPIRED) else UNKNOWN
        if status == signing_keys.TRUSTED and state == PASS:
            result["revocation"] = result["confiance"] = PASS
        result["motifs"].append(f"{status} : {why}")
    if reason == "clé révoquée par son propriétaire":
        result["revocation"] = FAIL
    return redact_obj(result)


def accepted(report):
    """Vrai seulement si les quatre contrôles sont positifs."""
    return all(report[x] == PASS for x in ("integrite", "authenticite", "revocation", "confiance"))


def main(argv=None):
    parser = argparse.ArgumentParser(prog="dsig updates verify", description=__doc__)
    parser.add_argument("fichier", type=Path)
    parser.add_argument("--sha256")
    parser.add_argument("--sommes", type=Path, help="liste SHA256SUMS de l'éditeur")
    parser.add_argument("--type", choices=sorted(METHODS))
    parser.add_argument("--signature", type=Path, help="signature détachée ou lot Sigstore")
    parser.add_argument("--cle", type=Path, help="clé publique GPG")
    parser.add_argument("--identite", default="")
    parser.add_argument("--emetteur", default="")
    parser.add_argument("--registry", type=Path, default=signing_keys.REGISTRY)
    args = parser.parse_args(argv)
    try:
        claim = {"sha256": args.sha256}
        if args.sommes:
            claim["sha256"] = listed(args.sommes.read_text("utf-8"), args.fichier.name) or "absente"
        if args.type:
            claim["signature"] = {
                "type": args.type,
                "fichier": args.signature,
                "cle": args.cle,
                "identite": args.identite,
                "emetteur": args.emetteur,
            }
        report = verify(args.fichier, claim, signing_keys.load(args.registry)[0])
    except (OSError, ValueError, TypeError) as error:
        print(redact(error), file=sys.stderr)
        return 2
    print(json.dumps(report | {"accepte": accepted(report)}, ensure_ascii=False, indent=1))
    return int(not accepted(report))


if __name__ == "__main__":
    sys.exit(main())
