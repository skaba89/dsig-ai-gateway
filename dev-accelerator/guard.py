"""Contrôles déterministes d'une branche avant PR. Aucun modèle, aucune écriture, aucun réseau."""
import argparse
import json
import re
import sys
from pathlib import Path, PurePosixPath

from lanes import conflicts, git

SECRET_FILE = re.compile(r"(^|/)(\.env(\.(?!example$)[\w.-]+)?|keys\.json|id_(rsa|ed25519)|"
                         r"[^/]+\.(pem|p12|pfx|key))$", re.I)
# Jetons reconnaissables à leur forme seule, quel que soit le nom de la variable.
TOKEN = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\bgh[pousr]_[A-Za-z0-9]{36}|\bgithub_pat_\w{40}|"
                   r"\bAKIA[0-9A-Z]{16}\b|\bsk-[A-Za-z0-9_-]{32}|\bxox[abprs]-[\w-]{20}")
# Valeur littérale affectée à un nom sensible. Les doublures de test restent à justifier d'un mot.
ASSIGNED = re.compile(r"(?i)(passw(or)?d|secret|token|api[_-]?key)"
                      r"[\"']?\s*[:=]\s*[\"'][^\"'\s${<]{12,}[\"']")
WORKFLOW = re.compile(r"^\.github/workflows/.+\.ya?ml$")
BLOCKING = [
    ("action GitHub sans version exacte", WORKFLOW,
     re.compile(r"^\s*-?\s*uses:\s*(?!\./)[^@\s]+(@(main|master|latest|v?\d+))?\s*(#.*)?$")),
    ("script distant exécuté sans lecture", re.compile(r"\.(sh|ya?ml|ps1)$|Dockerfile"),
     re.compile(r"\b(curl|wget)\b[^#]*\|\s*(sudo\s+)?(ba|z)?sh\b|"
                r"\biex\b.*\b(irm|iwr|DownloadString)\b", re.I)),
    ("marqueur de conflit", re.compile(""), re.compile(r"^(<{7}|>{7}) ")),
]
REVIEW = [
    ("test ignoré", re.compile(r"\.(py|[jt]sx?|mjs)$"),
     re.compile(r"pytest\.(mark\.)?(skip|xfail)|@unittest\.skip|"
                r"\b(test|it|describe)\.(skip|fixme|only)\(")),
    ("échec toléré en CI", WORKFLOW, re.compile(r"continue-on-error:\s*true|\|\|\s*true\b")),
    ("contrôle désactivé", re.compile(r"\.(py|[jt]sx?|sh)$"),
     re.compile(r"#\s*(noqa(?!: E402\b)|nosec|type:\s*ignore)|"
                r"eslint-disable|@ts-(ignore|nocheck)|shellcheck disable")),
    ("image non figée", re.compile(r"(^|/)(Dockerfile[^/]*|[^/]*\.ya?ml)$"),
     re.compile(r"^\s*-?\s*(image:|FROM)\s*\S+(:latest)\b")),
]
MAX_BYTES = 1_000_000
PLAIN = ("-c", "core.quotePath=false")


def added(base, head):
    """Lignes ajoutées : (fichier, numéro, texte)."""
    path, number = None, 0
    diff = git(*PLAIN, "diff", "--no-color", "--no-ext-diff", "--no-renames", "-U0", f"{base}...{head}")
    for line in diff.split("\n"):
        if line.startswith("+++ "):
            path = None if line == "+++ /dev/null" else line[4:].strip('"').removeprefix("b/")
        elif line.startswith("@@"):
            number = int(re.search(r"\+(\d+)", line)[1])
        elif line.startswith("+") and path:
            yield path, number, line[1:]
            number += 1


def owners(text):
    """Motifs et propriétaires des tableaux de docs/OWNERSHIP.md."""
    for row in re.findall(r"^\|(.+?)\|(.+?)\|", text, re.M):
        for pattern in re.findall(r"`([^`]+)`", row[0]):
            yield pattern, row[1].strip()


def owner_of(path, rules):
    for pattern, name in rules:
        if pattern.endswith("/**"):
            if path.startswith(pattern[:-2]):
                return name
        elif PurePosixPath(path).match(pattern):
            return name
    return "non attribué"


def inspect(base, head, others=()):
    blocking, review = [], []
    tip = git("rev-parse", "--verify", "--end-of-options", base + "^{commit}")
    if git("merge-base", base, head) != tip:
        review.append({"motif": "branche en retard sur la base", "ou": base})
    changes = git(*PLAIN, "diff", "--no-renames", "--name-status", f"{base}...{head}")
    status = [x.split("\t", 1) for x in changes.splitlines()]
    if not status:
        blocking.append({"motif": "aucun changement", "ou": head})
    for kind, path in status:
        if kind == "D":
            if re.search(r"(^|/)tests?/|(^|/)test_|\.(spec|test)\.", path):
                review.append({"motif": "test supprimé", "ou": path})
            continue
        if SECRET_FILE.search(path):
            blocking.append({"motif": "fichier de secrets", "ou": path})
        if int(git("cat-file", "-s", f"{head}:{path}")) > MAX_BYTES:
            blocking.append({"motif": "fichier de plus de 1 Mo", "ou": path})
    for path, number, line in added(base, head):
        where = f"{path}:{number}"
        # La valeur n'est jamais affichée.
        if TOKEN.search(line):
            blocking.append({"motif": "jeton ou clé privée", "ou": where})
        elif ASSIGNED.search(line):
            review.append({"motif": "valeur littérale de secret", "ou": where})
        for target, rules in ((blocking, BLOCKING), (review, REVIEW)):
            target += [{"motif": motif, "ou": where} for motif, files, rule in rules
                       if files.search(path) and rule.search(line)]
    for pair in conflicts([head, *others], base) if others else []:
        if head in pair["branches"] and pair["conflicts"]:
            blocking.append({"motif": "conflit avec " + next(b for b in pair["branches"] if b != head),
                             "ou": ", ".join(pair["conflicts"])})
    root = Path(git("rev-parse", "--show-toplevel"))
    matrix = root / "docs/OWNERSHIP.md"
    rules = list(owners(matrix.read_text("utf-8"))) if matrix.is_file() else []
    touched = {}
    for _, path in status:
        touched.setdefault(owner_of(path, rules), []).append(path)
    return {"base": tip, "sha": git("rev-parse", head), "bloquant": blocking,
            "a_justifier": review, "proprietaires": touched}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="origin/main")
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--avec", nargs="*", default=[], help="branches à comparer par fusion simulée")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    found = inspect(args.base, args.head, args.avec)
    print(json.dumps(found, ensure_ascii=False, indent=1))
    return int(bool(found["bloquant"]))


if __name__ == "__main__":
    sys.exit(main())
