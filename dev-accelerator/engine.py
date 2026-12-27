"""Local context selection and CI triage. Run from a trusted checkout root."""
import argparse
import ast
import json
import re
import shutil
import subprocess
import sys
import time
from collections import Counter, deque
from pathlib import Path

CODE = {".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".sh", ".ps1", ".sql", ".css"}
TYPES = CODE | {".md", ".yml", ".yaml", ".toml"}
# Dépendances, sorties générées et dossiers de secrets : jamais lus.
BLOCK = re.compile(
    r"(?i)(^|/)(secrets?|credentials?|private|dist|build|node_modules|venv|vendor|coverage|reports|evidence|"
    r"backups?|__pycache__|certs?|logs?|out|target|fixtures?|\.(?!github/)[^/]*)/|"
    r"(^|/)\.[^/]*$|generated|\.min\.|\.gen\.|[-.]lock\b"
)
# Hors code source, un nom évoquant un secret suffit à écarter le fichier.
BLOCK_DATA = re.compile(r"(?i)secret|credential|password|private|api[_-]?key|(^|/)(keys?|tokens?)\.")
SENSITIVE = re.compile(
    r"(?i)password|passwd|secret|credential|authorization|bearer|private key|"
    r"(api[_-]?key|token|cookie|dsn)[\"']?\s*[:=]|://[^ /]+@|gh[pousr]_|github_pat_|sk-|[\w-]{36,}"
)
# Priorité aux erreurs attestées : une URL de registre peut figurer dans une étape réussie.
# Première règle satisfaite. Chaque cause porte une action utile, pas une simple étiquette.
CAUSES = [
    ("securite", r"leaks found: [1-9]|\bCVE-\d{4}-\d+",
     "Corriger la dépendance ou retirer le secret. Ne pas ajouter d'exception sans revue."),
    ("lint", r"\bSC\d{4}\b|^Found \d+ errors?\.$|Total issues \(by (?:severity|confidence)\)",
     "Corriger l'analyse statique signalée."),
    ("test", r"^=+ .*\b[1-9]\d* (?:failed|errors?)\b|^# fail [1-9]|^\s*[1-9]\d* failed\b|^FAILED tests?/",
     "Reproduire avec les cibles indiquées avant de corriger."),
    ("reseau", r"registry-1\.docker\.io|auth\.docker\.io|Failed to fetch https?://|toomanyrequests",
     "Indice réseau : confirmer la panne externe avant de relancer. Ne pas modifier le code sans preuve."),
    ("seuil", r"\bPARTIAL\b|\"failures\": \[|\bNO-GO\b",
     "Mesure sous le minimum exigé : améliorer le résultat, ne pas abaisser le seuil."),
]
OTHER = "Erreur de script, de configuration ou d'exécution : lire l'extrait."
EXCERPT = 2000
TARGET = re.compile(r"\bFAILED\s+(tests/[\w/-]+\.py)(?:::|\s|$)")
calls = 0


def run(tool, *args, allowed=(0,)):
    global calls
    exe = shutil.which(tool)
    if not exe:
        raise FileNotFoundError(tool)
    calls += 1
    result = subprocess.run([exe, *args], capture_output=True, timeout=120)  # noqa: S603 - fixed CLI, no shell
    if result.returncode not in allowed:
        raise RuntimeError(f"{tool} exited {result.returncode}")
    return result.stdout.decode("utf-8", "replace")


def eligible(name):
    p = Path(name)
    return bool(
        p.suffix in TYPES and not BLOCK.search(name)
        and (p.suffix in CODE or not BLOCK_DATA.search(name))
        and re.fullmatch(r"[\w./-]+", name) and ".." not in p.parts
        and not any(q.is_symlink() for q in (p, *p.parents))
        and p.is_file() and p.stat().st_size <= 256 * 1024
    )


def search(query, files):
    """ripgrep s'il est installé, sinon git grep : Git est déjà requis."""
    if shutil.which("rg"):
        return run("rg", "--no-config", "--no-heading", "--color=never", "-HnF",
                   "--sort", "path", "--", query, *files, allowed=(0, 1))
    return run("git", "-c", "core.quotePath=false", "--literal-pathspecs", "grep", "--no-color", "-InF",
               "-e", query, "--", *files, allowed=(0, 1))


def context(query, budget=4000, omitted=None):
    if not query.strip() or "\n" in query or budget < 1:
        raise ValueError("invalid query or budget")
    files = sorted(n for n in run("git", "ls-files", "-z").split("\0") if eligible(n))
    seen = set()
    lines = []
    omitted = Counter() if omitted is None else omitted
    for i in range(0, len(files), 32):
        for row in search(query, files[i:i+32]).split("\n"):
            row = row.rstrip("\r")  # extraction Windows en CRLF
            path, _, rest = row.partition(":")
            number, _, body = rest.partition(":")
            key = body.strip()
            if not number.isdigit() or not key:
                continue
            if key in seen:
                omitted["duplicate"] += 1
                continue
            if SENSITIVE.search(body) or any(ord(c) < 32 and c != "\t" for c in row):
                omitted["sensitive"] += 1
                continue
            size = len(row.encode()) + 1
            if size > budget:
                omitted["budget"] += 1
                continue
            seen.add(key)
            budget -= size
            lines.append(row + "\n")
    return "".join(lines)


def symbol(query, budget=4000, omitted=None):
    """Locate Python declarations without importing code or printing source lines."""
    parts = query.split(".")
    if budget < 1 or not all(part.isidentifier() for part in parts):
        raise ValueError("expected a Python name or qualified name")
    omitted = Counter() if omitted is None else omitted
    files = sorted(n for n in run("git", "ls-files", "-z").split("\0")
                   if n.endswith(".py") and eligible(n) and not BLOCK_DATA.search(n)
                   and not SENSITIVE.search(n))
    matches = []
    for i in range(0, len(files), 32):
        batch = files[i:i+32]
        if shutil.which("rg"):
            paths = run("rg", "--no-config", "-0lF", "--", parts[-1], *batch, allowed=(0, 1))
        else:
            paths = run("git", "--literal-pathspecs", "grep", "-zlIF", "-e", parts[-1],
                        "--", *batch, allowed=(0, 1))
        hits = {path.replace("\\", "/") for path in paths.split("\0")}
        for name in batch:
            if name not in hits:
                continue
            try:
                tree = ast.parse(Path(name).read_text(encoding="utf-8-sig"))
            except (SyntaxError, UnicodeError, RecursionError, ValueError):
                omitted["unparsed"] += 1
                continue
            stack = [(tree, "")]
            while stack:
                node, parent = stack.pop()
                if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                    parent = f"{parent}.{node.name}" if parent else node.name
                    if parent == query or parent.endswith("." + query):
                        matches.append((name, node.lineno, parent))
                stack.extend((child, parent) for child in ast.iter_child_nodes(node))

    lines = []
    for name, lineno, qualified in sorted(matches):
        line = f"{name}:{lineno}:{qualified}\n"
        if SENSITIVE.search(line):
            omitted["sensitive"] += 1
            continue
        size = len(line.encode())
        if size > budget:
            omitted["budget"] += 1
            continue
        lines.append(line)
        budget -= size
    return "".join(lines)


def failing_part(lines):
    """Sortie de la première étape en échec, sans horodatage, couleur ni script recopié."""
    stamp = re.compile(r"^\ufeff?\d{4}-\d\d-\d\dT[\d:.]+Z |\x1b\[[0-9;]*m")
    clean = [stamp.sub("", x.rstrip("\r\n")) for x in lines]
    end = next((i for i, x in enumerate(clean) if x.startswith("##[error]")), None)
    if end is None:
        return [x for x in clean if x.strip()]
    start = max((i for i in range(end) if clean[i].startswith("##[endgroup]")), default=-1)
    return [x for x in clean[start + 1:end + 1] if x.strip()]


def diagnose(lines):
    part = failing_part(lines)
    text = "\n".join(part)
    found = ((cause, action) for cause, pattern, action in CAUSES if re.search(pattern, text, re.M))
    cause, action = next(found, ("autre", OTHER))
    targets = {m[1] for m in map(TARGET.search, part) if m}
    failed = any(x.startswith("##[error]") for x in part)
    masked = ["[ligne masquée]" if SENSITIVE.search(x) else x[:300] for x in part]
    return {"failed": failed or cause != "autre", "cause": cause, "action": action,
            "targets": sorted(targets), "excerpt": "\n".join(masked)[-EXCERPT:]}


def compact(result, *, github_failure=False):
    return {"failed": github_failure or result["failed"], "cause": result["cause"],
            "target_count": len(result["targets"])}


def ci_logs(run_id, repo):
    """Journaux par l'API des jobs : `gh run view --log-failed` peut rendre un texte vide sans erreur."""
    path = f"repos/{repo}/actions/runs/{run_id}/jobs?per_page=100"
    query = '.jobs[] | select(.conclusion == "failure") | "\\(.id)\\t\\(.name)"'
    for row in run("gh", "api", "--paginate", path, "--jq", query).splitlines():
        job, _, name = row.partition("\t")
        yield name, run("gh", "api", f"repos/{repo}/actions/jobs/{job}/logs").splitlines()


def history(records, budget):
    """Keep global counts and a bounded, chronological suffix of consecutive runs."""
    if not 1 <= budget <= 65536:
        raise ValueError("invalid budget")
    recent = deque(maxlen=budget // 10)
    totals = Counter()
    failures = Counter()
    omitted = Counter()
    for line in records:
        event = json.loads(line)
        if not isinstance(event, dict):
            raise ValueError("invalid event")
        task, code = event["task"], event["exit"]
        if task not in ("context", "symbol", "logs", "ci", "test", "usage") or type(code) is not int:
            raise ValueError("invalid operation")
        if not -(2**31) <= code < 2**32:
            raise ValueError("invalid exit")
        counts = event.get("omitted", {})
        if not isinstance(counts, dict):
            raise ValueError("invalid omissions")
        for key, count in counts.items():
            if (key not in ("budget", "duplicate", "sensitive", "unparsed")
                    or type(count) is not int or count < 0):
                raise ValueError("invalid omission")
            omitted[key] += count
        totals[task] += 1
        if code:
            failures[task] += 1
        if recent and recent[-1][:2] == [task, code]:
            recent[-1][2] += 1
        else:
            recent.append([task, code, 1])

    # The summary is mandatory, even if the budget forces every detail out.
    summary = dict(tasks=totals, nonzero=failures, omitted=omitted, older=totals.total(), recent=[])
    prefix = json.dumps(summary, separators=(",", ":"))
    if len(prefix) + 1 > budget:
        raise ValueError("budget too small")
    available = budget - len(prefix) - 1
    for row in reversed(recent):
        size = len(json.dumps(row, separators=(",", ":"))) + bool(summary["recent"])
        if size > available:
            break
        available -= size
        summary["recent"].append(row)
        summary["older"] -= row[2]
    summary["recent"].reverse()
    return int(bool(failures)), json.dumps(summary, separators=(",", ":")) + "\n"


def dashboard(records):
    groups = {}
    for record in records:
        event = json.loads(record)
        group = groups.setdefault(event["task"], Counter())
        group.update(tasks=1, successes=int(event["exit"] == 0),
                     ms=event["ms"], tools=event["tools"], bytes=event["bytes"])
    return {"totals": groups, "tokens": None, "cost": None, "quality": None}


def events(folder):
    """Lignes JSON des transcripts locaux. Une ligne tronquée (session en cours) est ignorée."""
    for path in sorted(folder.rglob("*.jsonl")):
        with path.open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if isinstance(event, dict):
                    yield path, event


def usage(home, root=None, since=""):
    """Tokens réellement déclarés par Claude Code et Codex. Aucun contenu de conversation n'est rendu."""
    def inside(cwd):
        return root is None or (cwd and Path(cwd).is_relative_to(root))

    rows = {}
    for _, event in events(home / ".claude/projects"):
        message = event.get("message")
        if event.get("type") != "assistant" or not isinstance(message, dict) or not message.get("usage"):
            continue
        if not inside(event.get("cwd")) or event.get("timestamp", "") < since:
            continue
        used = message["usage"]
        # Une réponse occupe plusieurs lignes portant le même id : seule la dernière compte.
        rows["claude", message.get("id")] = (message.get("model") or "inconnu", {
            "input": used.get("input_tokens") or 0,
            "cache_write": used.get("cache_creation_input_tokens") or 0,
            "cache_read": used.get("cache_read_input_tokens") or 0, "output": used.get("output_tokens") or 0})
    keep, previous = {}, {}
    for path, event in events(home / ".codex/sessions"):
        data = event.get("payload") or {}
        if event.get("type") in ("session_meta", "turn_context") and data.get("cwd"):
            keep[path] = inside(data["cwd"])
        info = data.get("info") if data.get("type") == "token_count" else None
        if not info or not info.get("total_token_usage"):
            continue
        # Compteur cumulé, parfois répété : on additionne les écarts.
        total = info["total_token_usage"]
        before = previous.get(path, {})
        if total.get("total_tokens", 0) < before.get("total_tokens", 0):
            before = {}
        previous[path] = total
        if not keep.get(path) or event.get("timestamp", "") < since:
            continue
        delta = {k: (total.get(k) or 0) - (before.get(k) or 0) for k in (
            "input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens")}
        if any(delta.values()):
            cached = delta["cached_input_tokens"] + delta["cache_write_input_tokens"]
            rows["codex", path, event.get("timestamp"), total.get("total_tokens")] = ("codex", {
                "input": delta["input_tokens"] - cached, "cache_write": delta["cache_write_input_tokens"],
                "cache_read": delta["cached_input_tokens"], "output": delta["output_tokens"]})
    totals = {}
    for (client, *_), (model, counts) in rows.items():
        totals.setdefault(client, {}).setdefault(model, Counter()).update(calls=1, **counts)
    return {"scope": str(root) if root else "tous les projets", "since": since or None, "tokens": totals,
            "cost": None, "cursor": None}


def execute(args):
    if args.task == "usage":
        root = None if args.all else Path(run("git", "rev-parse", "--show-toplevel").strip())
        if args.since and not re.fullmatch(r"\d{4}-\d\d-\d\d", args.since):
            raise ValueError("expected YYYY-MM-DD")
        data = usage(Path.home(), root, args.since)
        return int(not data["tokens"]), json.dumps(data, ensure_ascii=False, indent=1) + "\n"
    if args.task in ("context", "symbol"):
        args.omitted = Counter()
        select = symbol if args.task == "symbol" else context
        data = select(args.value, args.budget, args.omitted)
        return int(not data), data
    if args.task == "history":
        return history(sys.stdin, args.budget)
    if args.task == "dashboard":
        return 0, json.dumps(dashboard(sys.stdin)) + "\n"
    if args.task == "test":
        if not re.fullmatch(r"tests/[\w/-]+\.py", args.value) or not eligible(args.value):
            raise ValueError("expected local tests/...py")
        global calls
        calls += 1
        status = subprocess.run([sys.executable, "-m", "pytest", "-q", args.value])  # noqa: S603 - local test
        return status.returncode, ""
    if args.task == "ci":
        if not re.fullmatch("[0-9]+", args.value):
            raise ValueError("expected run id")
        repo = args.repo or run("gh", "repo", "view", "--json", "nameWithOwner",
                                "--jq", ".nameWithOwner").strip()
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
            raise ValueError("expected owner/name")
        jobs = [{"job": name, **diagnose(log)} for name, log in ci_logs(args.value, repo)]
        if not jobs:
            raise RuntimeError("no failed job")
        if getattr(args, "compact", False):
            jobs = [compact(job, github_failure=True) for job in jobs]
        return 1, json.dumps(jobs, ensure_ascii=False, indent=1) + "\n"
    result = diagnose(sys.stdin)
    if getattr(args, "compact", False):
        result = compact(result)
    return int(result["failed"]), json.dumps(result, ensure_ascii=False, indent=1) + "\n"


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="task", required=True)
    for task in ("context", "symbol", "logs", "ci", "test", "dashboard", "usage", "history"):
        sub = commands.add_parser(task)
        if task in ("context", "symbol", "ci", "test"):
            sub.add_argument("value")
        if task in ("context", "symbol", "history"):
            sub.add_argument("--budget", type=int, default=4000)
        if task in ("logs", "ci"):
            sub.add_argument("--compact", action="store_true", help="omettre tout texte libre")
        if task == "ci":
            sub.add_argument("--repo", help="owner/name, dépôt courant par défaut")
        if task == "usage":
            sub.add_argument("--since", default="", help="AAAA-MM-JJ, en UTC")
            sub.add_argument("--all", action="store_true", help="tous les projets, pas seulement ce dépôt")
    args = parser.parse_args()
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    start = time.monotonic()
    try:
        code, output = execute(args)
    except (ValueError, KeyError, TypeError, OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        code, output = 2, ""
        print(type(exc).__name__, file=sys.stderr)
    sys.stdout.buffer.write(output.encode())
    if args.task not in ("dashboard", "history"):
        print(json.dumps(dict(task=args.task, exit=code, ms=round(1000*(time.monotonic()-start), 2),
                              tools=calls, bytes=len(output.encode()),
                              omitted=dict(getattr(args, "omitted", {})))), file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
