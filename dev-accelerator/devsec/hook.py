"""Crochet d'assistant : refuse une commande Git dangereuse avant exécution. Jamais installé automatiquement.

Garde-fou contre l'erreur, pas une clôture : une commande construite autrement (script, alias) y échappe.
"""

import json
import re
import shlex
import sys
from pathlib import Path

from .gitcred import decide, url_reasons
from .redact import redact

_SHELLS = {"bash", "sh", "zsh", "dash", "pwsh", "powershell", "cmd"}
_WRAPPERS = {
    "sudo",
    "env",
    "command",
    "nohup",
    "time",
    "exec",
    "nice",
    "timeout",
    "xargs",
    "then",
    "do",
    "else",
    "&",
}
_SPLIT = re.compile(r"[;&|()\n]+\Z")


def _name(word):
    return re.sub(r"\.(exe|cmd)\Z", "", re.split(r"[\\/]", word)[-1].lower())


def segments(command):
    """Commandes simples d'une ligne de shell. Un texte mal formé est découpé au plus simple."""
    parts = []
    for line in command.replace("\\\n", " ").split("\n"):
        try:
            lexer = shlex.shlex(line, posix=True, punctuation_chars=";&|()")
            lexer.whitespace_split, lexer.commenters = True, ""
            parts += [*lexer, ";"]
        except ValueError:
            parts += [*re.sub(r"[;&|()]+", " ; ", line).split(), ";"]
    current = []
    for word in parts:
        if _SPLIT.match(word):
            if current:
                yield current
            current = []
        else:
            current.append(word)


def judge(command, cwd, depth=0):
    """Motif de refus, sinon None."""
    if any(
        url_reasons(x)
        for x in re.findall(r"[A-Za-z][A-Za-z0-9+.-]*://[^\s'\"]+", command)
        if re.search(r"\bgit\b", command)
    ):
        return "identifiant dans une URL Git"
    for words in segments(command):
        while words and re.match(r"[A-Za-z_]\w*=", words[0]):
            words = words[1:]
        if words and _name(words[0]) in _WRAPPERS:
            places = [i for i, x in enumerate(words) if _name(x) == "git" or _name(x) in _SHELLS]
            words = words[places[0] :] if places else words
        if not words:
            continue
        name = _name(words[0])
        if name in _SHELLS and depth < 3:
            inner = next(
                (words[i + 1] for i, x in enumerate(words[:-1]) if re.fullmatch(r"(?i)-\w*c|-command|/c", x)),
                None,
            )
            reason = judge(inner, cwd, depth + 1) if inner else None
            if reason:
                return reason
        if name == "git":
            root, args = Path(cwd), words[1:]
            for i, word in enumerate(args[:-1]):
                if word == "-C":
                    root = root / args[i + 1]
            reason = decide(root, args)
            if reason:
                return reason
    return None


def answer(agent, reason):
    """Réponse documentée de chaque assistant. Claude Code et Codex gardent leurs demandes d'accord."""
    text = f"DSIG : {reason}. Voir dev-accelerator/v48/GIT-CREDENTIAL-SECURITY.md" if reason else ""
    if agent == "cursor":
        return {"continue": True, "permission": "deny" if reason else "allow"} | (
            {"user_message": text, "agent_message": text} if reason else {}
        )
    return (
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": text,
            }
        }
        if reason
        else None
    )


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1 or argv[0] not in ("claude", "codex", "cursor"):
        print("usage : hook claude|codex|cursor", file=sys.stderr)
        return 2
    try:
        event = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
        command = event["command"] if argv[0] == "cursor" else (event.get("tool_input") or {}).get("command")
        command = shlex.join(command) if isinstance(command, list) else command or ""
        reason = judge(command, event.get("cwd") or ".")
    except Exception as error:  # noqa: BLE001 - tout échec refuse, sans citer l'entrée
        reason = f"contrôle impossible ({type(error).__name__})"
    response = answer(argv[0], redact(reason) if reason else None)
    if response:
        print(json.dumps(response, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
