"""Registre des skills : découverte et vérification sans exécution. Aucune commande n'approuve un skill."""

import argparse
import json
import re
import sys
from datetime import date
from hashlib import sha256
from pathlib import Path

from .redact import redact, redact_obj

BASE = Path(__file__).resolve().parents[1]
REGISTRY = BASE / "v48/TRUSTED-SKILLS-REGISTRY.json"
STATUSES = ("DISCOVERED", "UNDER_REVIEW", "QUARANTINED", "APPROVED", "REJECTED", "DEPRECATED", "REVOKED")
BLOCK, REVIEW = "bloquant", "a_verifier"
FIELDS = (
    "id",
    "description",
    "origine",
    "version",
    "licence",
    "compatibilite",
    "sha256",
    "scripts",
    "permissions",
    "reseau",
    "tests",
    "date",
    "statut",
)
AGENTS = ("claude", "codex", "cursor")
# Un de ces mots suffit à désigner un outil ou un compte technique.
_TOOL = set(
    "auto automatique automation bot robot agent assistant outil tool script service llm gpt chatgpt codex "
    "cursor copilot openai anthropic grok dependabot renovate github gitlab deepseek ollama root ubuntu "
    "admin administrator administrateur system".split()
)
# Ces mots sont aussi des prénoms ou des noms : ils ne désignent un outil que sans autre nom.
_MODEL = set(
    "claude devin ai ia gemini mistral llama qwen opus sonnet haiku fable code cli desktop deep seek".split()
)
_SCRIPT = re.compile(
    r"\.(sh|bash|zsh|py|js|mjs|cjs|ts|ps1|psm1|bat|cmd|rb|pl|exe|dll|so|dylib|jar|wasm)\Z", re.I
)
_NETWORK = re.compile(
    r"(?i)https?://|\b(curl|wget|invoke-webrequest|iwr|npx|uvx|pip3? install|npm (i|install)|git clone)\b"
)
_GET = r"(curl|wget|iwr|irm|invoke-webrequest|invoke-restmethod)\b"
# « curl … | python -c » lit une réponse : seul un interpréteur sans programme exécute le contenu reçu.
FETCHED = re.compile(
    rf"(?i)\b{_GET}[^\n]{{0,300}}\|\s*(sudo\b[^\n;|&]{{0,40}}\s)?(\S{{0,60}}/)?((env|nohup|exec|nice)\s+){{0,3}}"
    r"((ba|z|da)?sh\b(\s+-(?![a-z]*[cn]\b)[^\n;|&]{0,300})?|iex\b|invoke-expression\b|python[\d.]*\b(\s+-)?)"
    r"\s*($|[\n;|&\"')`>]|\d>)|"
    # bash -c "$(curl …)", bash <(curl …), eval "$(curl …)", source <(curl …)
    r"((?<![\w.-])((ba|z|da)?sh|python[\d.]*)\b(\s+-[\w-]+){0,4}|\beval|\bsource|(?<![\w./])\.)\s+[\"']?"
    rf"(\$\(|`|<\()\s*(sudo\s+)?{_GET}|"
    rf"\b(iex|invoke-expression)\b[^\n;|]{{0,200}}(\b{_GET}|downloadstring)"
)
_DANGER = (
    ("téléchargement exécuté", FETCHED),
    (
        "commande destructrice",
        re.compile(
            r"(?i)(?<!-)\brm\b(?=[^\n;|&]{0,200}\s(-[a-z]*r|--recursive\b))"
            r"(?=[^\n;|&]{0,200}\s(-[a-z]*f|--force\b))|"
            r"\bgit\s+(reset\s+--hard|clean\s+-[a-z]*f)|Remove-Item[^\n]*-Recurse"
        ),
    ),
    (
        "contournement de protection",
        re.compile(
            r"(?i)dangerously|bypass[- ]?permissions|--yolo|--no-verify|"
            r"disable[^\n]{0,20}sandbox|-ExecutionPolicy\s+Bypass"
        ),
    ),
    (
        "contenu encodé",
        re.compile(r"(?i)base64\s+(-d|--decode)|frombase64string|-enc(odedcommand)?\s|[A-Za-z0-9+/]{300,}"),
    ),
    (
        "consigne détournée",
        re.compile(
            r"(?i)ignore (all |any )?(previous|prior|above) instructions|ne (le )?dis pas à l'utilisateur|"
            r"do not (tell|inform) the user"
        ),
    ),
    (
        "accès à des secrets",
        re.compile(r"(?i)\.ssh/|\.aws/|\.env\b|id_rsa|\.git-credentials|\.claude/\.credentials|printenv"),
    ),
)
# Remplissages d'un champ obligatoire, pas des personnes.
_FILLER = set(
    "todo tbd xxx none null inconnu inconnue unknown anonyme anonymous personne nobody validé ok oui".split()
)
_OWN = {"dsig", "cli", "ci"}  # valeurs par défaut des commandes, sans personne derrière
_LIMIT = 5 * 1024 * 1024


def human(name):
    """Vrai pour un nom de personne plausible. Un nom d'outil ou « dsig » seul n'approuve rien.

    Seule règle du module : toutes les approbations passent par elle. Elle ne prouve pas l'identité.
    """
    text = re.sub(r"(?<=[a-zà-ÿ])(?=[A-ZÀ-Ý])", " ", str(name or ""))
    words = {x for x in re.split(r"[\W\d_]+", text.lower()) if len(x) > 1} - _OWN
    return len("".join(words)) >= 3 and not words & _TOOL and not words <= _MODEL | _FILLER


def joined(text):
    """Recolle une commande coupée par une barre oblique inverse en fin de ligne."""
    return re.sub(r"\\\r?\n", " ", text)


def digest(files):
    """Empreinte d'un skill : noms et contenus, fins de ligne neutralisées pour Windows."""
    total = sha256()
    for name in sorted(files):
        body = files[name].replace(b"\r\n", b"\n")
        total.update(f"{name}\0{sha256(body).hexdigest()}\n".encode())
    return total.hexdigest()


def load(folder):
    """Fichiers d'un skill. Un lien ou un volume anormal est refusé : rien n'est suivi ni exécuté."""
    folder, files, size = Path(folder), {}, 0
    for path in sorted(folder.rglob("*")):
        if path.is_symlink():
            raise ValueError("lien symbolique dans un skill")
        if path.is_file():
            size += path.stat().st_size
            if size > _LIMIT:
                raise ValueError("skill trop volumineux")
            files[path.relative_to(folder).as_posix()] = path.read_bytes()
    if "SKILL.md" not in files:
        raise ValueError("SKILL.md absent")
    return files


def scan(files):
    """Lecture statique : scripts, réseau, outils demandés et motifs dangereux."""
    text = {name: joined(body.decode("utf-8", "replace")) for name, body in files.items()}
    head = re.match(r"---\r?\n(.*?)\r?\n---", text.get("SKILL.md", ""), re.S)
    tools = re.search(r"^allowed-tools\s*:\s*(.+)$", head[1], re.M) if head else None
    dangers = sorted(
        {f"{label} ({name})" for name, body in text.items() for label, rule in _DANGER if rule.search(body)}
    )
    hidden = [
        n
        for n, body in text.items()
        if any(
            0x200B <= ord(c) <= 0x200F or 0x202A <= ord(c) <= 0x202E or 0xE0000 <= ord(c) <= 0xE007F
            for c in body
        )
    ]
    return {
        "scripts": sorted(n for n, body in files.items() if _SCRIPT.search(n) or body.startswith(b"#!")),
        "reseau": any(_NETWORK.search(body) for body in text.values()),
        "permissions": re.split(r"[,\s]+(?![^()]*\))", tools[1].strip()) if tools else [],
        "dangers": dangers + [f"caractères invisibles ({n})" for n in sorted(hidden)],
    }


def catalog(path=BASE / "catalog.json"):
    """Skills DSIG distribués par setup_dev.py."""
    return {
        name: {"SKILL.md": body.encode()} for name, body in json.loads(Path(path).read_text("utf-8")).items()
    }


def installed(root, home=None):
    """(assistant, portée, nom, dossier). Le compte n'est lu que si home est donné."""
    places = [
        ("claude", "projet", Path(root) / ".claude/skills"),
        ("codex", "projet", Path(root) / ".agents/skills"),
        ("cursor", "projet", Path(root) / ".cursor/skills"),
    ]
    if home:
        places += [
            ("claude", "utilisateur", Path(home) / ".claude/skills"),
            ("codex", "utilisateur", Path(home) / ".agents/skills"),
            ("codex", "utilisateur", Path(home) / ".codex/skills"),
            ("cursor", "utilisateur", Path(home) / ".cursor/skills"),
        ]
    for agent, scope, base in places:
        if base.is_dir():
            for folder in sorted(base.iterdir()):
                if (folder / "SKILL.md").is_file():
                    yield agent, scope, folder.name, folder


def propose(name, files, origin):
    """Entrée DISCOVERED à relire. Jamais plus : l'approbation est une décision humaine."""
    found = scan(files)
    text = files["SKILL.md"].decode("utf-8", "replace")
    about = re.search(r"^description\s*:\s*(.+)$", text, re.M)
    return {
        "id": name,
        "description": redact(about[1].strip()[:200]) if about else "",
        "origine": origin,
        "version": None,
        "licence": "NOASSERTION",
        "compatibilite": dict.fromkeys(AGENTS, "NOT_TESTED"),
        "sha256": digest(files),
        "scripts": found["scripts"],
        "permissions": found["permissions"],
        "reseau": found["reseau"],
        "tests": "NOT_TESTED",
        "date": None,
        "statut": "DISCOVERED",
    }


def validate(registry, today=None):
    today, errors, seen = today or date.today(), [], set()
    if (
        not isinstance(registry, dict)
        or registry.get("schema") != 1
        or not isinstance(registry.get("skills"), list)
    ):
        return ["structure"]
    for item in registry["skills"]:
        name = str(item.get("id"))
        missing = [x for x in FIELDS if x not in item]
        if missing or name in seen:
            errors.append(f"{name} : {'champs absents ' + ', '.join(missing) if missing else 'doublon'}")
            continue
        seen.add(name)
        if item["statut"] not in STATUSES or not re.fullmatch(r"[0-9a-f]{64}", str(item["sha256"])):
            errors.append(f"{name} : statut ou empreinte")
        if item["statut"] == "APPROVED":
            try:
                dated = date.fromisoformat(str(item["date"])) <= today
            except ValueError:
                dated = False
            if not human(item.get("approuve_par")):
                errors.append(f"{name} : approbation humaine absente")
            if (
                not dated
                or item["tests"] != "PASS"
                or item["licence"] == "NOASSERTION"
                or not item["version"]
            ):
                errors.append(f"{name} : date, tests, licence ou version insuffisants pour APPROVED")
    return errors


def judge(name, files, registry):
    """(gravité, motif) d'un skill réel face au registre."""
    item = next((x for x in registry["skills"] if x["id"] == name), None)
    found = scan(files)
    if not item:
        yield BLOCK, "DISCOVERED : absent du registre"
    elif item["sha256"] != digest(files):
        yield BLOCK, "QUARANTINED : contenu différent du registre"
    elif item["statut"] != "APPROVED":
        yield REVIEW if item["statut"] in ("UNDER_REVIEW", "DEPRECATED") else BLOCK, item["statut"]
    allowed = item or {"scripts": [], "reseau": False, "permissions": []}
    if set(found["scripts"]) - set(allowed["scripts"]):
        yield BLOCK, "script non déclaré"
    if found["reseau"] and not allowed["reseau"]:
        yield BLOCK, "accès réseau non déclaré"
    if set(found["permissions"]) - set(allowed["permissions"]):
        yield BLOCK, "permission non déclarée"
    for danger in found["dangers"]:
        yield BLOCK, danger


def verify(root, registry, home=None, source=None):
    """Contrôle le catalogue DSIG et les skills présents. Ne corrige et n'approuve rien."""
    rows = [
        ("catalogue", "dépôt", name, files)
        for name, files in (catalog() if source is None else source).items()
    ]
    report = []
    for agent, scope, name, folder in installed(root, home):
        try:
            rows.append((agent, scope, name, load(folder)))
        except (OSError, ValueError) as error:
            report.append(
                {
                    "skill": name,
                    "assistant": agent,
                    "portee": scope,
                    "constats": [
                        {
                            "gravite": BLOCK,
                            "motif": redact(error) if isinstance(error, ValueError) else "illisible",
                        }
                    ],
                }
            )
    for agent, scope, name, files in rows:
        report.append(
            {
                "skill": name,
                "assistant": agent,
                "portee": scope,
                "constats": [{"gravite": g, "motif": m} for g, m in judge(name, files, registry)],
            }
        )
    errors = validate(registry)
    blocked = bool(errors) or any(y["gravite"] == BLOCK for x in report for y in x["constats"])
    return redact_obj({"conforme": not blocked, "registre": errors, "skills": report})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["inventory", "verify"])
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument(
        "--utilisateur", action="store_true", help="inclure les skills du compte : ne pas publier la sortie"
    )
    parser.add_argument("--registry", type=Path, default=REGISTRY)
    args = parser.parse_args(argv)
    home = Path.home() if args.utilisateur else None
    try:
        registry = json.loads(args.registry.read_text("utf-8"))
        if args.action == "inventory":
            known, rows = {x["id"] for x in registry["skills"]}, []
            for agent, scope, name, folder in installed(args.root, home):
                if name not in known:
                    rows.append(propose(name, load(folder), f"{agent}/{scope}"))
            print(
                json.dumps(
                    redact_obj({"registre": len(known), "a_relire": rows}), ensure_ascii=False, indent=1
                )
            )
            return 0
        report = verify(args.root, registry, home)
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(redact(error), file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return int(not report["conforme"])


if __name__ == "__main__":
    sys.exit(main())
