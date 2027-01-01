"""Point d'entrée du Dev Accelerator V5.1. Lecture seule par défaut, sorties masquées.

Codes de retour : 0 conforme, 1 constat bloquant ou test en échec, 2 erreur d'usage ou contrôle impossible,
3 opération Git refusée.
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from devsec import (  # noqa: E402
    advisories,
    breaking,
    cves,
    evidence,
    evidence_gate,
    gitcred,
    hook,
    import_guard,
    incidents,
    install_guard,
    install_lab,
    inventory,
    mcp_exposure,
    mcp_identity,
    mcpgate,
    memory_guard,
    package_inspect,
    py_inventory,
    pycompat,
    pydeps,
    qualify,
    qualify50,
    qualify51,
    quarantine,
    session_audit,
    sessions,
    signing_keys,
    skills,
    updates,
    worktree,
)
from devsec.redact import redact_exception, redact_obj  # noqa: E402
from finance import qualify as finance  # noqa: E402

COMMANDS = {
    ("security", "qualify"): (qualify.main, [], "exécute T01 à T35 et écrit les preuves"),
    ("git", "audit"): (gitcred.main, ["audit"], "identifiants dans les URL et configurations Git"),
    ("git", "run"): (gitcred.main, ["run"], "exécute Git sous contrôle : git run -- fetch origin"),
    ("mcp", "inventory"): (inventory.main, ["discover"], "serveurs, crochets et skills déclarés"),
    ("mcp", "audit"): (sessions.main, [], "transports et isolation des serveurs déclarés"),
    ("mcp", "verify"): (mcpgate.main, ["check"], "registre, versions et avis de sécurité"),
    ("mcp", "sbom"): (inventory.main, ["verify"], "verrou, inventaire et SBOM concordants"),
    ("mcp", "identity"): (mcp_identity.main, [], "verify ou refresh : éditeur, dépôt et provenance"),
    ("mcp", "exposure"): (mcp_exposure.main, [], "écoute réseau, ports Docker et reverse proxies déclarés"),
    ("dependencies", "plan"): (install_guard.main, [], "plan d'installation à relire, jamais exécuté"),
    ("dependencies",): (pydeps.main, [], "inventory, audit, verify ou exposure : dépendances Python"),
    ("packages", "inspect"): (
        package_inspect.main,
        [],
        "lecture d'un wheel ou d'une archive, sans exécution",
    ),
    ("packages", "qualify"): (install_lab.main, [], "laboratoire d'installation, réseau fermé exigé"),
    ("quarantine",): (quarantine.main, [], "list, verify, report, refresh, add ou restrict"),
    ("incidents",): (incidents.main, [], "assess, plan, preserve ou exercise : dépendance compromise"),
    ("skills", "inventory"): (skills.main, ["inventory"], "skills présents et absents du registre"),
    ("skills", "verify"): (skills.main, ["verify"], "empreintes, scripts, réseau et permissions"),
    ("skills", "review"): (evidence_gate.main, ["review"], "lecture statique d'un skill, sans exécution"),
    ("skills", "qualify"): (evidence_gate.main, ["qualify"], "dossier de revue et approbation exigés"),
    ("updates",): (updates.main, [], "inventory, detect ou verify : mises à jour et signatures"),
    ("keys",): (signing_keys.main, [], "inventory, verify, audit ou restrict : clés de signature"),
    ("advisories",): (cves.main, [], "show ou refresh : avis CVE et contradictions"),
    ("python", "doctor"): (pycompat.main, ["doctor"], "interpréteurs et incompatibilités"),
    ("python", "matrix"): (pycompat.main, ["matrix"], "compatibilité déclarée par version"),
    ("python", "install"): (pycompat.main, ["install"], "plan d'installation isolée, sans effet par défaut"),
    ("python", "inventory"): (py_inventory.main, [], "environnements et paquets, sans lancer d'interpréteur"),
    ("python", "imports"): (import_guard.main, [], "surface ou audit : code exécuté à l'import"),
    ("api", "breaking"): (breaking.main, [], "ruptures du contrat OpenAPI depuis une révision"),
    ("sessions", "test"): (qualify.main, ["--seulement", "T18-T23"], "isolation des sessions"),
    ("agents", "qualify"): (qualify.main, ["--seulement", "T29-T31"], "Claude Code, Codex et Cursor"),
    ("agents", "sessions"): (session_audit.main, [], "audit, report ou purge : métadonnées seulement"),
    ("agents", "memory"): (memory_guard.main, [], "inventory, preview, approve, apply, rollback, verify"),
    ("finance",): (finance.main, [], "test, validate ou reconcile : montants exacts"),
    ("qualify", "v51"): (qualify51.main, [], "exécute les 80 familles V5.1 et écrit les preuves"),
    ("qualify",): (qualify50.main, [], "exécute les 60 familles V5.0 et écrit les preuves"),
    ("worktree",): (worktree.main, [], "list, overlaps, claim, release ou check"),
    ("evidence", "verify"): (evidence.main, ["verify"], "aucun secret dans un dossier de preuves"),
    ("evidence", "export"): (evidence.main, ["export"], "copie masquée d'un dossier de preuves"),
    ("report",): (qualify.report, [], "résumé Markdown des preuves enregistrées"),
    ("hook",): (hook.main, [], "crochet d'assistant : hook claude|codex|cursor"),
}


def audit(root):
    """Contrôles rapides du projet. Une erreur de contrôle est un échec, jamais une réussite."""

    def gate():
        register = json.loads(mcpgate.REGISTER.read_text("utf-8"))
        return not mcpgate.gate(root, register, advisories.load(mcpgate.CACHE))["bloquant"]

    checks = {
        "identifiants Git": lambda: gitcred.audit(root)["conforme"],
        "registre et versions MCP": gate,
        "transports MCP": lambda: sessions.audit(root, project_only=True)["conforme"],
        "skills": lambda: skills.verify(root, json.loads(skills.REGISTRY.read_text("utf-8")))["conforme"],
        "dépendances et SBOM": lambda: not inventory.verify(),
        "clés de signature": lambda: not signing_keys.validate(signing_keys.load()[0]),
        "inventaire des mises à jour": lambda: (
            not updates.validate(json.loads(updates.INVENTORY.read_text("utf-8")))
        ),
        "quarantaine": lambda: not quarantine.validate(quarantine.current()),
        "dépendances Python": lambda: pydeps.audit(root, quarantine.current())["conforme"],
        "exposition MCP": lambda: mcp_exposure.audit(root, project_only=True)["conforme"],
        "Python": lambda: not pycompat.doctor(root, project_only=True)["constats"],
    }
    rows = []
    for name, check in checks.items():
        try:
            rows.append({"controle": name, "statut": "PASS" if check() else "FAIL"})
        except Exception as error:  # noqa: BLE001 - un contrôle impossible est rapporté
            rows.append(
                {"controle": name, "statut": "ERREUR", "detail": redact_exception(error).splitlines()[-1]}
            )
    return redact_obj(rows)


def usage():
    lines = [f"  {' '.join(key):<18} {about}" for key, (_, _, about) in COMMANDS.items()]
    return "\n".join(
        [
            __doc__,
            "Commandes :",
            "  doctor             contrôles rapides du projet",
            "  security audit     idem, avec --markdown",
            *lines,
        ]
    )


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(usage())
        return 0 if argv else 2
    if argv[0] == "doctor" or argv[:2] == ["security", "audit"]:
        parser = argparse.ArgumentParser(prog="dsig doctor")
        parser.add_argument("--root", type=Path, default=Path("."))
        parser.add_argument("--markdown", action="store_true")
        args = parser.parse_args(argv[1 if argv[0] == "doctor" else 2 :])
        rows = audit(args.root)
        if args.markdown:
            print("| Contrôle | Statut |\n|---|---|")
            print("\n".join(f"| {x['controle']} | {x['statut']} |" for x in rows))
        else:
            print(json.dumps({"lecture_seule": True, "controles": rows}, ensure_ascii=False, indent=1))
        return (
            2 if any(x["statut"] == "ERREUR" for x in rows) else int(any(x["statut"] == "FAIL" for x in rows))
        )
    for size in (2, 1):
        found = COMMANDS.get(tuple(argv[:size]))
        if found:
            function, prefix, _ = found
            try:
                return function([*prefix, *argv[size:]])
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                print(redact_exception(error).splitlines()[-1], file=sys.stderr)
                return 2
    print(usage(), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
