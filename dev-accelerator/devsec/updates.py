"""Mises à jour des outils : inventaire, recherche d'un logiciel, décision par version. N'installe rien."""

import argparse
import contextlib
import json
import os
import re
import shutil
import sys
from datetime import date
from pathlib import Path
from urllib.parse import unquote, urlsplit

from . import signatures, signing_keys
from .redact import redact, redact_obj, run
from .versions import InvalidVersion, compare, in_range

INVENTORY = Path(__file__).resolve().parents[1] / "v50/SOFTWARE-UPDATE-INVENTORY.json"
DISCOVERED, UNVERIFIED, APPROVED, REJECTED, QUARANTINED, REVOKED, EXPIRED = STATUSES = (
    "DISCOVERED",
    "UNVERIFIED",
    "APPROVED",
    "REJECTED",
    "QUARANTINED",
    "REVOKED",
    "EXPIRED",
)
FIELDS = (
    "id",
    "categorie",
    "editeur",
    "source",
    "canal",
    "schema_version",
    "signature",
    "politique",
    "licence",
    "permissions",
    "cout",
    "interdites",
    "approbations",
    "reference",
)
UNSIGNED = "aucune"
TOOLS = ("claude", "codex", "cursor", "git", "gh", "node", "npm", "uv", "cosign", "docker")
_SKIP = {".git", "node_modules", ".venv", "venv", "__pycache__"}
_ACTION = re.compile(r"^\s*(?:-\s*)?uses:\s*[\"']?([^\s\"'#]+)", re.M)
_FROM = re.compile(r"^\s*FROM(?:\s+--platform=\S+)?\s+[\"']?([^\s\"'#]+)", re.M | re.I)
_IMAGE = re.compile(r"^\s*(?:-\s*)?image:\s+[\"']?([^\s\"'#]+)", re.M)
_REMOTE = re.compile(
    r"(?i)\b(curl|wget|iwr|irm|invoke-webrequest|invoke-restmethod)\b[^\n|]*\|\s*(sudo\s+)?\w*(sh|iex|python\d?)\b"
)


def validate(inventory, today=None):
    today, errors, seen = today or date.today(), [], set()
    if not isinstance(inventory, dict) or inventory.get("schema") != 1:
        return ["structure"]
    for item in inventory.get("composants") or []:
        name = str(item.get("id"))
        if name in seen or [x for x in FIELDS if x not in item]:
            errors.append(f"{name} : doublon ou champ absent")
            continue
        seen.add(name)
        if not str(item["source"]).startswith("https://"):
            errors.append(f"{name} : source officielle requise")
        for row in item["approbations"]:
            try:
                dated = date.fromisoformat(row["date"]) <= today
                date.fromisoformat(row["expire"])
                complete = bool(
                    row["version"] and row["preuve"] and re.fullmatch("[0-9a-f]{64}", row["sha256"])
                )
            except (KeyError, TypeError, ValueError):
                dated = complete = False
            if not (dated and complete and signing_keys.human(row.get("approuve_par"))):
                errors.append(f"{name} : approbation incomplète ou non humaine")
    return errors


def _within(source, official):
    """Vrai si l'adresse est sous l'adresse officielle : même hôte, mêmes premiers dossiers, aucun détour."""
    try:
        one, two = urlsplit(str(source or "")), urlsplit(official)
        hosts = [(x.scheme, x.hostname, x.port or 443) for x in (one, two)]
    except ValueError:
        return False
    # Décodage après découpage : « %3F » ne doit pas devenir un début de requête.
    path, base = unquote(one.path).split("/"), two.path.rstrip("/").split("/")
    return (
        hosts[0] == hosts[1]
        and hosts[0][0] == "https"
        and "@" not in one.netloc
        and not {"..", "."} & set(path)
        and not re.search(r"[%\\?#]", unquote(one.path))
        and path[: len(base)] == base
    )


def evaluate(component, candidate, report=None, installed=None, today=None):
    """(statut, motifs) d'une version précise. Les refus passent avant les informations manquantes."""
    today, version = today or date.today(), candidate.get("version")
    scheme = component["schema_version"]
    if report and report["revocation"] == signatures.FAIL:
        return REVOKED, ["clé de signature compromise ou révoquée"]
    refused = []
    if report:
        refused += [f"{x} en échec" for x in ("integrite", "authenticite") if report[x] == signatures.FAIL]
    try:
        if component["interdites"] and in_range(version, component["interdites"], scheme):
            refused.append("version interdite par un avis de sécurité")
        if installed and compare(version, installed, scheme) < 0 and not candidate.get("retour_autorise"):
            refused.append("retour à une version antérieure non autorisé")
    except InvalidVersion:
        return UNVERIFIED, ["version absente ou illisible"]
    if refused:
        return REJECTED, refused
    doubts = []
    if not _within(candidate.get("source"), component["source"]):
        doubts.append("provenance différente de la source officielle")
    if set(candidate.get("permissions") or []) - set(component["permissions"]):
        doubts.append("permission nouvelle")
    if doubts:
        return QUARANTINED, doubts
    if not report:
        return DISCOVERED, ["fichier non contrôlé"]
    if report["confiance"] == signatures.FAIL:
        return EXPIRED, ["clé de signature expirée"]
    missing = []
    if report["integrite"] != signatures.PASS:
        missing.append("empreinte non vérifiée")
    if component["signature"] != UNSIGNED and not signatures.accepted(report):
        missing.append("signature ou clé non approuvée")
    if candidate.get("licence") in (None, "", "NOASSERTION"):
        missing.append("licence non identifiée")
    if not candidate.get("dependances_auditees"):
        missing.append("dépendances non auditées")
    if candidate.get("tests") != signatures.PASS:
        missing.append("compatibilité non testée")
    rows = [
        x
        for x in component["approbations"]
        if x.get("version") == version
        and x.get("sha256") == report["sha256"]
        and signing_keys.human(x.get("approuve_par"))
        and (signing_keys._day(x.get("date")) or date.max) <= today
    ]
    if not rows:
        missing.append("décision humaine absente pour cette version et cette empreinte")
    if missing:
        return UNVERIFIED, missing
    if max(date.fromisoformat(x["expire"]) for x in rows) < today:
        return EXPIRED, ["approbation expirée"]
    note = "approuvée"
    return APPROVED, [note + ", authenticité non démontrable" if component["signature"] == UNSIGNED else note]


def _files(root):
    for folder, names, files in os.walk(root):
        names[:] = sorted(x for x in names if x not in _SKIP)
        for name in sorted(files):
            yield Path(folder) / name


def discover(root):
    """Mécanismes de mise à jour d'un projet : références figées ou mobiles. Lecture seule."""
    root, rows = Path(root), []
    for path in _files(root):
        place = path.relative_to(root).as_posix()
        workflow = place.startswith(".github/") and path.suffix in (".yml", ".yaml")
        docker = path.name.startswith("Dockerfile") or re.match(r"(docker-)?compose.*\.ya?ml\Z", path.name)
        script = path.suffix in (".sh", ".ps1") or workflow or docker
        if not script or path.is_symlink() or path.stat().st_size > 2_000_000:
            continue
        text = path.read_text("utf-8", "replace")
        if workflow:
            for ref in _ACTION.findall(text):
                if not ref.startswith("./"):
                    rows.append(("action", ref, place, bool(re.search(r"@(sha256:)?[0-9a-f]{40,64}\Z", ref))))
        if workflow or docker:
            stages = set(re.findall(r"(?im)^\s*FROM\s+.*\sAS\s+(\S+)", text))
            for ref in (_FROM if path.name.startswith("Dockerfile") else _IMAGE).findall(text):
                if ref not in stages and ref != "scratch":
                    rows.append(("image", ref, place, "@sha256:" in ref))
        if _REMOTE.search(text):
            rows.append(("script", "téléchargement exécuté directement", place, False))
    unique = sorted(set(rows))
    return redact_obj([{"type": t, "reference": r, "fichier": p, "figee": f} for t, r, p, f in unique])


def tools(names=TOOLS):
    """Version des outils présents, mise à jour automatique coupée pendant la lecture."""
    env, rows = os.environ | {"DISABLE_AUTOUPDATER": "1"}, []
    for name in names:
        exe = shutil.which(name)
        if exe:
            code, out, _ = run([exe, "--version"], env=env, timeout=30)
            lines = out.strip().splitlines()
            rows.append({"outil": name, "version": lines[0][:80] if not code and lines else None})
    return redact_obj(rows)


def _registry_programs():
    """Programmes déclarés à Windows : nom et version. Vide ailleurs."""
    try:
        import winreg
    except ImportError:
        return
    base = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
    wow = r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"
    for hive, place in (
        (winreg.HKEY_CURRENT_USER, base),
        (winreg.HKEY_LOCAL_MACHINE, base),
        (winreg.HKEY_LOCAL_MACHINE, wow),
    ):
        with contextlib.suppress(OSError), winreg.OpenKey(hive, place) as table:
            for index in range(winreg.QueryInfoKey(table)[0]):
                with contextlib.suppress(OSError), winreg.OpenKey(table, winreg.EnumKey(table, index)) as row:
                    name = winreg.QueryValueEx(row, "DisplayName")[0]
                    version = None
                    with contextlib.suppress(OSError):
                        version = winreg.QueryValueEx(row, "DisplayVersion")[0]
                    yield str(name), version


def _folders(home):
    local = os.environ.get("LOCALAPPDATA")
    return [
        Path("/opt"),
        Path("/Applications"),
        Path("/usr/share/applications"),
        *(
            home / x
            for x in (".config", ".local/share", ".local/bin", ".local/share/applications", "Applications")
        ),
        *([Path(local), Path(local) / "Programs"] if local else []),
    ]


def detect(name, home=None, programs=None, folders=None):
    """Cherche un logiciel par son nom : programmes déclarés, dossiers usuels, PATH. Rien n'est ouvert."""
    word = re.sub(r"[^a-z0-9]", "", name.lower())
    if len(word) < 3:
        raise ValueError("nom trop court")

    def match(text):
        return word in re.sub(r"[^a-z0-9]", "", text.lower())

    rows = [
        {"ou": "programmes Windows", "nom": x, "version": v}
        for x, v in (_registry_programs() if programs is None else programs)
        if match(x)
    ]
    for folder in _folders(Path(home) if home else Path.home()) if folders is None else folders:
        with contextlib.suppress(OSError):
            rows += [
                {"ou": folder.name, "nom": x.name, "version": None}
                for x in sorted(folder.iterdir())
                if match(x.name)
            ]
    if shutil.which(name):
        rows.append({"ou": "PATH", "nom": name, "version": None})
    return redact_obj(
        {
            "logiciel": name,
            "statut": "DETECTED" if rows else "NOT_DETECTED",
            "constats": rows,
            "limites": "versions portables, autres comptes et autres postes non couverts",
        }
    )


def main(argv=None):
    parser = argparse.ArgumentParser(prog="dsig updates", description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    one = commands.add_parser("inventory")
    one.add_argument("--root", type=Path, default=Path("."))
    one.add_argument("--outils", action="store_true", help="lit aussi la version des outils du poste")
    commands.add_parser("detect").add_argument("nom")
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:1] == ["verify"]:
        return signatures.main(argv[1:])
    args = parser.parse_args(argv)
    try:
        if args.action == "detect":
            data = detect(args.nom)
            code = int(data["statut"] == "DETECTED")
        else:
            table = json.loads(INVENTORY.read_text("utf-8"))
            errors = validate(table)
            data = {
                "composants": [
                    {k: x[k] for k in ("id", "editeur", "canal", "signature", "politique")}
                    | {"approuvees": [y["version"] for y in x["approbations"]]}
                    for x in table["composants"]
                ],
                "ecarts": errors,
                "projet": discover(args.root),
            } | ({"outils": tools()} if args.outils else {})
            code = int(bool(errors))
    except (OSError, ValueError, KeyError) as error:
        print(redact(error), file=sys.stderr)
        return 2
    print(json.dumps(redact_obj(data), ensure_ascii=False, indent=1))
    return code


if __name__ == "__main__":
    sys.exit(main())
