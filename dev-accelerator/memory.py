"""Mémoire versionnée : des décisions datées, chacune reliée à une preuve vérifiable."""
import argparse
import re
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

from engine import SENSITIVE

FILE = Path(__file__).resolve().parent / "MEMORY.md"
LIMIT = 8000  # octets : le fichier doit rester assez court pour être lu en entier
HEAD = re.compile(r"^## (\d{4}-\d\d-\d\d) — (\S.*)$", re.M)
PROOF = re.compile(r"#[1-9]\d*|`[^`\s]+`")


def git(root, *args):
    exe = shutil.which("git")
    if not exe:
        raise FileNotFoundError("git")
    return subprocess.run([exe, "-C", str(root), *args],  # noqa: S603 - no shell
                          capture_output=True, text=True, encoding="utf-8")


def entries(text):
    parts = HEAD.split(text)
    for day, title, body in zip(parts[1::3], parts[2::3], parts[3::3], strict=True):
        yield day, title, dict(re.findall(r"^- (Statut|Preuves|Pourquoi) : (.+)$", body, re.M))


def check(text, root):
    """Liste les problèmes. Une preuve disparue signale une décision à revoir."""
    problems = []
    if len(text.encode()) > LIMIT:
        problems.append(f"plus de {LIMIT} octets : condenser ou retirer des décisions remplacées")
    if any(SENSITIVE.search(line) for line in text.splitlines()):
        problems.append("une ligne ressemble à un secret")
    if len(HEAD.findall(text)) != len(re.findall(r"^## ", text, re.M)):
        problems.append("titre attendu : ## AAAA-MM-JJ — décision")
    shallow = git(root, "rev-parse", "--is-shallow-repository").stdout.strip() == "true"
    previous, titles = "", set()
    for day, title, fields in entries(text):
        try:
            date.fromisoformat(day)
        except ValueError:
            problems.append(f"{title} : date invalide")
        if day < previous:
            problems.append(f"{title} : ordre chronologique")
        if title in titles:
            problems.append(f"{title} : titre en double")
        previous = day
        titles.add(title)
        if fields.get("Statut") not in ("actif", "remplacé"):
            problems.append(f"{title} : statut actif ou remplacé attendu")
        proofs = PROOF.findall(fields.get("Preuves", ""))
        if not proofs:
            problems.append(f"{title} : aucune preuve")
        if fields.get("Statut") != "actif":
            continue
        for proof in (p.strip("`") for p in proofs if p.startswith("`")):
            if re.fullmatch("[0-9a-f]{7,40}", proof):
                if not shallow and git(root, "merge-base", "--is-ancestor", proof, "HEAD").returncode:
                    problems.append(f"{title} : commit {proof} absent de l'historique")
            elif ".." in Path(proof).parts or not (root / proof).is_file():
                problems.append(f"{title} : fichier {proof} introuvable")
    return problems


def add(text, title, proofs, why, day):
    block = f"\n## {day} — {title}\n\n- Statut : actif\n- Preuves : {proofs}\n- Pourquoi : {why}\n"
    if any("\n" in x or not x.strip() for x in (title, proofs, why)):
        raise ValueError("une ligne non vide par champ")
    return text.rstrip("\n") + "\n" + block


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("check")
    new = commands.add_parser("add")
    new.add_argument("title")
    new.add_argument("--preuves", required=True, help="#PR, `commit` ou `chemin`, séparés par des virgules")
    new.add_argument("--pourquoi", required=True)
    args = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    text = FILE.read_text("utf-8")
    if args.action == "add":
        try:
            text = add(text, args.title, args.preuves, args.pourquoi, date.today().isoformat())
        except ValueError as error:
            parser.error(str(error))
    problems = check(text, FILE.parents[1])
    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        return 1
    if args.action == "add":
        FILE.write_text(text, encoding="utf-8", newline="\n")
    print(sum(1 for _ in entries(text)), "décisions valides")
    return 0


if __name__ == "__main__":
    sys.exit(main())
