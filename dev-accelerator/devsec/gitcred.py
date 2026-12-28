"""Politique Git : aucun identifiant dans une URL ou une configuration. Lecture seule, sorties masquées."""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

from .redact import mask, redact, redact_git, redact_obj, redact_url, run, sensitive_name

BLOCK, REVIEW = "bloquant", "a_verifier"
_URL = re.compile(
    r"(?:[A-Za-z0-9+.-]+::)?(?:([A-Za-z][A-Za-z0-9+.-]*)://|//)([^/?#]*)([^?#]*)(\?[^#]*)?(#.*)?\Z", re.S
)
_URL_KEY = re.compile(
    r"^(?:remote\..*\.(?:url|pushurl|proxy)|submodule\..*\.url|branch\..*\.(?:remote|pushremote)|"
    r"https?\.(?:.*\.)?proxy|remote\.pushdefault)$",
    re.I,
)
_REWRITE = re.compile(r"^url\.(.*)\.(?:insteadof|pushinsteadof)$", re.I | re.S)
# Sous-commandes qui contactent, ou peuvent contacter, un dépôt distant.
NETWORK = {
    "clone",
    "fetch",
    "pull",
    "push",
    "ls-remote",
    "submodule",
    "remote",
    "archive",
    "fetch-pack",
    "send-pack",
}
READS = {
    "status",
    "diff",
    "log",
    "show",
    "blame",
    "rev-parse",
    "rev-list",
    "cat-file",
    "ls-files",
    "ls-tree",
    "branch",
    "tag",
    "describe",
    "merge-base",
    "worktree",
    "config",
    "grep",
    "shortlog",
    "for-each-ref",
}


def url_reasons(url):
    """Motifs de non-conformité d'une URL Git. L'URL n'est jamais recopiée."""
    match = _URL.match(url)
    if not match:
        if re.match(r"ext::", url):
            return ["assistant distant exécutant une commande"]
        return (
            ["identifiant dans l'adresse d'un assistant distant"]
            if re.match(r"[\w+.-]+::.*[@?#]", url)
            else []
        )
    scheme, netloc, path, query, fragment = match.groups()
    reasons = []
    if "@" in netloc:
        user, colon, password = netloc.rpartition("@")[0].partition(":")
        if colon and password:
            reasons.append("mot de passe dans l'URL")
        elif (scheme or "").lower() not in ("ssh", "git+ssh", "sftp"):
            reasons.append("identifiant dans le segment utilisateur")
    elif "@" in path and (scheme or "").lower() in ("http", "https"):
        reasons.append("identifiant contenant une barre oblique")
    if query and len(query) > 1:
        names = [unquote(x.split("=", 1)[0]) for x in query[1:].split("&")]
        reasons.append(
            "paramètre de requête sensible" if any(map(sensitive_name, names)) else "requête dans une URL Git"
        )
    if fragment and len(fragment) > 1:
        reasons.append("fragment dans une URL Git")
    if not reasons and unquote(url) != url and url_reasons(unquote(url)):
        reasons.append("identifiant encodé")
    return reasons


def _source(origin):
    """Origine affichable : le dossier personnel n'est pas publié."""
    home = str(Path.home())
    return redact(origin.replace(home, "~").replace(home.replace("\\", "/"), "~"))


def check_entry(key, value):
    """(gravité, motif) pour une entrée de configuration."""
    low = key.lower()
    rewrite = _REWRITE.match(key)
    if rewrite:
        for part in (rewrite[1], value):
            yield from ((BLOCK, reason) for reason in url_reasons(part))
    elif _URL_KEY.match(key):
        yield from ((BLOCK, reason) for reason in url_reasons(value))
    elif re.match(r"https?\..*extraheader$", low) and re.search(r"(?i)authorization|token|key", value):
        yield BLOCK, "en-tête d'authentification persistant"
    elif re.match(r"credential\.(.*\.)?helper$", low):
        if value.startswith("!") and redact(value) != value:
            yield BLOCK, "secret dans un assistant d'identification"
        elif re.match(r"(.*[\\/])?(git-credential-)?store\b", value):
            yield REVIEW, "assistant store : identifiants en clair sur le disque"
    elif low.startswith("credential.") and low.endswith(".username"):
        return
    elif redact(f"{key}={value}") != f"{key}={value}" and not low.startswith("credential."):
        yield BLOCK, "valeur sensible dans la configuration"


def entries(root, *source):
    """(portée, origine, clé, valeur) lues par Git, inclusions comprises. Non masquées : usage interne."""
    exe = shutil.which("git")
    if not exe:
        raise FileNotFoundError("git")
    done = subprocess.run(  # noqa: S603 - sans shell
        [exe, "-C", str(root), "config", *source, "--show-scope", "--show-origin", "-z", "--list"],
        capture_output=True,
    )
    if done.returncode:
        raise OSError("configuration Git illisible")
    parts = done.stdout.decode("utf-8", "surrogateescape").split("\0")
    for scope, origin, body in zip(parts[::3], parts[1::3], parts[2::3], strict=False):
        key, _, value = body.partition("\n")
        yield scope, origin, key, value


def _gitdir(root):
    code, out, _ = run(["git", "-C", str(root), "rev-parse", "--path-format=absolute", "--git-common-dir"])
    if code:
        raise OSError("dépôt Git introuvable")
    return Path(out.strip())


def audit(root):
    """Inventaire masqué des configurations du dépôt, de ses sous-modules et de l'utilisateur."""
    root = Path(root)
    gitdir = _gitdir(root)
    rows = [(scope, origin, key, value) for scope, origin, key, value in entries(root)]
    if (root / ".gitmodules").is_file():
        rows += [("submodule", ".gitmodules", k, v) for _, _, k, v in entries(root, "-f", ".gitmodules")]
    modules = [p for p in (gitdir / "modules").rglob("config") if (p.parent / "HEAD").is_file()]
    for conf in modules:
        rows += [("submodule", ".git/modules", k, v) for _, _, k, v in entries(root, "-f", str(conf))]
    findings, seen = [], set()
    for scope, origin, key, value in rows:
        for level, reason in check_entry(key, value):
            # La clé url.<base>.insteadOf contient elle-même une URL.
            rewrite = _REWRITE.match(key)
            shown = f"url.{redact_url(rewrite[1])}.{key.rsplit('.', 1)[1]}" if rewrite else redact_git(key)
            item = {
                "gravite": level,
                "motif": reason,
                "portee": scope,
                "origine": _source(origin),
                "cle": shown,
            }
            if str(item) not in seen:
                seen.add(str(item))
                findings.append(item)
    for name in ("FETCH_HEAD", "logs/HEAD"):  # Git y recopie parfois l'URL d'origine
        path = gitdir / name
        if path.is_file():
            text = path.read_text("utf-8", "replace")
            if any(url_reasons(x) for x in re.findall(r"[A-Za-z][A-Za-z0-9+.-]*://\S+", text)):
                findings.append(
                    {
                        "gravite": BLOCK,
                        "motif": "identifiant dans l'historique local",
                        "portee": "local",
                        "origine": f".git/{name}",
                        "cle": name,
                    }
                )
    keys = {k.lower() for _, _, k, _ in rows}
    partial = (
        any(re.match(r"remote\..*\.(promisor|partialclonefilter)$", k) for k in keys)
        or "extensions.partialclone" in keys
    )
    blocked = any(x["gravite"] == BLOCK for x in findings)
    code, listing, _ = run(["git", "-C", str(root), "worktree", "list", "--porcelain"])
    return {
        "conforme": not blocked,
        "constats": findings,
        "remotes": sorted(
            {
                redact_git(k.split(".", 1)[1].rsplit(".", 1)[0])
                for _, _, k, _ in rows
                if re.match(r"(?i)remote\..*\.url$", k)
            }
        ),
        "assistants": sorted(
            {
                mask("commande") if v.startswith("!") else redact(Path(v.split()[0]).name)
                for _, _, k, v in rows
                if re.match(r"(?i)credential\.(.*\.)?helper$", k) and v
            }
        ),
        "worktrees": None if code else listing.count("worktree "),
        "sous_modules": len(modules),
        "clone_partiel": partial,
        # Conditions de GHSA-wmqp-mjqx-wrvr côté dépôt : clone partiel et identifiant dans une URL.
        "precondition_ghsa_wmqp": partial and blocked,
    }


def forbidden(args):
    """Motif de refus d'une commande Git destructive, sinon None."""
    words = [x for x in args if x]
    while words and words[0].startswith("-"):
        words = (
            words[2:] if words[0] in ("-C", "-c", "--git-dir", "--work-tree", "--namespace") else words[1:]
        )
    if not words:
        return None
    command, rest = words[0], words[1:]
    short = "".join(x[1:] for x in rest if re.match(r"-[A-Za-z]+$", x))
    if command == "push" and (
        "f" in short
        or any(re.match(r"--(force|mirror|delete|prune)", x) or x[0] in "+:" for x in rest)
        or "d" in short
    ):
        return "publication forcée ou suppression distante"
    if command == "reset" and "--hard" in rest:
        return "réinitialisation destructive"
    if command == "clean" and ("f" in short or "--force" in rest) and "n" not in short:
        return "nettoyage destructif"
    if command == "worktree" and rest[:1] == ["remove"] and ("f" in short or "--force" in rest):
        return "retrait forcé d'un worktree"
    if command == "branch" and "D" in short:
        return "suppression forcée d'une branche"
    if command in ("checkout", "restore") and "." in rest:
        return "écrasement des modifications locales"
    if (
        command in ("filter-branch", "filter-repo", "update-ref", "reflog")
        and command != "reflog"
        or (command == "reflog" and rest[:1] == ["expire"])
        or (command == "stash" and rest[:1] in (["drop"], ["clear"]))
    ):
        return "réécriture ou perte d'historique"
    return None


def decide(root, args):
    """Motif de refus d'une opération Git, sinon None. En cas d'audit impossible, refuse le réseau."""
    reason = forbidden(args)
    if reason:
        return reason
    if any(url_reasons(x) for x in args) or any(k != v for k, v in ((x, redact(x)) for x in args)):
        return "identifiant dans la commande"
    command = next((x for x in args if x in NETWORK | READS), None)
    try:
        report = audit(root)
    except (OSError, ValueError):
        return "configuration Git non vérifiable" if command in NETWORK and command != "clone" else None
    if command in NETWORK and not report["conforme"]:
        return "identifiant dans la configuration Git"
    return None


def safe_git(root, args, timeout=300):
    """Exécute Git si la politique l'autorise. Sorties masquées, aucune invite."""
    reason = decide(root, args)
    if reason:
        return 3, "", f"REFUSÉ : {reason}. Voir dev-accelerator/v48/GIT-CREDENTIAL-SECURITY.md"
    env = os.environ | {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "LC_ALL": "C"}
    if not any(x in NETWORK for x in args):
        env["GIT_NO_LAZY_FETCH"] = "1"  # Git 2.45+ : une lecture ne contacte jamais le dépôt distant
    return run(["git", "-C", str(root), *args], env=env, timeout=timeout)


def markdown(report):
    lines = [
        "# Audit des identifiants Git",
        "",
        f"Conforme : {'oui' if report['conforme'] else 'NON'}",
        "",
        f"Dépôts distants : {len(report['remotes'])}, worktrees : {report['worktrees']}, "
        f"sous-modules : {report['sous_modules']}, clone partiel : {report['clone_partiel']}",
        "",
    ]
    if report["constats"]:
        lines += ["| Gravité | Motif | Portée | Origine | Clé |", "|---|---|---|---|---|"]
        lines += [
            "| "
            + " | ".join(
                str(x[k]).replace("|", r"\|") for k in ("gravite", "motif", "portee", "origine", "cle")
            )
            + " |"
            for x in report["constats"]
        ]
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    one = commands.add_parser("audit")
    one.add_argument("root", type=Path, nargs="?", default=Path("."))
    one.add_argument("--markdown", action="store_true")
    two = commands.add_parser("run", help="git contrôlé : run -- fetch origin")
    two.add_argument("args", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    if args.action == "run":
        code, out, err = safe_git(Path("."), args.args[1:] if args.args[:1] == ["--"] else args.args)
        sys.stdout.write(out)
        sys.stderr.write(err + ("\n" if err and not err.endswith("\n") else ""))
        return code
    try:
        report = redact_obj(audit(args.root))
    except OSError as error:
        print(redact_git(error), file=sys.stderr)
        return 2
    print(markdown(report) if args.markdown else json.dumps(report, ensure_ascii=False, indent=1))
    return int(not report["conforme"])


if __name__ == "__main__":
    sys.exit(main())
