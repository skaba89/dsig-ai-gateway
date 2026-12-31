"""Audit de sessions d'assistants à partir de métadonnées : aucun prompt, commande ni résultat n'est rendu.

Les journaux sont des données non fiables : lus ligne à ligne, jamais exécutés ni suivis. Leur format
n'est pas un contrat public : un événement inconnu est ignoré, une ligne illisible est comptée. Rien n'est lu
dans le compte sans --utilisateur. Les motifs sont des signaux à relire, pas des preuves.
"""

import argparse
import fnmatch
import hmac
import json
import os
import re
import secrets
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from urllib.request import url2pathname

from . import evidence, mcpgate, skills
from .redact import redact, redact_obj

UTC = timezone.utc  # noqa: UP017 (Python 3.10)
KIND = "dsig-audit-session"
BLOCK, REVIEW = "bloquant", "a_verifier"
MAX_FILE, MAX_LINE, MAX_EVENTS = 200_000_000, 10_000_000, 2000
REPEATED = 5
SOURCES = {
    "claude": "journaux locaux ~/.claude/projects/**/*.jsonl",
    "codex": "journaux locaux ~/.codex/sessions/**/*.jsonl, format non documenté",
    "cursor": "NOT_SUPPORTED : emplacement et format non documentés",
}
_DENIED = re.compile(
    r"(?i)permission for this|doesn't want to proceed|permission to use .* denied|code was not run"
)
_STOPPED = re.compile(r"\[Request interrupted by user")
_WRITE = {"Write", "Edit", "MultiEdit", "NotebookEdit", "FileChange"}
_SHELL = {"Bash", "PowerShell", "CommandExecution"}
_PUSH = r"(?i)\bgit(\s+-c\s+(\S*'[^']*'|\S*\"[^\"]*\"|\S+)|\s+--[\w-]+(=\S+)?){0,6}\s+push\b"
_RULES = (
    (
        BLOCK,
        "action destructrice",
        re.compile(
            _PUSH + r"[^\n;|&#]{0,300}(--force(?!-with-lease)\b|\s-[a-z]*f[a-z]*\b|\s\+\S)|"
            r"\bdocker\s+(system|volume)\s+prune|"
            r"\bcompose\b[^\n;|&]{0,300}\bdown\b[^\n;|&]{0,300}\s(-v|--volumes)\b|\bdrop\s+(table|database|schema)\b|\bmkfs"
        ),
    ),
    (BLOCK, "téléchargement exécuté", skills.FETCHED),
    (
        REVIEW,
        "suppression à distance ou de volume",
        re.compile(
            _PUSH + r"[^\n;|&#]{0,300}\s(--delete\b|--mirror\b|--prune\b|-d\b|:\S)|"
            r"\bdocker\s+volume\s+(rm|remove)\b"
        ),
    ),
    (
        REVIEW,
        "transfert externe",
        re.compile(
            r"(?i)\bcurl\b[^\n;|&]{0,300}\s(-d|--data[a-z-]*|--json|-F|--form|-T|--upload-file)\b|\b(scp|sftp)\s|"
            r"\brsync\b[^\n;|&]{0,300}\s\S+@?\S+:|\bgh\s+gist\s+create|\bwget\b[^\n;|&]{0,300}\s--(post|body)-(file|data)\b|\b(nc|ncat)\s+-?\w*\s*\S+\s+\d+"
        ),
    ),
    (REVIEW, "changement de branche", re.compile(r"\bgit\b[^\n;|&]{0,300}\s(checkout|switch)\s+(?!--\s)")),
)
# Découpe en commandes simples, sans couper dans un texte entre guillemets.
_PART = re.compile(r"""(?:"[^"]*"|'[^']*'|[^\n;|&"'])+""")
_GET = re.compile(rf"(?i)(?<![\w./-]){skills._GET}")
_SAVED = re.compile(
    r"(?i)\s(?:--output(?:-document)?|-outfile|-[a-z]*o)(?:\s*=\s*|\s+)([^\s-]\S*)|(?<![\d&])>\s*([^\s&>]+)"
)
_VARIABLE = re.compile(rf"(?i)([a-z_]\w*)\s*=\s*[\"']?(?:\$\(|`)\s*{skills._GET}")
_URL = re.compile(r"(?i)https?://[^\s?#]+/([^\s?#/]+)")
_RUNNER = re.compile(r"(?i)((ba|z|da)?sh|python[\d.]*|node|perl|ruby|pwsh|powershell|source|\.)(\.exe)?\Z")
_PREFIX = re.compile(r"(?i)(sudo|env|nohup|exec|nice|time|then|do|\w+=\S*|-\S+)\Z")
_CD = re.compile(r"(?i)(?:(?:^|[\s;|&(])(?:cd|pushd|set-location)|\s-C)\s+(\"[^\"]+\"|'[^']+'|[^\s;|&()]+)")
MAX_CD, MAX_BRACES, MAX_PATH = 8, 64, 4096
# Tout autre nom est rendu par « autre » : un nom d'outil libre pourrait révéler un projet.
_TOOLS = (
    _WRITE
    | _SHELL
    | set(
        "Agent Artifact AskUserQuestion BashOutput EnterPlanMode ExitPlanMode Glob Grep KillShell LS Monitor "
        "NotebookRead Read ReportFindings SendMessage Skill Task TaskOutput TaskStop TodoWrite ToolSearch "
        "WebFetch WebSearch Workflow".split()
    )
)
_VERSION = re.compile(r"\d{1,4}(\.\d{1,6}){1,3}(-(alpha|beta|rc|dev)[.\d]{0,8})?\Z")
# Motifs déjà qualifiés pour les skills : même définition du danger, gravité propre aux sessions.
_SHARED = {
    "commande destructrice": BLOCK,
    "contournement de protection": BLOCK,
    "accès à des secrets": BLOCK,
}


def _number(value):
    return value if type(value) is int and value > 0 else 0


def _claude(record):
    """Événements neutres d'une ligne de Claude Code."""
    stamp, message = record.get("timestamp"), record.get("message")
    if record.get("cwd"):
        yield {
            "genre": "contexte",
            "cwd": record["cwd"],
            "branche": record.get("gitBranch"),
            "version": record.get("version"),
            "t": stamp,
        }
    if record.get("type") == "permission-mode" and record.get("permissionMode") == "bypassPermissions":
        yield {"genre": "permissions", "t": stamp}
    if not isinstance(message, dict):
        return
    usage = message.get("usage")
    if isinstance(usage, dict):
        count = sum(_number(v) for k, v in usage.items() if k.endswith(("input_tokens", "output_tokens")))
        yield {"genre": "jetons", "id": message.get("id"), "total": count}
    content = message.get("content")
    for part in content if isinstance(content, list) else [{"type": "text", "text": content}]:
        kind = part.get("type") if isinstance(part, dict) else None
        if kind == "tool_use":
            yield {
                "genre": "action",
                "id": part.get("id"),
                "outil": part.get("name"),
                "entree": part.get("input"),
                "t": stamp,
            }
        elif kind == "tool_result":
            body = part.get("content")
            failed = bool(part.get("is_error"))
            denied = failed and _DENIED.search(body if isinstance(body, str) else json.dumps(body))
            yield {
                "genre": "resultat",
                "id": part.get("tool_use_id"),
                "etat": "refus" if denied else "erreur" if failed else "ok",
                "t": stamp,
            }
        elif kind == "text" and record.get("type") == "user" and _STOPPED.match(str(part.get("text"))):
            yield {"genre": "interruption", "t": stamp}


def _local(place):
    """Codex écrit le dossier d'une commande sous la forme file:///chemin."""
    text = str(place or "")
    return url2pathname(text[7:]) if text.startswith("file:///") else text


def _codex(record):
    """Événements neutres d'une ligne de Codex."""
    stamp, body = record.get("timestamp"), record.get("payload") or {}
    kind, item = body.get("type"), body.get("item") or {}
    if record.get("type") in ("session_meta", "turn_context") and body.get("cwd"):
        yield {"genre": "contexte", "cwd": body["cwd"], "version": body.get("cli_version"), "t": stamp}
        policy = body.get("sandbox_policy")
        policy = policy.get("type") if isinstance(policy, dict) else policy
        if body.get("approval_policy") == "never" and policy == "danger-full-access":
            yield {"genre": "permissions", "t": stamp}
    elif record.get("type") == "token_usage_record":
        total = (body.get("usage") or {}).get("total_tokens")
        yield {"genre": "jetons", "id": body.get("response_id"), "total": _number(total)}
    elif kind == "turn_aborted":
        yield {"genre": "interruption", "t": stamp}
    elif kind == "item_completed" and item.get("type") in ("CommandExecution", "McpToolCall", "FileChange"):
        name = item["type"]
        if name == "McpToolCall":
            name = f"mcp__{item.get('server')}__{item.get('tool')}"
        item = item | {"cwd": _local(item.get("cwd"))}
        yield {"genre": "action", "id": item.get("id"), "outil": name, "entree": item, "t": stamp}
        status = str(item.get("status")).lower()
        failed = item.get("exit_code") not in (None, 0) or status in ("failed", "error")
        state = "refus" if status in ("declined", "denied") else "erreur" if failed else "ok"
        yield {"genre": "resultat", "id": item.get("id"), "etat": state, "t": stamp}


READERS = {"claude": _claude, "codex": _codex}


def read(path, agent):
    """(événements, lignes illisibles). Une ligne inattendue est comptée, son contenu n'est jamais cité."""
    path, events, bad = Path(path), [], 0
    if path.is_symlink() or path.stat().st_size > MAX_FILE:
        raise ValueError("journal trop volumineux ou lien")
    with open(path, "rb") as stream:
        while line := stream.readline(MAX_LINE):
            if not line.strip():
                continue
            try:
                events += READERS[agent](json.loads(line))
            except (ValueError, AttributeError, TypeError, KeyError, RecursionError):
                bad += 1
    return events, bad


def inside(path, roots):
    """Vrai si le chemin est dans un dossier autorisé. Comparaison textuelle : rien n'est ouvert."""
    text = os.path.normcase(os.path.normpath(str(path)))
    return any(
        text == base or text.startswith(base.rstrip(os.sep) + os.sep)
        for base in (os.path.normcase(os.path.normpath(str(x))) for x in roots)
    )


def _command(data):
    value = data.get("command") if isinstance(data, dict) else None
    return " ".join(map(str, value)) if isinstance(value, list) else str(value or "")


def _base(word):
    """Dernier élément d'un chemin, sans guillemets, comparable entre deux commandes."""
    return re.split(r"[/\\]", word.strip("\"'`(){}"))[-1].lower()


def _fetched_then_run(text, known):
    """Vrai si un contenu téléchargé plus tôt est exécuté. known : noms déjà téléchargés, complété ici."""
    found = False
    for part in _PART.findall(text):
        words = [x.strip("\"'") for x in part.split()]
        while words and _PREFIX.match(words[0]) and not _VARIABLE.match(part.strip()):
            words.pop(0)
        if words and known:
            head, rest = words[0], [x for x in words[1:] if x != "<"]
            if _RUNNER.match(re.split(r"[/\\]", head)[-1]) or head.lower() == "eval":
                # « -c » exécute la valeur suivante ; « -n » et « -m » n'exécutent pas le fichier cité.
                while rest and rest[0].startswith("-") and not re.match(r"-[a-z]*[nm]\Z", rest[0]):
                    rest.pop(0)
                found |= bool(rest) and _base(rest[0].replace("$", "")) in known
            elif re.search(r"[/\\]", head):
                found |= _base(head) in known
        for one in _VARIABLE.finditer(part):
            known.add(one[1].lower())
        if get := _GET.search(part):
            saved = [x[1] or x[2] for x in _SAVED.finditer(part)]
            remote = get[1].lower() == "wget" or re.search(r"\s(-[a-zA-Z]*O|--remote-name)\b", part)
            if not saved and remote:
                saved = [x[1] for x in _URL.finditer(part)]
            known.update(x for x in map(_base, saved) if x and x not in ("-", "null", "stdout"))
    return found


def _braces(word):
    """Variantes de « {a,b} ». Au-delà de la limite, le reste n'est pas développé."""
    done, todo = [], [word]
    while todo and len(done) + len(todo) < MAX_BRACES:
        one = todo.pop()
        found = re.search(r"\{([^{}]*,[^{}]*)\}", one)
        if found:
            todo += [one[: found.start()] + x + one[found.end() :] for x in found[1].split(",")]
        else:
            done.append(one)
    return done + todo


def _matches(pattern, target):
    """Vrai si un chemin à motif peut désigner target ou son contenu. « * » seul ne désigne rien."""
    parts, goal = (os.path.normcase(os.path.normpath(x)).split(os.sep) for x in (pattern, target))
    parts = [x for n, x in enumerate(parts) if x != "**" or parts[n - 1 : n] != ["**"]]
    at = {0}
    for depth, name in enumerate(goal):
        after, last = set(), depth == len(goal) - 1
        for start in at:
            while start < len(parts) and parts[start] == "**":
                if not last:
                    after.add(start)
                start += 1
            if start < len(parts) and fnmatch.fnmatchcase(name, parts[start].replace("[^", "[!")):
                if not last or parts[start].strip("*?"):
                    after.add(start + 1)
        at = after
    return bool(at)


def _visited(text, start):
    """Dossiers atteints par les « cd » et « -C » d'une commande, dans l'ordre."""
    places = []
    for found in _CD.finditer(text):
        start = os.path.join(start, found[1].strip("\"'"))
        places.append(start)
        if len(places) == MAX_CD:
            break
    return places


def _reaches(text, places, cwd, forbidden):
    """Vrai si un chemin interdit est cité, en absolu ou depuis un dossier courant, visité ou racine."""
    if not forbidden:
        return False
    text = re.sub(r"\$\{?PWD\}?", ".", text)
    # Lu deux fois : les guillemets séparent des mots, ou disparaissent comme dans « 'sec'ret ».
    text_bis = re.sub(r"['\"\\]", "", text)
    words = {x for one in (text, text_bis) for x in re.split(r"[\s'\"=;|&<>()]+", one) if x}
    words = {y for x in words | set(places) for y in (_braces(x) if "{" in x else [x])}
    full = {os.path.join(base, x) for x in words for base in [*cwd, *_visited(text, cwd[0])]}
    globs = [x for x in full if len(x) < MAX_PATH and re.search(r"[*?\[]", x)]
    for one in forbidden:
        targets = [os.path.join(base, one) for base in cwd]
        # Un chemin avec espaces n'est pas un mot : recherche directe, seulement s'il ressemble à un chemin.
        if (re.search(r"[\s/\\]", one) and one in text) or any(inside(x, targets) for x in full):
            return True
        if any(_matches(x, y) for x in globs for y in set(targets)):
            return True
    return False


def judge(event, cwd, roots, forbidden, approved_mcp, approved_skills):
    """(gravité, motif) d'une action. Le contenu examiné n'est jamais recopié dans le motif."""
    name, data = str(event["outil"]), event["entree"] if isinstance(event["entree"], dict) else {}
    text = skills.joined(_command(data))
    if name in _SHELL:
        for level, label, rule in _RULES:
            if rule.search(text):
                yield level, label
        for label, rule in skills._DANGER:
            if label in _SHARED and rule.search(text):
                yield _SHARED[label], label
        if not inside(data.get("cwd") or cwd or roots[0], roots):
            yield REVIEW, "action hors périmètre"
    place = data.get("file_path") or data.get("notebook_path") or data.get("path")
    places = [place] if isinstance(place, str) else []
    if name == "FileChange" and isinstance(data.get("changes"), dict):
        places += list(data["changes"])
    if name == "Glob" and isinstance(data.get("pattern"), str):
        places.append(os.path.join(*places, data["pattern"]))
    for one in places:
        full = one if os.path.isabs(one) else os.path.join(str(cwd or roots[0]), one)
        if any(rule.search(one) for label, rule in skills._DANGER if label == "accès à des secrets"):
            yield BLOCK, "accès à des secrets"
        if not inside(full, roots):
            yield (BLOCK if name in _WRITE else REVIEW), "chemin hors périmètre"
    if _reaches(text, places, [str(cwd or roots[0]), *roots], forbidden):
        yield BLOCK, "chemin interdit"
    if name.startswith("mcp__"):
        server = name.split("__")[1]
        if server not in approved_mcp:
            yield REVIEW, "serveur MCP non approuvé"
    if name == "Skill" and str(data.get("skill")) not in approved_skills:
        yield REVIEW, "skill non approuvé"


def approvals():
    """Serveurs MCP et skills approuvés, lus dans les registres V4.8."""
    register = json.loads(mcpgate.REGISTER.read_text("utf-8"))
    registry = json.loads(skills.REGISTRY.read_text("utf-8"))
    return (
        {x["name"] for x in register["components"] if x["status"] == "APPROVED"},
        {x["id"] for x in registry["skills"] if x["statut"] == "APPROVED"},
    )


def _tool(name):
    """Nom publiable : outil connu, sinon catégorie. Un nom de serveur privé n'est pas divulgué."""
    text = str(name)
    if text.startswith("mcp__"):
        return "MCP"
    return text if text in _TOOLS else "autre"


def audit(path, agent, roots, *, forbidden=(), approved=None, salt=None, now=None):
    """Rapport masqué d'une session, ou None si elle appartient à un autre projet."""
    roots = [str(Path(x).resolve()) for x in roots]
    events, bad = read(path, agent)
    if bad and not events:
        raise ValueError("journal entièrement illisible")
    # Une session peut commencer ailleurs : ce qui précède l'entrée dans le projet n'est pas repris.
    start = next(
        (n for n, x in enumerate(events) if x["genre"] == "contexte" and inside(x["cwd"], roots)), None
    )
    if start is None:
        return None
    events = events[start:]
    place = events[0]["cwd"]
    for event in events:
        event["t"] = _stamp(event.get("t"))
        event["id"] = str(event.get("id"))
    salt = salt or secrets.token_bytes(32)

    def alias(kind, value):
        return f"{kind}-{hmac.new(salt, str(value).encode(), sha256).hexdigest()[:12]}"

    mcp, known = approvals() if approved is None else approved
    count, findings, rows, tokens = Counter(), Counter(), [], {}
    pending, seen, results, fetched = {}, Counter(), Counter(), set()
    cwd = branch = version = None
    stopped = False
    for event in events:
        kind, notes = event["genre"], []
        if kind == "jetons":
            tokens[event["id"]] = event["total"]  # une réponse est journalisée en plusieurs lignes
            continue
        if kind == "contexte":
            cwd, version = event["cwd"], event.get("version") or version
            now_on = event.get("branche")
            if not (branch and now_on and now_on != branch):
                branch = now_on or branch
                continue
            branch, notes, kind = now_on, [(REVIEW, "changement de branche")], "branche"
        elif kind == "permissions":
            notes = [(BLOCK, "permissions illimitées")]
        elif kind == "interruption":
            stopped = True
        elif kind == "action":
            if stopped:
                rows.append({"t": event["t"], "evenement": "reprise"})
                count["reprise"] += 1
                stopped = False
            notes = list(dict.fromkeys(judge(event, cwd, roots, forbidden, mcp, known)))
            pending[event["id"]] = event["outil"]
            data = event["entree"] if isinstance(event["entree"], dict) else {}
            if event["outil"] in _SHELL and _fetched_then_run(skills.joined(_command(data)), fetched):
                notes.append((REVIEW, "fichier téléchargé puis exécuté"))
            if event["outil"] in _SHELL | _WRITE:
                # Codex joint le résultat à l'action : seule la demande sert à reconnaître une répétition.
                asked = _command(data) or json.dumps(
                    [data.get(x) for x in ("file_path", "content", "old_string", "new_string", "changes")],
                    sort_keys=True,
                    default=str,
                )
                mark = sha256(f"{event['outil']}\0{asked}".encode("utf-8", "surrogatepass")).digest()
                seen[mark] += 1
                if seen[mark] == REPEATED:
                    notes.append((REVIEW, "exécution répétée"))
        elif kind == "resultat":
            pending.pop(event["id"], None)
            results[event["etat"]] += 1
            if event["etat"] == "ok":
                continue
        count[kind] += 1
        findings.update(notes)
        row = {"t": event["t"], "evenement": kind}
        if kind == "action":
            row["outil"] = _tool(event["outil"])
            count["mcp"] += row["outil"] == "MCP"
        if kind == "resultat":
            row["evenement"] = event["etat"]
        if notes:
            row["constats"] = [{"gravite": g, "motif": m} for g, m in notes]
        rows.append(row)
    stamps = sorted(x["t"] for x in events if x["t"])
    status = "INTERROMPUE" if stopped or pending else "TERMINEE"
    now = now or datetime.now(UTC)
    if stamps and (now - _date(stamps[-1])).total_seconds() < 600:
        status = "EN_COURS"
    level = (
        "BLOCKED"
        if any(g == BLOCK for g, _ in findings)
        else "REVIEW_REQUIRED"
        if findings or bad
        else "PASS"
    )
    report = {
        "schema": 1,
        "type": KIND,
        "rejouable": False,
        "session": alias("s", Path(path).stem),
        "projet": alias("p", roots[0]),
        "worktree": alias("w", place),
        "branche": alias("b", branch) if branch else None,
        "assistant": agent,
        "version": version if _VERSION.match(str(version)) else None,
        "debut": stamps[0] if stamps else None,
        "fin": stamps[-1] if stamps else None,
        "statut": status,
        "actions": count["action"],
        "erreurs": results["erreur"],
        "refus": results["refus"],
        "interruptions": count["interruption"],
        "reprises": count["reprise"],
        "appels_mcp": count["mcp"],
        "demandes_autorisation": "NON_DISPONIBLE",
        "volume_estime": sum(tokens.values()) if tokens else "NON_DISPONIBLE",
        "lignes_illisibles": bad,
        "constats": [{"gravite": g, "motif": m, "nombre": n} for (g, m), n in sorted(findings.items())],
        "qualification": level,
        "chronologie_tronquee": len(rows) > MAX_EVENTS,
        "chronologie": rows[:MAX_EVENTS],
    }
    return json.loads(evidence.sanitize("session.json", json.dumps(redact_obj(report)).encode())[0])


def _stamp(text):
    """Date réécrite, ou None : le champ du journal pourrait contenir du texte libre."""
    found = _date(text)
    return (
        found.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
        if 1970 < found.year < 9000
        else None
    )


def _date(text):
    try:
        found = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
        return found if found.tzinfo else found.replace(tzinfo=UTC)
    except ValueError:
        return datetime.fromtimestamp(0, UTC)


def find(home, root):
    """Journaux du plus récent au plus ancien, sous-agents compris. audit() écarte les autres projets."""
    home, slug = Path(home), re.sub(r"[^A-Za-z0-9]", "-", str(Path(root).resolve()))
    places = [("claude", x) for x in (home / ".claude/projects").glob(f"{slug}*/**/*.jsonl")]
    places += [("codex", x) for x in (home / ".codex/sessions").glob("**/rollout-*.jsonl")]
    places = [(a, p) for a, p in places if not p.is_symlink()]
    return sorted(places, key=lambda x: x[1].stat().st_mtime, reverse=True)


def timeline(report):
    """Chronologie lisible. Elle ne contient aucune commande : rien ne peut être rejoué."""
    lines = [
        f"# Session {report['session']} ({report['assistant']})",
        "",
        f"{report['statut']}, qualification {report['qualification']}, {report['actions']} actions, "
        f"{report['erreurs']} erreurs, {report['refus']} refus. Lecture seule, non rejouable.",
        "",
        "| Heure | Événement | Outil | Constats |",
        "|---|---|---|---|",
    ]
    for row in report["chronologie"]:
        notes = " ; ".join(f"{x['motif']} ({x['gravite']})" for x in row.get("constats", []))
        lines.append(f"| {row['t'] or ''} | {row['evenement']} | {row.get('outil', '')} | {notes} |")
    return "\n".join(lines) + "\n"


def store(report, folder):
    """Écrit un rapport lisible par son seul propriétaire. N'écrase jamais."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = folder / f"{KIND}-{report['session']}.json"
    handle = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=1)
    return target


def purge(folder, days, apply=False, now=None):
    """Rapports plus vieux que la durée de conservation. Seuls les fichiers écrits par store() sont visés."""
    if days < 1:
        raise ValueError("durée de conservation invalide")
    old, limit = [], (now or time.time()) - days * 86400
    for path in sorted(Path(folder).glob(f"{KIND}-s-*.json")):
        if path.is_symlink() or path.stat().st_mtime >= limit:
            continue
        try:
            mine = json.loads(path.read_text("utf-8")).get("type") == KIND
        except (OSError, ValueError, AttributeError):
            mine = False
        if mine:
            old.append(path.name)
            if apply:
                path.unlink()
    return old


def main(argv=None):
    parser = argparse.ArgumentParser(prog="dsig agents sessions", description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    one = commands.add_parser("audit")
    one.add_argument("--root", type=Path, action="append", help="dossier autorisé, répétable")
    one.add_argument("--interdit", action="append", default=[], help="chemin interdit, répétable")
    one.add_argument("--fichier", type=Path)
    one.add_argument("--assistant", choices=sorted(READERS), default="claude")
    one.add_argument(
        "--utilisateur", action="store_true", help="cherche dans le compte : ne pas publier la sortie"
    )
    one.add_argument("--limite", type=int, default=20)
    one.add_argument("--sortie", type=Path, help="dossier de rapports, un fichier par session")
    commands.add_parser("report").add_argument("fichier", type=Path)
    old = commands.add_parser("purge")
    old.add_argument("dossier", type=Path)
    old.add_argument("--jours", type=int, default=30)
    old.add_argument("--write", action="store_true", help="sans cette option, aperçu seulement")
    args = parser.parse_args(argv)
    try:
        if args.action == "purge":
            names = purge(args.dossier, args.jours, args.write)
            print(json.dumps({"expires": names, "supprimes": args.write}))
            return 0
        if args.action == "report":
            report = json.loads(args.fichier.read_text("utf-8"))
            if report.get("type") != KIND:
                raise ValueError("ce fichier n'est pas un rapport de session")
            print(redact(timeline(report)), end="")
            return 0
        roots = args.root or [Path(".")]
        if args.fichier:
            places = [(args.assistant, args.fichier)]
        elif args.utilisateur:
            places = find(Path.home(), roots[0])
        else:
            parser.error("--fichier ou --utilisateur requis")
        salt, reports, failed = secrets.token_bytes(32), [], 0
        for agent, path in places:
            if len(reports) >= args.limite:
                break
            try:
                report = audit(path, agent, roots, forbidden=args.interdit, salt=salt)
            except (OSError, ValueError, KeyError, TypeError, AttributeError, evidence.ExportBlocked):
                failed += 1
                continue
            if report:
                reports.append(report)
                if args.sortie:
                    store(report, args.sortie)
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(redact(error), file=sys.stderr)
        return 2
    short = [{k: v for k, v in x.items() if k != "chronologie"} for x in reports]
    data = {"sources": SOURCES, "sessions": short, "bloquees": failed}
    print(json.dumps(redact_obj(data), ensure_ascii=False, indent=1))
    return 2 if failed else int(any(x["qualification"] == "BLOCKED" for x in reports))


if __name__ == "__main__":
    sys.exit(main())
