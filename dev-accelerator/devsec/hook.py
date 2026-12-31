"""Crochet d'assistant : refuse avant exécution une commande Git dangereuse ou l'installation d'une dépendance
en quarantaine. Jamais installé automatiquement.

Garde-fou contre l'erreur, pas une clôture : une commande construite autrement (script, alias) y échappe.
"""

import json
import re
import shlex
import sys
from pathlib import Path

from . import install_guard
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
_SPLIT = re.compile(r"[;&|()`\n]+\Z")


def _name(word):
    return re.sub(r"\.(exe|cmd)\Z", "", re.split(r"[\\/]", word)[-1].lower())


_DELIMITER = re.compile(r"<<-?[ \t]*(?:(['\"])(.+?)\1|(\\?)([A-Za-z_][\w.-]*))")
_BODY = "corps"  # dans le corps d'un « << FIN », les guillemets sont du texte


def _body(text, start, line, mark, inner):
    """Position après le corps d'un « << FIN … FIN » : un texte, sauf ce que le shell y exécute."""
    end = re.compile(rf"(?m)^[ \t]*{re.escape(mark[2] or mark[4])}[ \t]*$").search(text, start)
    if not end:
        return start  # jamais refermé : tout est relu comme des commandes
    body = text[start : end.start()]
    if any(_name(x) in _SHELLS for x in re.split(r"[\s;&|()]+", line) if x):
        inner.append(body)
    elif not (mark[1] or mark[3]):  # délimiteur sans guillemets : « $(…) » du corps est exécuté
        _scan(body, 0, "\\", inner, _BODY)
    return end.end() + 1


def _scan(text, i, escape, inner, quote="", nested=False):
    """(texte sans commentaire ni corps cité, position). Les commandes imbriquées vont dans inner."""
    out, marks, depth, line, shift = [], [], 0, i, nested and text[i : i + 1] == "("
    while i < len(text):
        c, step = text[i], 1
        if quote != "'" and c == escape:
            step = 2
            out.append(text[i : i + 2])
        elif quote != "'" and text.startswith("$(", i):
            found, i = _scan(text, i + 2, escape, inner, nested=True)
            inner.append(found)
            out.append("$_")
        elif quote != "'" and c == "`" and text.find("`", i + 1) > 0:
            end = text.find("`", i + 1)
            inner.append(text[i + 1 : end])
            out.append("$_")
            i = end
        elif quote:
            quote = "" if c == quote else quote
            out.append(c)
        elif c == "#" and (not i or text[i - 1] in " \t\n;&|("):
            end = text.find("\n", i)
            step = (len(text) if end < 0 else end) - i
        elif nested and c == ")" and not depth:
            break
        elif c == "\n" and marks:
            head, i = text[line:i], i + 1
            for mark in marks:
                i = _body(text, i, head, mark, inner)
            marks, line, step = [], i, 0
            out.append(c)
        elif text.startswith("<<<", i):
            step = 3
            out.append("<<<")
        elif not shift and (mark := _DELIMITER.match(text, i)):
            marks.append(mark)
            step = mark.end() - i
        else:
            quote = c if c in "'\"" else ""
            depth += (c == "(") - (c == ")")
            line = i + 1 if c == "\n" else line
            out.append(c)
        i += step
    return "".join(out), i


def _lex(text, escape):
    lexer = shlex.shlex(text, posix=True, punctuation_chars=";&|()`\n")
    lexer.whitespace, lexer.whitespace_split = " \t\r", True
    lexer.commenters, lexer.escape = "", escape
    return list(lexer)


def segments(command, escape="\\"):
    """Commandes simples d'une ligne de shell. Un texte mal formé est découpé au plus simple.

    escape vide : lecture Windows, où la barre inverse sépare les dossiers.
    """
    parts, command = [], _scan(command.replace("\\\n", " "), 0, escape, [])[0]
    try:  # d'un bloc : une fin de ligne entre guillemets appartient à un texte
        lines = [_lex(command, escape)]
    except ValueError:
        lines = command.split("\n")
    for line in lines:
        try:
            parts += [*(line if isinstance(line, list) else _lex(line, escape)), ";"]
        except ValueError:
            parts += [*re.sub(r"[;&|()`]+", " ; ", line).split(), ";"]
    current = []
    for word in parts:
        if _SPLIT.match(word):
            if current:
                yield current
            current = []
        else:
            current.append(word)


_WINDOWS = re.compile(
    r"(?i)[\w.:]\\(pip[\d.]*|pipx|uvx?|python[\d.]*|poetry|pdm|npm|npx|pnpm|yarn|bunx?)(\.\w+)?(?!\S)"
)


def _installs(command, places):
    """Motif de refus d'une installation, dans les deux lectures de la barre inverse."""
    doubt = None
    for escape in ("\\", "") if _WINDOWS.search(command) else ("\\",):
        folders = list(places)
        for words in segments(command, escape):
            if words and _name(words[0]) in ("cd", "chdir", "pushd", "set-location"):
                target = next((x for x in words[1:] if not re.match(r"-|/d\Z", x)), None)
                folders += [Path(x) / target for x in folders if target]  # un sous-shell peut en revenir
                folders = list(dict.fromkeys(map(str, folders)))[-32:]
            reason = install_guard.refusal(words, folders)
            if reason and not isinstance(reason, install_guard.Doubt):
                return reason, folders
            doubt = doubt or reason
        places = folders
    return doubt, places


def judge(command, cwd, depth=0):
    """Motif de refus, sinon motif de doute (Doubt), sinon None."""
    places = [cwd] if isinstance(cwd, (str, Path)) else cwd
    doubt, places = _installs(command, places)
    if doubt and not isinstance(doubt, install_guard.Doubt):
        return doubt
    for reason in _reasons(command, places, depth):
        if reason and not isinstance(reason, install_guard.Doubt):
            return reason
        doubt = doubt or reason
    return doubt


def _reasons(command, places, depth):
    cwd = places[0]
    if any(
        url_reasons(x)
        for x in re.findall(r"[A-Za-z][A-Za-z0-9+.-]*://[^\s'\"]+", command)
        if re.search(r"\bgit\b", command)
    ):
        yield "identifiant dans une URL Git"
    nested = []
    _scan(command.replace("\\\n", " "), 0, "\\", nested)
    for text in nested if depth < 3 else ():
        yield judge(text, places, depth + 1)
    for words in segments(command):
        while words and re.match(r"[A-Za-z_]\w*=", words[0]):
            words = words[1:]
        if words and _name(words[0]) == "eval" and depth < 3:
            yield judge(" ".join(words[1:]), places, depth + 1)
        if words and _name(words[0]) in _WRAPPERS:
            spots = [i for i, x in enumerate(words) if _name(x) == "git" or _name(x) in _SHELLS]
            words = words[spots[0] :] if spots else words
        if not words:
            continue
        name = _name(words[0])
        if name in _SHELLS and depth < 3:
            inner = next(
                (words[i + 1] for i, x in enumerate(words[:-1]) if re.fullmatch(r"(?i)-\w*c|-command|/c", x)),
                None,
            )
            yield judge(inner, places, depth + 1) if inner else None
        if name == "git":
            root, args = Path(cwd), words[1:]
            for i, word in enumerate(args[:-1]):
                if word == "-C":
                    root = root / args[i + 1]
            yield decide(root, args)


def answer(agent, reason, doubt=False):
    """Réponse documentée de chaque assistant. Claude Code et Codex gardent leurs demandes d'accord.

    doubt : contrôle impossible sans danger établi. Une personne tranche, sauf avec Codex, qui refuse.
    """
    verdict = "ask" if doubt and agent != "codex" else "deny"
    guide = "v48/GIT-CREDENTIAL-SECURITY.md"
    if reason and ("dépendance" in reason or "quarantaine" in reason):
        guide = "v51/INSTALL-TIME-SECURITY-POLICY.md"
    text = f"DSIG : {reason}. Voir dev-accelerator/{guide}" if reason else ""
    if agent == "cursor":
        return {"continue": True, "permission": verdict if reason else "allow"} | (
            {"user_message": text, "agent_message": text} if reason else {}
        )
    return (
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": verdict,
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
        doubt = isinstance(reason, install_guard.Doubt)
    except Exception as error:  # noqa: BLE001 - tout échec refuse, sans citer l'entrée
        doubt = False
        reason = f"contrôle impossible ({type(error).__name__})"
    response = answer(argv[0], redact(reason) if reason else None, doubt)
    if response:
        print(json.dumps(response, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
