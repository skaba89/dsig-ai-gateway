"""Détection locale de secrets (C10). Ne journalise jamais la valeur trouvée."""

from __future__ import annotations

import re
from pathlib import Path

PATTERNS = (
    re.compile(r"-----BEGIN (?:RSA |OPENSSH |EC )?PRIVATE KEY-----"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bghp_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"(?i)\b(?:password|secret|api_key)\s*=\s*['\"][^'\"]{8,}['\"]"),
)
SKIP_DIRS = {".git", ".venv", "__pycache__", "node_modules", "evidence"}
SKIP_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".woff", ".woff2"}


def scan_tree(root: Path) -> list[dict[str, str]]:
    findings = []
    for path in root.rglob("*"):
        if not path.is_file() or any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.suffix.lower() in SKIP_SUFFIXES:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            if any(pattern.search(line) for pattern in PATTERNS):
                findings.append({"path": str(path.relative_to(root)), "line": str(lineno)})
    return findings
