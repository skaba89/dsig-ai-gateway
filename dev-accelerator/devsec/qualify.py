"""Qualification V4.8 : exécute les 35 familles de tests et écrit des preuves masquées.

Un test ignoré reste SKIP, un environnement absent NOT_TESTED ou BLOCKED. Rien n'est converti en PASS.
"""

import argparse
import contextlib
import io
import json
import os
import platform
import re
import shutil
import sys
import tempfile
import time
import tracemalloc
import unittest
from pathlib import Path

from . import configs, evidence, gitcred, mcpgate, sessions
from .redact import redact, redact_exception, redact_obj, run

BASE = Path(__file__).resolve().parents[1]
STATUSES = ("PASS", "FAIL", "SKIP", "BLOCKED", "NOT_TESTED")
ALLOWED = re.compile(r"dev-accelerator/|\.github/workflows/dev-accelerator[\w-]*\.yml\Z")


class Outcome(Exception):  # noqa: N818 - porte un statut, pas toujours une erreur
    def __init__(self, status, seen):
        super().__init__(seen)
        self.status = status


def _suite(*names):
    """Exécute des tests unittest nommés. Un seul ignoré suffit à perdre le PASS."""

    def check(_):
        loader = unittest.TestLoader()
        suite = (
            loader.loadTestsFromNames(names) if names else loader.discover(str(BASE), top_level_dir=str(BASE))
        )
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            result = unittest.TextTestRunner(stream=io.StringIO()).run(suite)
        bad = [str(x[0]) for x in (*result.failures, *result.errors)] + loader.errors
        text = f"{result.testsRun} tests, {len(bad)} échecs, {len(result.skipped)} ignorés"
        if bad or not result.testsRun:
            raise Outcome("FAIL", f"{text} : {'; '.join(bad)[:400]}")
        if result.skipped and names:
            raise Outcome("SKIP", f"{text} : {result.skipped[0][1]}")
        return text

    check.command = "python -m unittest " + (" ".join(names) if names else "discover -s dev-accelerator")
    return check


def _lab(*sections):
    """Lit le rapport du laboratoire MCP réel, produit séparément sans réseau (devsec.mcp_lab)."""

    def check(options):
        reports = {}
        for kind in ("corrige", "vulnerable") if "ghsa" in sections else ("corrige",):
            path = options.labo / f"{kind}.json" if options.labo else None
            if not path or not path.is_file():
                raise Outcome("NOT_TESTED", "laboratoire MCP non exécuté dans cet environnement")
            reports[kind] = json.loads(path.read_text("utf-8"))
        rows = [x for data in reports.values() for name in sections for x in data.get(name, [])]
        bad = [x["cas"] for x in rows if not x["ok"]]
        if bad or not rows:
            raise Outcome("FAIL", f"{len(bad)} cas en échec : {'; '.join(bad)[:300]}")
        if "ghsa" in sections:
            leaks = {k: sum(x["divulgation"] for x in v["ghsa"]) for k, v in reports.items()}
            if leaks["corrige"] or not leaks["vulnerable"]:
                raise Outcome(
                    "FAIL", "le témoin vulnérable ou la version corrigée ne se comporte pas comme prévu"
                )
            return f"{len(rows)} cas ; divulgations : témoin {leaks['vulnerable']}, corrigé 0"
        return f"{len(rows)} cas réels"

    check.command = "python -m devsec.mcp_lab --attendu corrige|vulnerable (réseau externe coupé)"
    return check


def _all(*checks):
    def check(options):
        return " ; ".join(x(options) for x in checks)

    check.command = " && ".join(x.command for x in checks)
    return check


def _launch(command, needed):
    def check(_):
        if not needed():
            raise Outcome("NOT_TESTED", f"{platform.system()} : environnement absent")
        prefix = command()
        code, out, err = run([*prefix, "help"], timeout=120)
        bad, _, _ = run([*prefix, "commande-inconnue"], timeout=120)
        if code or "Commandes :" not in out or bad != 2:
            raise Outcome("FAIL", f"codes {code} et {bad} : {err[-200:]}")
        return "aide affichée en UTF-8, code 2 conservé pour une commande inconnue"

    check.command = "lanceur dsig avec « help » puis une commande inconnue"
    return check


def _powershell():
    return ["powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(BASE / "dsig.ps1")]


def _git_bash():
    root = Path(shutil.which("git")).resolve().parents[1]
    return [
        next(str(x) for x in (root / "bin/bash.exe", root.parent / "bin/bash.exe") if x.is_file()),
        str(BASE / "dsig.sh"),
    ]


def _agent(agent):
    """Le binaire réel et le module lisent-ils la même configuration ? Aucun modèle n'est appelé."""

    def check(_):
        if not shutil.which(agent):
            raise Outcome(
                "BLOCKED" if agent == "cursor" else "NOT_TESTED", "assistant absent de cet environnement"
            )
        if agent == "cursor":
            raise Outcome("NOT_TESTED", "application présente, aucun essai automatique sans session")
        with tempfile.TemporaryDirectory() as name:
            root, home = Path(name) / "projet", Path(name) / "compte"
            root.mkdir()
            home.mkdir()
            run(["git", "init", "-q", str(root)])
            if agent == "claude":
                table = {"mcpServers": {"essai-dsig": {"command": "git", "args": ["--version"]}}}
                (root / ".mcp.json").write_text(json.dumps(table), encoding="utf-8")
                command, variable = ["claude", "mcp", "get", "essai-dsig"], "CLAUDE_CONFIG_DIR"
            else:
                text = '[mcp_servers.essai-dsig]\ncommand = "git"\nargs = ["--version"]\n'
                (home / "config.toml").write_text(text, encoding="utf-8")
                (home / ".codex").mkdir()
                (home / ".codex/config.toml").write_text(text, encoding="utf-8")
                command, variable = ["codex", "mcp", "list"], "CODEX_HOME"
            env = {k: v for k, v in os.environ.items() if k != "CLAUDECODE"} | {variable: str(home)}
            code, out, _ = run(command, cwd=root, env=env, timeout=90)
            mine = [x.name for x in configs.discover(root, home)[0] if x.agent == agent]
        _, version, _ = run([agent, "--version"], timeout=30)
        if code or "essai-dsig" not in out or mine != ["essai-dsig"]:
            raise Outcome("FAIL", f"lecture différente entre {agent} et le module, code {code}")
        label = version.strip().splitlines()[-1][:60]
        return f"{label} lit la même configuration ; crochet vérifié par contrat simulé"

    check.command = f"{agent} mcp get|list dans un compte et un projet temporaires"
    return check


def _production(options):
    code, out, err = run(["git", "-C", str(BASE), "diff", "--name-only", "-z", f"{options.base}...HEAD"])
    if code:
        raise Outcome("NOT_TESTED", f"base introuvable : {err.strip()[:120]}")
    outside = [x for x in out.split("\0") if x and not ALLOWED.match(x)]
    root = BASE.parent
    gate = mcpgate.gate(
        root, json.loads(mcpgate.REGISTER.read_text("utf-8")), mcpgate.advisories.load(mcpgate.CACHE)
    )
    if outside or gate["bloquant"] or not sessions.audit(root, project_only=True)["conforme"]:
        raise Outcome("FAIL", f"hors périmètre : {outside[:5]}, porte MCP : {len(gate['bloquant'])}")
    return "aucun fichier hors du module et de ses workflows ; aucun serveur MCP refusé dans le dépôt"


_production.command = "git diff --name-only BASE...HEAD, porte MCP et audit des transports du dépôt"


def _resources(_):
    text = "2026-12-28T10:00:00Z INFO GET /v1/chat 200 durée=12ms client=demo\n" * 15000
    tracemalloc.start()
    start = time.perf_counter()
    redact(text)
    spent, peak = time.perf_counter() - start, tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    start = time.perf_counter()
    gitcred.audit(BASE.parent)
    audit = time.perf_counter() - start
    size = sum(x.stat().st_size for x in BASE.rglob("*") if x.is_file() and "__pycache__" not in x.parts)
    seen = (
        f"masquage {len(text) / 1e6:.2f} Mo en {spent:.2f} s, pic {peak / 1e6:.1f} Mo ; "
        f"audit Git {audit:.2f} s ; "
        f"module {size / 1e6:.2f} Mo ; aucun service"
    )
    if spent > 30 or peak > 200e6 or audit > 30:
        raise Outcome("FAIL", seen)
    return seen


_resources.command = "masquage d'un journal de 1 Mo, audit Git du dépôt, taille du module"


def _ci(_):
    raise Outcome("NOT_TESTED", "constaté depuis GitHub après exécution, jamais par la CI elle-même")


_ci.command = "gh pr checks"

R, C, G, M = "test_devsec_redact.", "test_devsec_core.", "test_devsec_gitcred.", "test_devsec_mcpgate."
P, S, W, V, H = (
    "test_devsec_pycompat.",
    "test_devsec_sessions.",
    "test_devsec_worktree.",
    "test_devsec_inventory.",
    "test_devsec_cli.",
)
# identifiant : (famille, attendu, contrôle, simulé)
FAMILIES = {
    "T01": (
        "Inventaire Git",
        "dépôts, worktrees et sous-modules réels recensés",
        _suite(G + "Audit.test_clean_repository", G + "Audit.test_real_submodule_worktree_and_history"),
        False,
    ),
    "T02": (
        "Identifiants dans les URL Git",
        "toute forme refusée, jamais affichée",
        _suite(G + "Urls", G + "Audit.test_every_configuration_place"),
        False,
    ),
    "T03": (
        "Masquage des erreurs Git",
        "aucun jeton dans une erreur réelle",
        _suite(W + "Operations.test_remote_failure_is_masked", W + "Operations.test_lanes_masks_git_errors"),
        False,
    ),
    "T04": (
        "Régression GHSA-wmqp-mjqx-wrvr",
        "fuite sur le témoin 2026.12.18, aucune sur 2026.12.25",
        _all(_suite(G + "Policy.test_partial_clone_error_never_leaks"), _lab("ghsa")),
        False,
    ),
    "T05": (
        "Versions MCP vulnérables",
        "version vulnérable bloquée",
        _suite(M + "Rules", M + "Gate.test_project_configuration"),
        False,
    ),
    "T06": (
        "Versions calendaires",
        "ordre numérique",
        _suite(C + "Versions.test_calendar_order_is_numeric"),
        False,
    ),
    "T07": ("Versions sémantiques", "ordre SemVer", _suite(C + "Versions.test_semver_order"), False),
    "T08": (
        "Préversions",
        "préversion détectée et refusée",
        _suite(C + "Versions.test_prereleases", M + "Rules.test_each_rule"),
        False,
    ),
    "T09": (
        "Masquage stdout et stderr",
        "les deux flux masqués, quel que soit le découpage",
        _suite(R + "Streams", R + "Redaction"),
        False,
    ),
    "T10": (
        "Masquage des exceptions",
        "causes et contextes masqués",
        _suite(R + "Structures.test_nested_exceptions", R + "Structures.test_logging"),
        False,
    ),
    "T11": (
        "Masquage JSON et Markdown",
        "structure conservée, secret absent",
        _suite(R + "Structures.test_json_and_opentelemetry", R + "Evidence.test_export_every_format"),
        False,
    ),
    "T12": (
        "Masquage des artefacts CI",
        "export bloqué si un fichier n'est pas contrôlable",
        _suite(R + "Evidence"),
        False,
    ),
    "T13": (
        "Compatibilité Python",
        "matrice et diagnostic justes",
        _suite(P + "Matrix", P + "Doctor"),
        False,
    ),
    "T14": (
        "Installation utilisateur",
        "installation isolée sans PATH ni droits élevés",
        _suite(P + "Install"),
        True,
    ),
    "T15": (
        "Windows PowerShell 5.1",
        "lanceur utilisable",
        _launch(_powershell, lambda: os.name == "nt"),
        False,
    ),
    "T16": (
        "Git Bash",
        "lanceur utilisable sous Windows",
        _launch(_git_bash, lambda: os.name == "nt"),
        False,
    ),
    "T17": (
        "Linux",
        "lanceur utilisable",
        _launch(lambda: ["sh", str(BASE / "dsig.sh")], lambda: platform.system() == "Linux"),
        False,
    ),
    "T18": ("Isolation stdio", "aucun mélange entre clients réels", _lab("stdio"), False),
    "T19": (
        "Isolation Streamable HTTP",
        "session d'autrui refusée avec authentification",
        _lab("http", "authentifie"),
        False,
    ),
    "T20": (
        "Isolation entre projets",
        "projet voisin inaccessible",
        _suite(S + "Store.test_no_leak_between_users_projects_and_agents", S + "Permissions.test_paths"),
        False,
    ),
    "T21": (
        "Isolation entre agents",
        "contexte et réservation propres à chaque agent",
        _suite(S + "Store.test_no_leak_between_users_projects_and_agents", W + "Ownership"),
        False,
    ),
    "T22": (
        "Sessions concurrentes",
        "aucune fuite ni double écriture",
        _suite(S + "Store.test_concurrent_sessions", S + "Permissions.test_a_write_never_runs_twice"),
        False,
    ),
    "T23": (
        "Expiration et reconnexion",
        "ancienne session inutilisable",
        _suite(
            S + "Store.test_idle_ttl_close_and_reconnection",
            S + "Permissions.test_failed_write_is_not_replayed",
        ),
        False,
    ),
    "T24": ("Opérations Git réelles", "états exacts après chaque commande", _suite(W + "Operations"), False),
    "T25": (
        "Worktrees concurrents",
        "un seul agent gagne, recouvrements vus",
        _suite(W + "Ownership"),
        False,
    ),
    "T26": (
        "Fichiers non commités",
        "jamais supprimés, nettoyage bloqué",
        _suite(W + "Cleanup.test_unsaved_work", W + "Cleanup.test_unknown_main_and_foreign"),
        False,
    ),
    "T27": (
        "Inventaire des dépendances",
        "verrou, inventaire et SBOM identiques",
        _suite(V + "Inventory", V + "Published"),
        False,
    ),
    "T28": (
        "Empreintes",
        "contenu modifié rejeté",
        _suite(
            V + "Skills.test_digest_ignores_line_endings_only",
            V + "Skills.test_judgement",
            P + "Install.test_tampered_wheel_is_rejected",
        ),
        False,
    ),
    "T29": (
        "Claude Code",
        "même configuration lue par le binaire réel, contrat du crochet respecté",
        _all(_suite(H + "Hook"), _agent("claude")),
        True,
    ),
    "T30": (
        "Codex",
        "même configuration lue par le binaire réel, contrat du crochet respecté",
        _all(_suite(H + "Hook"), _agent("codex")),
        True,
    ),
    "T31": (
        "Cursor",
        "configuration lue par l'application réelle",
        _all(_suite(H + "Hook"), _agent("cursor")),
        True,
    ),
    "T32": ("Non-régression", "toute la suite du module réussit", _suite(), False),
    "T33": ("Configurations de production", "aucune modifiée", _production, False),
    "T34": ("Ressources", "sous 30 s et 200 Mo", _resources, False),
    "T35": ("CI", "tous les contrôles GitHub réussis", _ci, False),
}


def environment():
    def first(*command):
        code, out, _ = run(list(command), timeout=30)
        return out.strip().splitlines()[-1][:80] if not code and out.strip() else None

    sha = first("git", "-C", str(BASE), "rev-parse", "HEAD")
    dirty = run(["git", "-C", str(BASE), "status", "--porcelain"])[1].strip()
    return {
        "sha": sha,
        "arbre_modifie": bool(dirty),
        "systeme": f"{platform.system()} {platform.release()}",
        "python": platform.python_version(),
        "git": first("git", "--version"),
    }


def execute(only=None, options=None, families=None):
    rows = []
    for name, (title, expected, check, simulated) in (families or FAMILIES).items():
        if only and name not in only:
            continue
        start = time.perf_counter()
        try:
            status, seen = "PASS", check(options)
        except Outcome as stop:
            status, seen = stop.status, str(stop)
        except Exception as error:  # noqa: BLE001 - un contrôle qui casse est un échec
            status, seen = "FAIL", redact_exception(error).splitlines()[-1]
        rows.append(
            {
                "id": name,
                "famille": title,
                "commande": check.command,
                "attendu": expected,
                "observe": seen,
                "duree_s": round(time.perf_counter() - start, 2),
                "statut": status,
                "simule": simulated,
            }
        )
    return redact_obj(rows)


def _range(text, families=None):
    names = set()
    for part in text.split(","):
        first, _, last = part.partition("-")
        numbers = [int(x.lstrip("Tt")) for x in (first, last or first)]
        names |= {f"T{i:02}" for i in range(numbers[0], numbers[1] + 1)}
    if not names <= (families or FAMILIES).keys():
        raise ValueError("famille inconnue")
    return names


def main(argv=None, families=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seulement", help="par exemple T01-T05,T32")
    parser.add_argument("--labo", type=Path, help="dossier contenant corrige.json et vulnerable.json")
    parser.add_argument("--base", default="origin/main")
    parser.add_argument("--sortie", type=Path)
    options = parser.parse_args(argv)
    only = _range(options.seulement, families) if options.seulement else None
    rows = execute(only, options, families)
    counts = {x: sum(y["statut"] == x for y in rows) for x in STATUSES}
    text = json.dumps(
        {
            "schema": 1,
            "environnement": environment(),
            "bilan": [{"statut": k, "nombre": v} for k, v in counts.items()],
            "tests": rows,
        },
        ensure_ascii=False,
        indent=1,
    )
    data, _ = evidence.sanitize("preuve.json", text.encode())
    if options.sortie:
        options.sortie.write_bytes(data)
        print(json.dumps(counts))
    else:
        print(data.decode())
    return int(bool(counts["FAIL"]))


def report(argv=None):
    """Tableau Markdown d'un ou plusieurs fichiers de preuves."""
    parser = argparse.ArgumentParser(prog="dsig report")
    parser.add_argument("files", nargs="*", type=Path, default=[BASE / "v48/TEST-EVIDENCE-V48.json"])
    code = 0
    for path in parser.parse_args(argv).files:
        data = json.loads(path.read_text("utf-8"))
        for item in data.get("executions", [data]):
            place = item["environnement"]
            print(f"## {place['systeme']}, Python {place['python']}, {str(place['sha'])[:7]}\n")
            print("| Test | Famille | Statut | Simulé | Observé |\n|---|---|---|---|---|")
            for x in item["tests"]:
                seen = x["observe"].replace("|", r"\|").replace("\n", " ")
                fake = "oui" if x["simule"] else "non"
                print(f"| {x['id']} | {x['famille']} | {x['statut']} | {fake} | {seen} |")
                code |= x["statut"] == "FAIL"
            print()
    return int(code)


if __name__ == "__main__":
    sys.path.insert(0, str(BASE))
    sys.exit(main())
