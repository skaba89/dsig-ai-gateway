"""Local context selection and CI triage. Run from a trusted checkout root."""
import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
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
# Première règle satisfaite. Chaque cause porte l'action utile, pas une simple étiquette.
CAUSES = [
    ("reseau", r"registry-1\.docker\.io|auth\.docker\.io|Failed to fetch https?://|toomanyrequests",
     "Service externe indisponible : relancer le job. Aucun code à modifier si la relance passe."),
    ("securite", r"leaks found: [1-9]|\bCVE-\d{4}-\d+",
     "Corriger la dépendance ou retirer le secret. Ne pas ajouter d'exception sans revue."),
    ("lint", r"\bSC\d{4}\b|^Found \d+ errors?\.$|Total issues \(by (?:severity|confidence)\)",
     "Corriger l'analyse statique signalée."),
    ("test", r"^=+ .*\b[1-9]\d* (?:failed|errors?)\b|^# fail [1-9]|^\s*[1-9]\d* failed\b|^FAILED tests?/",
     "Reproduire avec les cibles indiquées avant de corriger."),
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


def ci_logs(run_id, repo):
    """Journaux par l'API des jobs : `gh run view --log-failed` peut rendre un texte vide sans erreur."""
    path = f"repos/{repo}/actions/runs/{run_id}/jobs?per_page=100"
    query = '.jobs[] | select(.conclusion == "failure") | "\\(.id)\\t\\(.name)"'
    for row in run("gh", "api", "--paginate", path, "--jq", query).splitlines():
        job, _, name = row.partition("\t")
        yield name, run("gh", "api", f"repos/{repo}/actions/jobs/{job}/logs").splitlines()


def dashboard(records):
    groups = {}
    for record in records:
        event = json.loads(record)
        group = groups.setdefault(event["task"], Counter())
        group.update(tasks=1, successes=int(event["exit"] == 0),
                     ms=event["ms"], tools=event["tools"], bytes=event["bytes"])
    return {"totals": groups, "tokens": None, "cost": None, "quality": None}


def execute(args):
    if args.task == "context":
        args.omitted = Counter()
        data = context(args.value, args.budget, args.omitted)
        return int(not data), data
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
        return 1, json.dumps(jobs, ensure_ascii=False, indent=1) + "\n"
    result = diagnose(sys.stdin)
    return int(result["failed"]), json.dumps(result, ensure_ascii=False, indent=1) + "\n"


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="task", required=True)
    for task in ("context", "logs", "ci", "test", "dashboard"):
        sub = commands.add_parser(task)
        if task in ("context", "ci", "test"):
            sub.add_argument("value")
        if task == "context":
            sub.add_argument("--budget", type=int, default=4000)
        if task == "ci":
            sub.add_argument("--repo", help="owner/name, dépôt courant par défaut")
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
    if args.task != "dashboard":
        print(json.dumps(dict(task=args.task, exit=code, ms=round(1000*(time.monotonic()-start), 2),
                              tools=calls, bytes=len(output.encode()),
                              omitted=dict(getattr(args, "omitted", {})))), file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
