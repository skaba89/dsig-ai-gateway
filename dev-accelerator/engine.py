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

ROOTS = {"app", "tests", "scripts", "docs", "sdk", "cockpit"}
TYPES = {".py", ".md", ".ts", ".tsx", ".js", ".sh", ".ps1", ".sql"}
BLOCK = re.compile(
    r"(?i)secret|credential|password|private|api[_-]?key|generated|\.min\.|\.gen\.|fixture|"
    r"(^|/)(dist|build|node_modules|venv|vendor|coverage|reports|evidence|backups?|cache|__pycache__|"
    r"keys?|tokens?|certs?|logs?|out|target|\.[^/]*)(/|\.|$)"
)
SENSITIVE = re.compile(
    r"(?i)password|passwd|secret|credential|authorization|bearer|private key|"
    r"(api[_-]?key|token|cookie|dsn)[\"']?\s*[:=]|://[^ /]+@|gh[pousr]_|github_pat_|sk-|[\w-]{36,}"
)
CAUSES = {
    "dependency": r"ModuleNotFoundError|ImportError|No matching distribution",
    "assertion": r"AssertionError|assertion failed",
    "timeout": r"TimeoutError|timed out",
    "permission": r"Permission denied|PermissionError",
    "syntax": r"SyntaxError|IndentationError",
    "failure": r"error|failed|failure|exception",
}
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
    return (
        (name == "README.md" or (p.parts and p.parts[0] in ROOTS))
        and p.suffix in TYPES and not BLOCK.search(name)
        and re.fullmatch(r"[\w./-]+", name) and ".." not in p.parts
        and not any(q.is_symlink() for q in (p, *p.parents))
        and p.is_file() and p.stat().st_size <= 256 * 1024
    )


def context(query, budget=4000):
    if not query.strip() or "\n" in query or budget < 1:
        raise ValueError("invalid query or budget")
    files = sorted(n for n in run("git", "ls-files", "-z").split("\0") if eligible(n))
    seen = set()
    lines = []
    for i in range(0, len(files), 32):
        raw = run("rg", "--no-config", "--no-heading", "--color=never", "-HnF",
                  "--sort", "path", "--", query, *files[i:i+32], allowed=(0, 1))
        for row in raw.split("\n"):
            path, _, rest = row.partition(":")
            number, _, body = rest.partition(":")
            key = body.strip()
            if not number.isdigit() or not key or key in seen or SENSITIVE.search(body):
                continue
            if any(ord(c) < 32 and c != "\t" for c in row):
                continue
            size = len(row.encode()) + 1
            if size <= budget:
                seen.add(key)
                budget -= size
                lines.append(row + "\n")
    return "".join(lines)


def diagnose(lines):
    counts = Counter()
    targets = set()
    for line in lines:
        for cause, pattern in CAUSES.items():
            if re.search(pattern, line, re.I):
                counts[cause] += 1
                break
        match = TARGET.search(line)
        if match and not BLOCK.search(match[1]):
            targets.add(match[1])
    return {"signals": dict(counts), "targets": sorted(targets)}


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
        data = context(args.value, args.budget)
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
        data = run("gh", "run", "view", args.value, "--log-failed",
                   "--repo", "github.com/skaba89/dsig-ai-gateway")
        if not data.strip():
            raise RuntimeError("no failed logs available")
        result = diagnose(data.splitlines())
        return 1, json.dumps(result) + "\n"
    result = diagnose(sys.stdin)
    return int(bool(result["signals"])), json.dumps(result) + "\n"


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="task", required=True)
    for task in ("context", "logs", "ci", "test", "dashboard"):
        sub = commands.add_parser(task)
        if task in ("context", "ci", "test"):
            sub.add_argument("value")
        if task == "context":
            sub.add_argument("--budget", type=int, default=4000)
    args = parser.parse_args()
    start = time.monotonic()
    try:
        code, output = execute(args)
    except (ValueError, KeyError, TypeError, OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        code, output = 2, ""
        print(type(exc).__name__, file=sys.stderr)
    sys.stdout.buffer.write(output.encode())
    if args.task != "dashboard":
        print(json.dumps(dict(task=args.task, exit=code, ms=round(1000*(time.monotonic()-start), 2),
                              tools=calls, bytes=len(output.encode()))), file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
