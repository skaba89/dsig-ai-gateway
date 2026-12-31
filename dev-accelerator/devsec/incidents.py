"""Réponse à un incident de dépendance : gravité, périmètre, preuves, plan. Rien n'est supprimé ni renouvelé.

Les emplacements de secrets sont relevés par leur seule existence. Leur contenu n'est jamais ouvert.
"""

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path

from . import configs, evidence, py_inventory, pydeps, quarantine
from .redact import redact, redact_obj, sensitive_name

LEVELS = ("INFORMATIONAL", "LOW", "MEDIUM", "HIGH", "CRITICAL")
ABSENT, DECLARED, INSTALLED = "absent", "declare", "installe"
# Catégorie : (emplacements relatifs au compte, action si l'exposition est confirmée), par ordre d'urgence.
SECRETS = {
    "portefeuille": (
        [".config/Exodus", ".electrum", ".config/solana/id.json", ".ethereum/keystore"],
        "déplacer les fonds vers un portefeuille créé sur un autre poste",
    ),
    "forge Git": (
        [".git-credentials", ".config/git/credentials", ".config/gh/hosts.yml"],
        "révoquer les jetons, puis relire les accès et les commits récents",
    ),
    "cloud": (
        [".aws/credentials", ".aws/sso/cache", ".azure", ".config/gcloud"],
        "désactiver les clés, puis relire le journal du fournisseur",
    ),
    "publication": (
        [".pypirc", ".npmrc", ".cargo/credentials.toml"],
        "révoquer les jetons et vérifier les versions publiées",
    ),
    "SSH": ([".ssh"], "remplacer les clés et retirer les anciennes des serveurs"),
    "conteneurs": ([".docker/config.json", ".kube/config"], "révoquer les accès au registre et au cluster"),
    "assistants": (
        [".claude/.credentials.json", ".codex/auth.json", ".cursor/mcp.json"],
        "fermer les sessions et renouveler les clés",
    ),
    "navigateur": (
        [".config/google-chrome", ".mozilla/firefox", "AppData/Local/Google/Chrome/User Data"],
        "fermer les sessions web sensibles depuis un autre poste",
    ),
}


def classify(presence, malicious=False, exact=True, complete=True, traces=False, secrets=False):
    """(gravité, raison). Un contrôle incomplet ne fait jamais baisser la gravité."""
    if traces:
        return "CRITICAL", "trace de persistance : le code a été exécuté"
    if presence == INSTALLED and malicious and exact:
        if secrets:
            return "CRITICAL", "version malveillante installée : le code a pu lire les secrets à portée"
        return "HIGH", "version malveillante installée, aucun emplacement de secret relevé"
    if presence == INSTALLED:
        return "MEDIUM", "version refusée installée, malveillance non établie"
    if presence == DECLARED and malicious and exact:
        if complete:
            return "MEDIUM", "version malveillante déclarée, non trouvée dans les environnements lus"
        return "HIGH", "version malveillante déclarée, installation impossible à exclure"
    if presence == DECLARED:
        return "LOW", "paquet refusé déclaré, version différente ou malveillance non établie"
    if not complete:
        return "LOW", "rien trouvé, mais lecture incomplète"
    return "INFORMATIONAL", "rien trouvé dans le périmètre lu"


def secret_places(root, home, environ):
    """Catégories de secrets à portée du compte. Existence seulement ; ni valeur, ni nom de fichier de clé."""
    rows = []
    for name, (folders, action) in SECRETS.items():
        found, denied = 0, False
        for item in folders:
            try:
                (home / item).lstat()
                found += 1
            except (FileNotFoundError, NotADirectoryError):
                continue
            except OSError:
                denied = True
        state = "PRESENT" if found else "NON_LISIBLE" if denied else "ABSENT"
        rows.append({"categorie": name, "etat": state, "emplacements": found, "si_expose": action})
    count = 0
    for _, folders, names in os.walk(root):
        folders[:] = [x for x in folders if x not in ("node_modules", ".git", ".venv", "venv")]
        count += sum(
            1 for x in names if re.fullmatch(r"\.env(\..+)?", x) and not x.endswith(("example", "sample"))
        )
    named = sum(1 for x in environ if sensitive_name(x))
    for name, number in (("fichiers .env du projet", count), ("variables d'environnement", named)):
        state = "PRESENT" if number else "ABSENT"
        action = "renouveler chaque valeur qu'un processus Python du compte pouvait lire"
        rows.append({"categorie": name, "etat": state, "emplacements": number, "si_expose": action})
    return rows


_TABLES = ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies", "overrides")
_EXACT = re.compile(r"\d+\.\d+\.\d+[\w.+-]*")


def _npm(root, names, home, user):
    """(déclarés, installés, problèmes, fichiers) des seuls paquets npm refusés."""
    declared, there, problems, seen = [], [], [], []

    def denied(error):
        problems.append({"source": Path(error.filename).name, "motif": "lecture refusée"})

    def add(name, version, source):
        if name in names:
            exact = version if _EXACT.fullmatch(str(version or "")) else None
            declared.append({"nom": name, "version": exact, "source": source})

    for folder, folders, items in os.walk(root, onerror=denied):
        here = Path(folder)
        inside = "node_modules" in here.relative_to(root).parts
        for name in names if here.name == "node_modules" else ():  # transitifs et magasin pnpm compris
            card = here / name / "package.json"
            if card.parent.is_dir():
                try:
                    version = json.loads(card.read_text("utf-8")).get("version")
                except (OSError, ValueError, AttributeError):
                    version = None  # présent, version illisible : visé par prudence
                there.append({"nom": name, "version": version, "dossier": py_inventory.shown(card.parent)})
        folders[:] = [x for x in folders if x == "node_modules" or x not in pydeps.SKIP] if names else []
        if inside:
            continue
        for item in sorted({*items} & {"package.json", *_LOCKS, *_TEXTS}):
            place = (here / item).relative_to(root).as_posix()
            seen.append(place)
            try:
                text = (here / item).read_text("utf-8-sig")
                if item in _TEXTS:
                    for name in names:
                        # « /@portee/nom@1.2 » et « /nom/1.2 » : anciens verrous pnpm.
                        if re.search(rf"(?:^|[\s\"'(,]|(?<![\w.-])/){re.escape(name)}(?:@|/\d)", text, re.M):
                            add(name, None, place)
                    continue
                data = json.loads(text)
                for table in _TABLES if item == "package.json" else ():
                    for name, spec in (data.get(table) or {}).items():
                        real, _, version = str(spec).removeprefix("npm:").rpartition("@")
                        add(*((real, version) if str(spec).startswith("npm:") else (name, spec)), place)
                for name in names:
                    text = " ; ".join(map(str, (data.get("scripts") or {}).values()))
                    if item == "package.json" and re.search(rf"(?:^|\s){re.escape(name)}(?:@|\s|$)", text):
                        add(name, None, place)
                for key, conf in (data.get("packages") or {}).items():
                    add(conf.get("name") or key.rpartition("node_modules/")[2], conf.get("version"), place)
                stack = [data.get("dependencies") or {}] if item in _LOCKS else []
                while stack:
                    for name, conf in stack.pop().items():
                        add(name, conf.get("version"), place)
                        stack.append(conf.get("dependencies") or {})
            except (OSError, ValueError, AttributeError, TypeError):
                problems.append({"source": place, "motif": "illisible"})
    for server in configs.discover(root, home if user else None, project_only=not user)[0]:
        if server.ecosystem == "npm" and server.package:
            add(quarantine.normalize("npm", server.package), server.version, server.source)
    return declared, there, problems, seen


_LOCKS = {"package-lock.json", "npm-shrinkwrap.json"}
_TEXTS = {"yarn.lock", "pnpm-lock.yaml", "bun.lock"}


def assess(root, registry, home=None, environ=None, user=False):
    """Périmètre de chaque entrée refusée du registre, avec la gravité la plus haute en tête."""
    root, home = Path(root).resolve(), Path(home) if home else Path.home()
    environ = os.environ if environ is None else environ
    declared, problems, seen = pydeps.inventory(root, home if user else None)
    places = py_inventory.scan(root, registry, home, environ, user)
    secrets = secret_places(root, home, environ)
    refused = [x for x in registry["entrees"] if x["statut"] in quarantine.REFUSED]
    npm, modules, broken, more = _npm(
        root, {x["nom"] for x in refused if x["ecosysteme"] == "npm"}, home, user
    )
    problems, seen = [*problems, *broken], [*seen, *more]
    complete = places["complet"] and not pydeps.unread(problems)
    reachable = any(x["etat"] != "ABSENT" for x in secrets)
    rows = []
    installed = [x | {"dossier": y["dossier"]} for y in places["environnements"] for x in y["paquets"]]
    for item in refused:
        python = item["ecosysteme"] == "pypi"
        mine = [x for x in (declared if python else npm) if x["nom"] == item["nom"]]
        there = [x for x in (installed if python else modules) if x["nom"] == item["nom"]]
        presence = INSTALLED if there else DECLARED if mine else ABSENT
        exact = any(
            x["version"] is None  # version libre : la version refusée a pu être choisie
            or quarantine.decide(registry, item["ecosysteme"], item["nom"], x["version"])[0] == item["statut"]
            for x in there or mine
        )
        level, reason = classify(
            presence, item["malveillant"], exact, complete, bool(places["traces_de_campagne"]), reachable
        )
        rows.append(
            {"entree": item["id"], "gravite": level, "raison": reason, "presence": presence}
            | {"environnements": sorted({x["dossier"] for x in there})}
            | {"declarations": sorted({x["source"] for x in mine})}
        )
    rows.sort(key=lambda x: (-LEVELS.index(x["gravite"]), x["entree"]))
    overall, _ = classify(ABSENT, complete=complete, traces=bool(places["traces_de_campagne"]))
    return redact_obj(
        {
            "gravite": max([overall, *(x["gravite"] for x in rows)], key=LEVELS.index),
            "complet": complete,
            "perimetre": places["perimetre"],
            "entrees": rows,
            "traces_de_campagne": places["traces_de_campagne"],
            "secrets_a_portee": secrets,
            "fichiers_lus": seen,
            "non_couvert": [*places["non_couvert"], "paquets npm installés globalement"],
            "problemes": [*places["problemes"], *(f"{x['source']} : {x['motif']}" for x in problems)],
        }
    )


def plan(report, registry):
    """Actions à faire valider par une personne. Une gravité basse n'appelle aucune action destructive."""
    hot = [x for x in report["entrees"] if x["presence"] != ABSENT]
    grave = report["gravite"] in ("HIGH", "CRITICAL")
    items = {x["id"]: x for x in registry["entrees"]}
    steps = []
    if grave:
        steps += [
            "isoler le poste du réseau, sans l'éteindre : la mémoire et les journaux sont des preuves",
            "prévenir le responsable sécurité depuis un autre appareil",
            "exporter les preuves masquées, puis noter leurs empreintes",
            "établir la première date d'installation et la liste des comptes utilisés depuis",
        ]
    if report["traces_de_campagne"]:
        steps.append("relever puis désactiver la persistance, après copie des preuves")
    if hot:
        steps.append("geler les installations et l'intégration continue des projets concernés")
    urgent = [
        f"{x['categorie']} : {x['si_expose']}" for x in report["secrets_a_portee"] if x["etat"] != "ABSENT"
    ]
    rebuild = []
    if any(x["presence"] == INSTALLED for x in hot):
        rebuild = [
            "repartir d'un poste ou d'une image saine ; ne pas désinstaller dans l'environnement atteint",
            "vider les caches pip et uv du poste reconstruit, jamais ceux du poste conservé en preuve",
            "revenir au dernier verrou antérieur à l'incident et vérifier chaque empreinte",
            "installer par « dsig dependencies plan » : wheels seulement, empreintes exigées",
            "reconstruire et republier les artefacts produits depuis la date d'installation",
            "rejouer les tests, puis « dsig incidents assess » avant toute remise en service",
        ]
    return redact_obj(
        {
            "gravite": report["gravite"],
            "contenir": steps,
            "remplacer": [
                quarantine.remediation(items[x["entree"]], [*x["declarations"], *x["environnements"]])
                for x in hot
            ],
            "renouveler_si_confirme": urgent if grave else [],
            "reconstruire": rebuild,
            "communiquer": ["compte rendu daté, faits et incertitudes séparés, aucune valeur de secret"],
            "autorisation": "chaque action exige l'accord d'une personne ; ce module n'en exécute aucune",
            "execute": False,
        }
    )


def preserve(root, report, target):
    """Dossier de preuves neuf : rapport masqué et empreintes des fichiers lus. Les originaux restent."""
    digests = {}
    for name in report["fichiers_lus"]:
        path = Path(root) / name
        try:
            digests[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            digests[name] = "illisible"
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name) / "preuves"
        folder.mkdir()
        rows = [{"fichier": k, "empreinte": v} for k, v in digests.items()]
        for title, data in (("incident", report), ("fichiers", rows)):
            text = json.dumps(data, ensure_ascii=False, indent=1)
            (folder / f"{title}.json").write_text(text, encoding="utf-8")
        return evidence.export(folder, target)


def exercise():
    """Exercice de bout en bout sur un compte et un paquet fictifs, dans un dossier temporaire."""
    marker = "Zq7" + "fAkE0" * 5
    steps = []

    def check(name, ok):
        steps.append({"etape": name, "statut": "PASS" if ok else "FAIL"})

    with tempfile.TemporaryDirectory() as name:
        root, home = Path(name) / "projet", Path(name) / "compte"
        site = root / ".venv/lib/python3.12/site-packages/dsig_exercice_fictif-1.0.0.dist-info"
        site.mkdir(parents=True)
        (root / ".venv/pyvenv.cfg").write_text("version = 3.12.0\n", "utf-8")
        (site / "METADATA").write_text(
            "Metadata-Version: 2.1\nName: dsig-exercice-fictif\nVersion: 1.0.0\n", "utf-8"
        )
        (root / "requirements.txt").write_text("dsig-exercice-fictif==1.0.0\n", "utf-8")
        (root / ".env").write_text(f"API_TOKEN={marker}\n", "utf-8")
        (home / ".aws").mkdir(parents=True)
        (home / ".aws/credentials").write_text(f"aws_secret_access_key = {marker}\n", "utf-8")
        before = {x: x.read_bytes() for x in Path(name).rglob("*") if x.is_file()}
        entry = {
            "id": "pypi/dsig-exercice-fictif",
            "ecosysteme": "pypi",
            "nom": "dsig-exercice-fictif",
            "versions": "1.0.0",
            "statut": quarantine.BLOCKED,
            "malveillant": True,
            "avis": ["EXERCICE"],
            "sha256": [],
        }
        registry = {"schema": 1, "entrees": [entry]}
        report = assess(root, registry, home, {"FICTIF_TOKEN": marker}, user=True)
        row = report["entrees"][0]
        check("détection dans le manifeste et l'environnement", row["presence"] == INSTALLED)
        check("gravité CRITICAL", report["gravite"] == "CRITICAL")
        todo = plan(report, registry)
        ready = todo["contenir"] and todo["renouveler_si_confirme"] and todo["reconstruire"]
        check("plan complet, non exécuté", bool(ready) and todo["execute"] is False)
        index = preserve(root, report, Path(name) / "preuves")
        bad = evidence.verify(Path(name) / "preuves")
        check("preuves exportées et contrôlées", len(index) == 2 and not bad)
        said = json.dumps([report, todo]) + "".join(
            x.read_text("utf-8") for x in (Path(name) / "preuves").iterdir()
        )
        check("aucune valeur de secret fictif dans les sorties", marker not in said)
        check("aucun fichier modifié ni supprimé", all(k.read_bytes() == v for k, v in before.items()))
        clean = assess(root, registry | {"entrees": []}, home, {}, user=True)
        check("périmètre sain classé INFORMATIONAL", clean["gravite"] == LEVELS[0])
    return {"simule": True, "conforme": all(x["statut"] == "PASS" for x in steps), "etapes": steps}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="dsig incidents", description=__doc__)
    parser.add_argument("action", choices=["assess", "plan", "preserve", "exercise"])
    parser.add_argument("dossier", nargs="?", type=Path, help="destination neuve des preuves")
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--utilisateur", action="store_true", help="lire aussi les environnements du compte")
    args = parser.parse_args(argv)
    if args.action == "preserve" and not args.dossier:
        parser.error("preserve demande un dossier de destination")
    try:
        if args.action == "exercise":
            data = exercise()
            print(json.dumps(data, ensure_ascii=False, indent=1))
            return int(not data["conforme"])
        registry = quarantine.current()
        data = report = assess(args.root, registry, user=args.utilisateur)
        if args.action == "plan":
            data = plan(report, registry)
        if args.action == "preserve":
            data = {"gravite": report["gravite"], "preuves": preserve(args.root, report, args.dossier)}
    except (OSError, ValueError, evidence.ExportBlocked) as error:
        print(redact(error), file=sys.stderr)
        return 2
    print(json.dumps(data, ensure_ascii=False, indent=1))
    if LEVELS.index(report["gravite"]) >= LEVELS.index("MEDIUM"):
        return 1
    return 0 if report["complet"] else 2


if __name__ == "__main__":
    sys.exit(main())
